# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Original canonical memory checks shared by ordinary replay and trusted capture.

These functions verify persisted integrity only. Their return values grant no
read access and do not authorize a database attestation write.
"""

import asyncio
import json
from dataclasses import asdict, dataclass
from typing import Literal
from weakref import WeakKeyDictionary

from koinon.answers.release_proof_dtos import (
    MemoryAttachmentCapture,
    MemoryIntegrityCapture,
    MemoryOriginCapture,
)
from koinon.assistants.memory.authority_mappers import origin_material
from koinon.assistants.memory.dtos import MemoryManifest
from koinon.assistants.memory.entities import ChatMemoryManifest
from koinon.assistants.memory.mappers import digest, material_digest
from koinon.catalog.errors import AccessDenied


def unavailable():
    return AccessDenied(
        "Personal conversation memory changed or is no longer available", code="MEMORY_UNAVAILABLE"
    )


def original_attachment_digest(refs):
    """The original ordered AttachmentRef serializer, shared with live memory policy."""
    return digest([asdict(ref) for ref in refs])


def verified_attachment_links(value, dependency, links):
    """Translate only intact original snapshots; changed current refs yield no translation."""
    from koinon.knowledge.attachments.mappers import from_snapshot

    if len(links) > 10 or len({link.attachment_id for link in links}) != len(links):
        raise unavailable()
    refs = []
    for ordinal, link in enumerate(links):
        ref = from_snapshot(link.snapshot)
        if (
            link.ordinal,
            link.run_id,
            link.message_id,
            link.tenant_id,
            link.subject,
            link.thread_id,
            ref.id,
            ref.tenant_id,
            ref.subject,
            ref.thread_id,
            ref.sha256,
            ref.revision,
        ) != (
            ordinal,
            dependency.run_id,
            dependency.user_message_id,
            value.tenant_id,
            value.subject,
            dependency.thread_id,
            link.attachment_id,
            link.tenant_id,
            link.subject,
            link.thread_id,
            link.sha256,
            link.revision,
        ):
            raise unavailable()
        refs.append(ref)
    return tuple(refs) if original_attachment_digest(refs) == dependency.attachment_sha256 else None


def decode_manifest(row: ChatMemoryManifest) -> MemoryManifest:
    """Preserve the original manifest serializer and persisted-column comparison."""
    if digest(row.manifest_json) != row.manifest_sha256:
        raise unavailable()
    value = MemoryManifest.model_validate_json(json.dumps(row.manifest_json))
    if (
        value.generation_id,
        value.run_id,
        value.tenant_id,
        value.subject,
        value.thread_id,
        value.folder_id,
        value.scope_sha256,
        value.policy_version,
    ) != (
        row.generation_id,
        row.run_id,
        row.tenant_id,
        row.subject,
        row.thread_id,
        row.folder_id,
        row.scope_sha256,
        row.policy_version,
    ):
        raise unavailable()
    return value


def verified_dependency_results(value: MemoryManifest, rows):
    """Verify each original pin and association; keep dependency and pin order."""
    identifiers = {pin.id for ref in value.dependencies for pin in ref.result_pins}
    if len(identifiers) > 1024:
        raise AccessDenied("Request a smaller conversation page", code="MEMORY_PAGE_TOO_WIDE")
    indexed = {row.id: row for row in rows}
    if len(indexed) != len(rows) or set(indexed) != identifiers:
        raise unavailable()
    output = []
    for ref in value.dependencies:
        own = []
        for pin in ref.result_pins:
            result = indexed.get(pin.id)
            if (
                result is None
                or result.run_id != ref.run_id
                or digest({"kind": result.kind, "payload": result.payload}) != pin.sha256
            ):
                raise unavailable()
            own.append(result)
        output.append(tuple(own))
    return tuple(output)


@dataclass(frozen=True, slots=True)
class MemoryIntegrity:
    """Trusted-process intermediate; may contain protected manifest fields."""

    state: Literal["manifest_present", "manifest_absent", "generation_free"]
    manifest: MemoryManifest | None
    manifest_sha256: str | None


def verify_recorded_memory_integrity(
    manifest_row: ChatMemoryManifest | None,
    result_rows: tuple,
    *,
    generation_id: str | None,
    owner: str,
    tenant_id: str,
    run_id: str,
    thread_id: str,
) -> MemoryIntegrity:
    """Verify bounded original integrity without consulting present permissions.

    Absence is an observation, not evidence by itself: the restricted attestation
    issuer must still bind it to its independently captured selector and state.
    """
    if manifest_row is None:
        if result_rows:
            raise unavailable()
        return MemoryIntegrity("manifest_absent" if generation_id else "generation_free", None, None)
    value = decode_manifest(manifest_row)
    if (value.generation_id, value.subject, value.tenant_id, value.run_id, value.thread_id) != (
        generation_id,
        owner,
        tenant_id,
        run_id,
        thread_id,
    ):
        raise unavailable()
    verified_dependency_results(value, result_rows)
    return MemoryIntegrity("manifest_present", value, manifest_row.manifest_sha256)


def validate_capture_projection(capture, integrity, manifest_row, result_rows) -> MemoryIntegrityCapture:
    """Match safe SQL identities to the original verified values, without rehashing them."""
    if capture.state != integrity.state:
        raise unavailable()
    value = integrity.manifest
    if value is None:
        if capture.manifest is not None or capture.dependencies or capture.turns:
            raise unavailable()
        return capture
    if capture.manifest is None or manifest_row is None:
        raise unavailable()
    expected = value.model_dump(
        mode="json", exclude={"turns", "dependencies", "input_sha256", "private_context", "created_at"}
    )
    expected.update(
        id=manifest_row.id,
        start_sequence=manifest_row.start_sequence,
        manifest_sha256=integrity.manifest_sha256,
        has_turns=bool(value.turns),
    )
    actual = capture.manifest.model_dump(mode="json", exclude={"native_sha256"})
    actual["knowledge_scope"] = capture.manifest.knowledge_scope.model_dump(mode="json", exclude_unset=True)
    if actual != expected or len(capture.dependencies) != len(value.dependencies):
        raise unavailable()
    indexed = {row.id: row for row in result_rows}
    for ordinal, (observed, ref) in enumerate(zip(capture.dependencies, value.dependencies, strict=True)):
        if observed.ordinal != ordinal:
            raise unavailable()
        expected_ref = ref.model_dump(
            mode="json", exclude={"conversation_title", "user_created_at", "availability"}
        )
        actual_ref = observed.model_dump(mode="json", exclude={"ordinal", "native_sha256"})
        actual_ref["result_pins"] = [{"id": pin.id, "sha256": pin.sha256} for pin in observed.result_pins]
        if actual_ref != expected_ref:
            raise unavailable()
        for pin in observed.result_pins:
            row = indexed.get(pin.id)
            if row is None or (pin.run_id, pin.kind) != (row.run_id, row.kind):
                raise unavailable()
    expected_turns = []
    for turn in value.turns:
        matches = [i for i, ref in enumerate(value.dependencies) if ref == turn]
        if len(matches) != 1:
            raise unavailable()
        expected_turns.append(matches[0])
    if capture.turns != tuple(expected_turns):
        raise unavailable()
    return capture


@dataclass(frozen=True, slots=True)
class OriginalOriginVerification:
    """Canonical material stays inside the credentialed capture transaction."""

    before: MemoryOriginCapture
    canonical_rows: tuple[tuple[str | None, ...], ...]
    after: MemoryOriginCapture


@dataclass(frozen=True, slots=True)
class OriginalAttachmentVerification:
    """Original attachment snapshots remain inside the credentialed capture transaction."""

    before: MemoryAttachmentCapture
    links: tuple
    after: MemoryAttachmentCapture


def _verified_attachments(integrity, attachments):
    value = integrity.manifest
    if not attachments:
        return ()
    if value is None or len(attachments) > 128:
        raise unavailable()
    indexed = {ref.run_id: ref for ref in value.dependencies}
    seen, output = set(), []
    for candidate in attachments:
        before = candidate.before
        ref = indexed.get(before.dependency_run_id)
        if (
            ref is None
            or ref.run_id in seen
            or before.generation_id != value.generation_id
            or before.original_attachment_sha256 != ref.attachment_sha256
        ):
            raise unavailable()
        seen.add(ref.run_id)
        refs = verified_attachment_links(value, ref, candidate.links)
        if refs is None or before != candidate.after:
            continue
        if len(before.links) != len(refs):
            raise unavailable()
        for link, actual, retained in zip(candidate.links, before.links, refs, strict=True):
            expected = {
                key: getattr(link, key)
                for key in (
                    "run_id",
                    "attachment_id",
                    "message_id",
                    "tenant_id",
                    "subject",
                    "thread_id",
                    "ordinal",
                    "sha256",
                    "revision",
                )
            }
            expected.update(
                {
                    key: getattr(retained, key)
                    for key in (
                        "media_type",
                        "kind",
                        "size_bytes",
                        "expires_at",
                    )
                }
            )
            if actual.model_dump(exclude={"native_sha256", "filename_native_sha256"}) != expected:
                raise unavailable()
        output.append(before)
    return tuple(output)


def _verified_origin(integrity, origin):
    if origin is None:
        return None
    value = integrity.manifest
    if value is None or value.authority_sha256 is None:
        raise unavailable()
    if (
        origin.before.generation_id,
        origin.before.manifest_sha256,
        origin.before.original_authority_sha256,
    ) != (value.generation_id, integrity.manifest_sha256, value.authority_sha256):
        raise unavailable()
    if origin.before != origin.after:
        return None
    if len(origin.canonical_rows) > 32768 or any(
        len(row) != 21 or any(item is not None and not isinstance(item, str) for item in row)
        for row in origin.canonical_rows
    ):
        raise unavailable()
    original = material_digest(origin_material(origin.canonical_rows, value))
    return origin.before if original == value.authority_sha256 else None


@dataclass(frozen=True, slots=True, eq=False, weakref_slot=True)
class VerifiedMemoryCapture:
    """Opaque one-use output of verification within a live trusted issuer scope."""

    capture: MemoryIntegrityCapture
    origin: MemoryOriginCapture | None
    attachments: tuple[MemoryAttachmentCapture, ...] = ()


@dataclass(frozen=True, slots=True)
class _VerifiedState:
    permit: object
    task: object
    seal: str


_verified: WeakKeyDictionary[VerifiedMemoryCapture, _VerifiedState] = WeakKeyDictionary()


def _capture_seal(capture, origin, attachments):
    return digest(
        {
            "capture": capture.model_dump(mode="json", exclude_unset=True),
            "origin": origin.model_dump(mode="json") if origin is not None else None,
            "attachments": [item.model_dump(mode="json") for item in attachments],
        }
    )


def verify_memory_capture(permit, before, manifest_row, result_rows, after, *, origin=None, attachments=()):
    """Run original verification and issue a sealed result in the actual issuer scope."""
    from koinon.answers.release_proofs import _check_memory_verification_permit

    permit = _check_memory_verification_permit(permit, permit.session)
    if before != after or (before.release_id, before.answer_state_sha256) != (
        permit.release_id,
        permit.state_sha256,
    ):
        raise unavailable()
    header = permit.header
    integrity = verify_recorded_memory_integrity(
        manifest_row,
        result_rows,
        generation_id=header.generation_id,
        owner=header.owner_subject,
        tenant_id=header.tenant_id,
        run_id=header.run_id,
        thread_id=header.thread_id,
    )
    capture = validate_capture_projection(before, integrity, manifest_row, result_rows)
    translated = _verified_origin(integrity, origin)
    verified_attachments = _verified_attachments(integrity, attachments)
    _check_memory_verification_permit(permit, permit.session)
    result = VerifiedMemoryCapture(capture, translated, verified_attachments)
    _verified[result] = _VerifiedState(
        permit, asyncio.current_task(), _capture_seal(capture, translated, verified_attachments)
    )
    return result


def _consume_verified_memory_capture(value, session):
    """Only the restricted repository consumes this result immediately before writing."""
    from koinon.answers.release_proofs import _check_memory_verification_permit

    state = _verified.get(value) if type(value) is VerifiedMemoryCapture else None
    task = asyncio.current_task()
    if (
        state is None
        or state.task is not task
        or task is None
        or task.cancelling()
        or state.seal != _capture_seal(value.capture, value.origin, value.attachments)
    ):
        raise unavailable()
    permit = _check_memory_verification_permit(state.permit, session, consume=True)
    del _verified[value]
    return value.capture, value.origin, value.attachments, permit


def discard_verified_memory_capture(value):
    """Dispose without authorizing another task or consuming an issuer after cancellation."""
    state = _verified.get(value) if type(value) is VerifiedMemoryCapture else None
    if state is not None and state.task is asyncio.current_task():
        del _verified[value]
