# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Match a remembered reference to its sealed release/dependency ordinal before a native comparison."""

from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text

from koinon.knowledge.source_integrity import unavailable


def historical_originals(histories):
    wanted = []
    for proof in histories:
        capture = proof.memory
        if capture is None or capture.release_id != proof.header.release_result_id:
            raise unavailable()
        for dep in capture.dependencies:
            for ordinal, pin in enumerate(dep.result_pins):
                if len(wanted) == 2000:
                    raise unavailable()
                wanted.append(
                    {
                        "release": capture.release_id,
                        "generation": proof.header.generation_id,
                        "state": capture.native_state_sha256,
                        "dependency": dep.ordinal,
                        "dep_generation": dep.generation_id,
                        "dep_native": dep.native_sha256,
                        "pin": ordinal,
                        "id": pin.id,
                        "kind": pin.kind,
                        "run": pin.run_id,
                        "canonical": pin.sha256,
                        "native": pin.native_sha256,
                    }
                )
    return wanted


@dataclass(frozen=True, slots=True)
class OriginalPartTarget:
    installation: UUID
    workspace: str
    source: str

    @classmethod
    def from_occurrences(cls, occurrences):
        target = None
        if not 1 <= len(occurrences) <= 500:
            raise unavailable()
        for item in occurrences:
            value = item["target"]
            if not isinstance(value, dict) or value.get("domain") != "canon":
                raise unavailable()
            try:
                current = cls(UUID(value["installation"]), value["workspace"], value["source"])
            except (KeyError, ValueError, TypeError) as exc:
                raise unavailable() from exc
            if any(
                not isinstance(key, str) or not 1 <= len(key) <= 64
                for key in (current.workspace, current.source)
            ):
                raise unavailable()
            if target is not None and target != current:
                raise unavailable()
            target = current
        if target is None:
            raise unavailable()
        return target


async def current_part_stamp(session, target, tenant, requested):
    """Return native identity and its monotonic epoch. These metadata do not validate object bytes."""
    state = await session.scalar(
        text("""
        SELECT public.canon_recorded_part_state(:t,:w,:s,:v,:e,:p)
    """),
        dict(
            t=tenant,
            w=target.workspace,
            s=target.source,
            v=requested.source_version_id,
            e=requested.extraction_id,
            p=requested.source_part_id,
        ),
    )
    if not isinstance(state, dict) or (
        state.get("installation"),
        state.get("workspace"),
        state.get("source"),
        state.get("version"),
        state.get("extraction"),
        state.get("part"),
        state.get("sha256"),
        state.get("page"),
    ) != (
        str(target.installation),
        target.workspace,
        target.source,
        requested.source_version_id,
        requested.extraction_id,
        requested.source_part_id,
        requested.source_part_sha256,
        requested.recorded_page,
    ):
        raise unavailable()
    if any(type(state.get(k)) is not int or state[k] < 0 for k in ("epoch", "truncations")):
        raise unavailable()
    return state["epoch"], state["truncations"]


def authority_scope(request):
    return dict(
        t=request.tenant_id,
        o=request.owner,
        r=request.reader_subject,
        h=request.release[1] if request.release else None,
    )


async def current_authority(native, request):
    value = await native.scalar(
        text("SELECT public.koinon_recorded_part_authority(:t,:o,:r,:h)"), authority_scope(request)
    )
    if (
        not isinstance(value, list)
        or not 3 <= len(value) <= 5
        or any(type(epoch) is not int or epoch < 0 for epoch in value)
    ):
        raise unavailable()
    return tuple(value)


@asynccontextmanager
async def hold_part_authority(request, target, stamp, authority_epoch):
    """Hold the original physical source and its colocated policy until the exact read is consumed."""
    from pyfly.data.transaction import infrastructure_unit

    from koinon.knowledge.adapters import native_scope

    with native_scope("canon", request.tenant_id, target.workspace, request.reader_subject):
        async with infrastructure_unit("canon") as native:
            # Lock before a fresh READ COMMITTED observation to see preceding revocations and restores.
            locked = await native.scalar(
                text("SELECT public.koinon_hold_recorded_part_authority(:t,:o,:r,:h)"),
                authority_scope(request),
            )
            if locked is not True or await current_authority(native, request) != authority_epoch:
                raise unavailable()
            result = await native.scalar(
                text("SELECT public.canon_lock_recorded_part(:t,:w,:s,:installation,:epoch,:truncations)"),
                dict(
                    t=request.tenant_id,
                    w=target.workspace,
                    s=target.source,
                    installation=target.installation,
                    epoch=stamp[0],
                    truncations=stamp[1],
                ),
            )
            if result is not True:
                raise unavailable()
            yield


async def authorize_historical_part(request, occurrences):
    """Pass sealed primary and named-Canon observations to the active requested-byte fence."""
    from pyfly.data.transaction import infrastructure_unit

    from koinon.evidence.recorded_documents import current_recorded_invocation
    from koinon.knowledge.adapters import native_scope

    if not occurrences:
        return
    invocation = current_recorded_invocation()
    if invocation.memory_request != request:
        raise unavailable()
    target = OriginalPartTarget.from_occurrences(occurrences)
    fence = getattr(invocation, "historical_part_storage", None)
    if fence is None:
        raise unavailable()
    with native_scope("canon", request.tenant_id, target.workspace, request.reader_subject):
        async with infrastructure_unit("canon", read_only=True) as native:
            stamp = await current_part_stamp(native, target, request.tenant_id, request.requested_source)
            authority_epoch = await current_authority(native, request)
    fence.observe(request, target, occurrences, stamp, authority_epoch)
    invocation.check()
