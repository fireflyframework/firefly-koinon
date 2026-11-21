# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bounded identity contracts for trusted publication and requested-source reads."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from koinon.organization_chat.dtos import OrganizationMemoryPolicy

Identifier = Annotated[str, Field(min_length=1, max_length=64)]
Fingerprint = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class ProofValue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReleaseProofPin(ProofValue):
    result_id: Identifier
    result_kind: Annotated[str, Field(min_length=1, max_length=32)]
    canonical_sha256: Fingerprint
    native_sha256: Fingerprint


class ReleaseProofSource(ProofValue):
    source_reference_id: Identifier
    kind: Literal["document", "dataset", "knowledge_version"]
    asset_id: Identifier
    source_id: Identifier | None = None
    source_version_id: Identifier | None = None
    extraction_id: Identifier | None = None
    source_part_id: Identifier | None = None
    source_part_sha256: Fingerprint | None = None
    used_revision: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    recorded_page: Annotated[int, Field(ge=1)] | None = None
    page_basis: Literal["recorded_loader"] | None = None
    knowledge_item_id: Identifier | None = None
    knowledge_version_id: Identifier | None = None
    knowledge_version: Annotated[int, Field(ge=1)] | None = None
    snapshot_id: Identifier | None = None
    supporting_result_ids: Annotated[tuple[Identifier, ...], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def coherent_identity(self):
        if tuple(sorted(set(self.supporting_result_ids))) != self.supporting_result_ids:
            raise ValueError("supporting results must be sorted unique identifiers")
        document = (self.source_version_id, self.extraction_id, self.source_part_id, self.source_part_sha256)
        if any(document) and (
            self.kind != "document"
            or not all(document)
            or self.page_basis != "recorded_loader"
            or self.used_revision != "source-part-sha256:" + str(self.source_part_sha256)
        ):
            raise ValueError("document identity must bind the complete exact recorded part")
        return self


class ReleaseProofHeader(ProofValue):
    release_result_id: Identifier
    projection_version: Literal[1] = 1
    tenant_id: Identifier
    thread_id: Identifier
    owner_subject: Annotated[str, Field(min_length=1, max_length=512)]
    run_id: Identifier
    message_id: Identifier
    user_message_id: Identifier
    generation_id: Identifier | None
    generation_start_sequence: Annotated[int, Field(ge=0)] | None
    generation_created_at: AwareDatetime | None
    reset_sequence: Annotated[int, Field(ge=0)]
    publication_sequence: Annotated[int, Field(ge=1)]
    policy_version: Literal["knowledge-only-v1", "knowledge-only-v2"]
    outcome: Literal["grounded", "refused", "review_required", "product_help"]
    canonical_seal_sha256: Fingerprint
    release_native_sha256: Fingerprint
    message_native_sha256: Fingerprint
    selection_native_sha256: Fingerprint
    active_selector_sha256: Fingerprint
    pin_count: Annotated[int, Field(ge=0, le=100)]
    source_count: Annotated[int, Field(ge=0, le=500)]
    provenance_complete: bool


class ReleaseProofCapture(ProofValue):
    header: ReleaseProofHeader
    pins: Annotated[tuple[ReleaseProofPin, ...], Field(max_length=100)]
    sources: Annotated[tuple[ReleaseProofSource, ...], Field(max_length=500)]
    state_sha256: Fingerprint


class ReleaseProofRequest(ProofValue):
    tenant_id: Identifier
    owner_subject: Annotated[str, Field(min_length=1, max_length=512)]
    thread_id: Identifier
    run_id: Identifier
    message_id: Identifier
    release_result_id: Identifier
    projection_version: Literal[1] = 1
    source_reference_id: Identifier | None = None


class MemoryIntegrityScope(ProofValue):
    workspace_id: Identifier | None = None
    project_id: Identifier | None = None
    collection_id: Identifier | None = None
    asset_ids: Annotated[tuple[Identifier, ...], Field(max_length=128)] | None = None


class MemoryIntegrityPin(ProofValue):
    id: Identifier
    run_id: Identifier
    kind: Annotated[str, Field(min_length=1, max_length=32)]
    sha256: Fingerprint
    native_sha256: Fingerprint


class MemoryIntegrityDependency(ProofValue):
    ordinal: Annotated[int, Field(ge=0, le=127)]
    run_id: Identifier
    thread_id: Identifier
    generation_id: Identifier | None = None
    user_message_id: Identifier
    answer_message_id: Identifier
    user_sha256: Fingerprint
    answer_sha256: Fingerprint
    answer_included: bool
    scope_sha256: Fingerprint
    source_manifest_sha256: Fingerprint | None = None
    attachment_sha256: Fingerprint
    origin_token_id: Identifier | None = None
    native_sha256: Fingerprint
    result_pins: Annotated[tuple[MemoryIntegrityPin, ...], Field(max_length=128)] = ()

    @model_validator(mode="after")
    def exact_pin_membership(self):
        if len({pin.id for pin in self.result_pins}) != len(self.result_pins) or any(
            pin.run_id != self.run_id for pin in self.result_pins
        ):
            raise ValueError("memory pin membership must be unique and belong to its dependency run")
        return self


class MemoryIntegrityManifest(ProofValue):
    id: Identifier
    generation_id: Identifier
    run_id: Identifier
    tenant_id: Identifier
    thread_id: Identifier
    subject: Annotated[str, Field(min_length=1, max_length=512)]
    folder_id: Identifier | None = None
    policy_version: Literal[1] = 1
    start_sequence: Annotated[int, Field(ge=0)]
    scope_sha256: Fingerprint
    manifest_sha256: Fingerprint
    native_sha256: Fingerprint
    mode: Literal["current_thread", "personal_project"]
    folder_revision: Annotated[int, Field(ge=1, le=2147483647)] | None = None
    organization_policy_revision: Annotated[int, Field(ge=0, le=2147483647)]
    effective_policy: OrganizationMemoryPolicy
    knowledge_scope: MemoryIntegrityScope
    asset_ids: Annotated[tuple[Identifier, ...], Field(max_length=128)] = ()
    origin_token_id: Identifier | None = None
    has_turns: bool
    authority_sha256: Fingerprint | None = None


class MemoryIntegrityCapture(ProofValue):
    """Observed identities only; this value is never proof that the verifier ran."""

    release_id: Identifier
    answer_state_sha256: Fingerprint
    memory_projection_version: Literal[1] = 1
    state: Literal["manifest_present", "manifest_absent", "generation_free"]
    manifest: MemoryIntegrityManifest | None = None
    dependencies: Annotated[tuple[MemoryIntegrityDependency, ...], Field(max_length=128)] = ()
    turns: Annotated[tuple[Annotated[int, Field(ge=0, le=127)], ...], Field(max_length=20)] = ()
    native_state_sha256: Fingerprint

    @model_validator(mode="after")
    def exact_memory_membership(self):
        if self.state != "manifest_present":
            if self.manifest is not None or self.dependencies or self.turns:
                raise ValueError("memory absence cannot carry a manifest, dependencies or turns")
            return self
        if self.manifest is None or self.manifest.has_turns != bool(self.turns):
            raise ValueError("present memory must bind its manifest and turn membership")
        if tuple(item.ordinal for item in self.dependencies) != tuple(range(len(self.dependencies))):
            raise ValueError("memory dependencies require contiguous ordered membership")
        if len(set(self.turns)) != len(self.turns) or any(i >= len(self.dependencies) for i in self.turns):
            raise ValueError("memory turns must identify unique complete dependencies")
        pins = [pin for item in self.dependencies for pin in item.result_pins]
        if len({pin.id for pin in pins}) > 1024:
            raise ValueError("memory result identity bound exceeded")
        known: dict[str, MemoryIntegrityPin] = {}
        for pin in pins:
            if pin.id in known and known[pin.id] != pin:
                raise ValueError("conflicting memory pin identity")
            known[pin.id] = pin
        return self


class MemoryOriginCapture(ProofValue):
    memory_projection_version: Literal[1] = 1
    material_schema_version: Literal[1] = 1
    generation_id: Identifier
    manifest_sha256: Fingerprint
    original_authority_sha256: Fingerprint
    native_material_sha256: Fingerprint


class MemoryAttachmentIdentity(ProofValue):
    run_id: Identifier
    attachment_id: Identifier
    message_id: Identifier
    tenant_id: Identifier
    subject: Annotated[str, Field(min_length=1, max_length=512)]
    thread_id: Identifier
    ordinal: Annotated[int, Field(ge=0, le=9)]
    sha256: Fingerprint
    revision: Annotated[int, Field(ge=1)]
    media_type: Annotated[str, Field(min_length=1, max_length=128)]
    kind: Literal["document", "image", "bundle"]
    size_bytes: Annotated[int, Field(gt=0)]
    expires_at: AwareDatetime
    filename_native_sha256: Fingerprint
    native_sha256: Fingerprint


class MemoryAttachmentCapture(ProofValue):
    memory_projection_version: Literal[1] = 1
    generation_id: Identifier
    dependency_run_id: Identifier
    original_attachment_sha256: Fingerprint
    native_snapshot_sha256: Fingerprint
    links: Annotated[tuple[MemoryAttachmentIdentity, ...], Field(max_length=10)]

    @model_validator(mode="after")
    def complete_ordered_links(self):
        if tuple(link.ordinal for link in self.links) != tuple(range(len(self.links))):
            raise ValueError("attachment snapshot requires complete ordered link membership")
        if any(link.run_id != self.dependency_run_id for link in self.links) or len(
            {link.attachment_id for link in self.links}
        ) != len(self.links):
            raise ValueError("attachment snapshot identity must be unique and match its run")
        return self


class ReleaseProofIdentity(ProofValue):
    header: ReleaseProofHeader
    state_sha256: Fingerprint
    source: ReleaseProofSource | None = None
    memory: MemoryIntegrityCapture | None = None
    memory_origin: MemoryOriginCapture | None = None
    memory_attachments: Annotated[tuple[MemoryAttachmentCapture, ...], Field(max_length=128)] = ()
    memory_branch: Literal["active", "historical", "none"] | None = None
    branch_native_sha256: Fingerprint | None = None


class ReleaseProjectionClaim(ProofValue):
    job_id: Identifier
    projection_version: Literal[1] = 1
    claim_token: Identifier
    revision: Annotated[int, Field(ge=1)]
    claim_until: AwareDatetime
    tenant_id: Identifier | None = None
    state: Literal["ready", "running", "blocked", "complete"] = "running"
    coverage_epoch: Identifier | None = None


class ReleaseProjectionCursor(ProofValue):
    created_at: AwareDatetime
    release_result_id: Identifier
    is_retry: bool = False
    tenant_id: Identifier | None = None
    run_id: Identifier | None = None
    coverage_epoch: Identifier | None = None


class ReleaseProjectionCoverage(ProofValue):
    job_id: Identifier
    coverage_epoch: Identifier | None = None
    discovery_complete: bool
    unresolved_count: Annotated[int, Field(ge=0, le=1000)]
    capacity_reached: bool
    next_retry_at: AwareDatetime | None = None
    ready: bool
    missing_release_ids: Annotated[tuple[Identifier, ...], Field(max_length=25)] = ()
    more: bool = False


class ReleaseAuditClaim(ProofValue):
    job_id: Identifier
    audit_id: Identifier
    audit_token: Identifier
    revision: Annotated[int, Field(ge=1)]
    claim_until: AwareDatetime
    tenant_id: Identifier | None = None
    coverage_epoch: Identifier
    schema_sha256: Fingerprint
    integrity_revision: Annotated[int, Field(ge=0)]
    high_water_created_at: AwareDatetime | None
    high_water_release_id: Identifier | None
    cursor_created_at: AwareDatetime | None
    cursor_release_id: Identifier | None
    projection_version: Literal[1] = 1
    memory_projection_version: Literal[1] = 1


class ReleaseAuditProgress(ProofValue):
    claim: ReleaseAuditClaim
    processed: Annotated[int, Field(ge=0, le=25)]
    exhausted: bool
    unresolved_count: Annotated[int, Field(ge=0, le=1000)]
    restart_required: bool = False
    reason: Literal["pending", "integrity_changed", "unresolved", "ready"]
    missing_release_ids: Annotated[tuple[Identifier, ...], Field(max_length=25)] = ()


class ReleaseCoverageCertificate(ProofValue):
    job_id: Identifier
    audit_id: Identifier
    tenant_id: Identifier | None = None
    coverage_epoch: Identifier
    schema_sha256: Fingerprint
    integrity_revision: Annotated[int, Field(ge=0)]
    high_water_created_at: AwareDatetime | None
    high_water_release_id: Identifier | None
    cursor_created_at: AwareDatetime | None
    cursor_release_id: Identifier | None
    projection_version: Literal[1] = 1
    memory_projection_version: Literal[1] = 1
    issued_at: AwareDatetime
