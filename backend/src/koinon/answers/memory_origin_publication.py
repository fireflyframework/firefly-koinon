# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Original-only Memory authority and attachment evidence in the trusted proof transaction."""

from dataclasses import dataclass
from types import SimpleNamespace

from pydantic import ValidationError

from koinon.answers.release_proof_dtos import MemoryAttachmentCapture
from koinon.assistants.memory.integrity import OriginalAttachmentVerification, verified_attachment_links
from koinon.catalog.errors import AccessDenied


@dataclass(frozen=True, slots=True)
class AttachmentObservation:
    identity: MemoryAttachmentCapture | None
    links: tuple


def attachment_observations(groups):
    observations = []
    for group in groups:
        try:
            identity = MemoryAttachmentCapture.model_validate(group["association"])
        except ValidationError:
            # Damaged optional material cannot supply a translation. Account for its protected bytes.
            identity = None
        observations.append(
            AttachmentObservation(
                identity, tuple(SimpleNamespace(**item) for item in (group["originals"] or ()))
            )
        )
    return tuple(observations)


def attachment_verifications(capture, before, after):
    later = {item.identity.dependency_run_id: item.identity for item in after if item.identity is not None}
    dependencies = {dep.run_id: dep for dep in capture.dependencies}
    verified = []
    for item in before:
        first = item.identity
        if first is None or later.get(first.dependency_run_id) != first:
            continue
        dep = dependencies.get(first.dependency_run_id)
        if dep is None or capture.manifest is None:
            continue
        try:
            refs = verified_attachment_links(capture.manifest, dep, item.links)
        except (AccessDenied, KeyError, TypeError, ValueError):
            # Current links do not re-establish their original identity. The manifest's
            # original digest and remembered pins still undergo independent integrity verification.
            continue
        if refs is not None:
            verified.append(OriginalAttachmentVerification(first, item.links, later[first.dependency_run_id]))
    return tuple(verified)


@dataclass(frozen=True, slots=True)
class MemoryOriginEnvironment:
    """Process-local policy inputs that cannot be inferred from a retained manifest."""

    deployment: str
    managed: bool
    issuer: str | None

    @classmethod
    def from_memory(cls, memory):
        from koinon.corporate_identity.access import CorporateMembershipReader

        membership = memory.catalog.managed_memberships
        if membership is None:
            return cls(memory.deployment_digest(), False, None)
        if type(membership) is CorporateMembershipReader:
            return cls(memory.deployment_digest(), True, membership.oidc.issuer)
        return None

    @classmethod
    def from_maintenance(cls):
        from pathlib import Path

        from pyfly.core import Config

        from koinon.assistants.memory.service import memory_deployment_digest
        from koinon.operations.configuration import explicit, integer

        path = explicit("CONFIG_FILE")
        config = Config.from_file(Path(path), load_defaults=False) if path else Config({})
        issuer = explicit("OIDC_ISSUER")
        if issuer is None:
            issuer = config.get("koinon.security.issuer")
        if not issuer:
            return None

        def setting(alias, key, default, minimum, maximum):
            raw = explicit(alias)
            if raw is None:
                raw = config.get("koinon.assistants." + key, default)
            return integer(raw, alias, minimum, maximum)

        messages = setting("ASSISTANT_MAX_HISTORY_MESSAGES", "max_history_messages", 40, 2, 200)
        tokens = setting("ASSISTANT_MAX_HISTORY_TOKENS", "max_history_tokens", 8192, 256, 131072)
        return cls(memory_deployment_digest(messages, tokens), True, issuer)


def origin_verification(before, after):
    from koinon.answers.release_proof_dtos import MemoryOriginCapture
    from koinon.assistants.memory.integrity import OriginalOriginVerification

    if before is None or after is None:
        return None
    return OriginalOriginVerification(
        MemoryOriginCapture.model_validate(before["identity"]),
        tuple(tuple(row) for row in before["rows"]),
        MemoryOriginCapture.model_validate(after["identity"]),
    )


def protected_translation_bytes(groups, origin):
    """Count the protected wire material charged to the existing per-release and page budgets."""
    import json

    def size(value):
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())

    return sum(size(vars(link)) for group in groups for link in group.links) + (
        size(origin["rows"]) if origin else 0
    )
