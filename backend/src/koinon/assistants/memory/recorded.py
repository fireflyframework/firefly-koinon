# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Request-local authorization for a retained document's verified release set."""

import json
from dataclasses import dataclass
from hashlib import sha256
from typing import Protocol

from koinon.answers.release_proof_dtos import ReleaseProofIdentity, ReleaseProofSource
from koinon.assistants.memory.egress_dtos import MemoryEgressBinding
from koinon.evidence.access import unavailable as recorded_unavailable


@dataclass(frozen=True, slots=True)
class RecordedMemoryRequest:
    owner: str
    tenant_id: str
    proofs: tuple[ReleaseProofIdentity, ...]
    reader_subject: str
    requested_source: ReleaseProofSource
    transfer: bool
    consent: bool
    creator_token_id: str | None
    release: tuple[str, str] | None
    expected_bindings: tuple[MemoryEgressBinding, ...] | None
    originating_token_ids: tuple[str, ...] = ()

    def fingerprint(self) -> str:
        values = (
            self.owner,
            self.tenant_id,
            self.reader_subject,
            self.requested_source.model_dump(mode="json"),
            self.transfer,
            self.consent,
            self.creator_token_id,
            self.originating_token_ids,
            self.release,
            [proof.model_dump(mode="json") for proof in self.proofs],
            [binding.model_dump(mode="json") for binding in self.expected_bindings]
            if self.expected_bindings is not None
            else None,
        )
        body = json.dumps(values, separators=(",", ":"), sort_keys=True).encode()
        if len(body) > 4 * 1024 * 1024:
            raise recorded_unavailable()
        return sha256(body).hexdigest()

    def check_companions(self):
        """Every selected release, including noncontributors, needs its own verified companion."""
        releases = {p.header.release_result_id for p in self.proofs}
        if not self.proofs or len(releases) != len(self.proofs) or len(releases) > 200:
            raise recorded_unavailable()
        selected = {(p.header.run_id, p.header.generation_id) for p in self.proofs}
        if (
            len(self.originating_token_ids) > 200
            or any(
                not isinstance(token, str) or not 1 <= len(token) <= 64
                for token in self.originating_token_ids
            )
            or len(set(self.originating_token_ids)) != len(self.originating_token_ids)
        ):
            raise recorded_unavailable()
        if self.transfer:
            if self.release is None or self.release[0] != "share" or self.expected_bindings is None:
                raise recorded_unavailable()
            indexed = {(b.run_id, b.generation_id): b for b in self.expected_bindings}
            if len(indexed) != len(self.expected_bindings) or indexed.keys() != selected:
                raise recorded_unavailable()
            if sum(len(b.results) for b in indexed.values()) > 2000:
                raise recorded_unavailable()
            for proof in self.proofs:
                binding = indexed[(proof.header.run_id, proof.header.generation_id)]
                manifest = proof.memory.manifest if proof.memory else None
                if binding.manifest_sha256 != (manifest.manifest_sha256 if manifest else None):
                    raise recorded_unavailable()
                if len({pin.id for pin in binding.results}) != len(binding.results):
                    raise recorded_unavailable()
        elif (
            self.reader_subject != self.owner
            or self.release is not None
            or self.expected_bindings is not None
            or self.consent
            or self.creator_token_id is not None
            or self.originating_token_ids
        ):
            raise recorded_unavailable()
        runs = set()
        pins = set()
        messages = set()
        total = 0
        for proof in self.proofs:
            total += len(proof.model_dump_json().encode())
            if total > 4 * 1024 * 1024:
                raise recorded_unavailable()
            h, memory = proof.header, proof.memory
            if (
                (h.owner_subject, h.tenant_id) != (self.owner, self.tenant_id)
                or memory is None
                or memory.release_id != h.release_result_id
                or memory.answer_state_sha256 != proof.state_sha256
                or proof.branch_native_sha256 is None
            ):
                raise recorded_unavailable()
            manifest = memory.manifest
            if manifest is None:
                expected = "manifest_absent" if h.generation_id else "generation_free"
                if (
                    memory.state != expected
                    or proof.memory_branch != "none"
                    or proof.memory_origin
                    or proof.memory_attachments
                ):
                    raise recorded_unavailable()
            else:
                if proof.memory_branch not in ("active", "historical") or (
                    manifest.subject,
                    manifest.tenant_id,
                    manifest.thread_id,
                    manifest.run_id,
                    manifest.generation_id,
                    manifest.start_sequence,
                ) != (
                    self.owner,
                    self.tenant_id,
                    h.thread_id,
                    h.run_id,
                    h.generation_id,
                    h.generation_start_sequence,
                ):
                    raise recorded_unavailable()
                if proof.memory_branch == "active" and manifest.has_turns:
                    origin = proof.memory_origin
                    if origin is None or (
                        origin.generation_id,
                        origin.manifest_sha256,
                        origin.original_authority_sha256,
                    ) != (manifest.generation_id, manifest.manifest_sha256, manifest.authority_sha256):
                        raise recorded_unavailable()
                if self.transfer and manifest.has_turns and not self.consent:
                    raise recorded_unavailable()
            runs.add(h.run_id)
            messages.update((h.message_id, h.user_message_id))
            for dependency in memory.dependencies:
                runs.add(dependency.run_id)
                messages.update((dependency.user_message_id, dependency.answer_message_id))
                pins.update(p.id for p in dependency.result_pins)
            if len(runs) > 200 or len(messages) > 400 or len(pins) > 2000:
                raise recorded_unavailable()


class RecordedMemoryPolicy(Protocol):
    """Authorize the complete local policy dependency set and return its stable identity."""

    async def observe(self, request: RecordedMemoryRequest) -> str: ...


class RecordedMemoryInvocation(Protocol):
    task: object
    memory_request: RecordedMemoryRequest | None
    memory_authority: object | None


@dataclass(frozen=True, slots=True, eq=False)
class RecordedMemoryAuthority:
    request: RecordedMemoryRequest
    policy: RecordedMemoryPolicy
    observation: str
    fingerprint: str
    owner: RecordedMemoryInvocation
