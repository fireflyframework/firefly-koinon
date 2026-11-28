# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Private, append-only identity attestations; no evidence content or access grants."""

from datetime import datetime
from typing import cast

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    String,
    Table,
    event,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from koinon.assistants.entities import ChatMessage, ChatRun, ChatThread, ToolResult
from koinon.catalog.entities import Tenant


class AnswerReleaseProof(Base):
    __tablename__ = "koinon_answer_release_proofs"
    __table_args__ = (
        CheckConstraint("projection_version = 1", name="ck_release_proof_version"),
        CheckConstraint(
            "pin_count BETWEEN 0 AND 100 AND source_count BETWEEN 0 AND 500", name="ck_release_proof_counts"
        ),
        CheckConstraint(
            "reset_sequence >= 0 AND publication_sequence > reset_sequence", name="ck_release_proof_sequences"
        ),
        CheckConstraint("writer_kind IN ('publication','backfill')", name="ck_release_proof_writer"),
        CheckConstraint(
            "octet_length(state_sha256)=32 AND octet_length(canonical_seal_sha256)=32 AND "
            "octet_length(release_native_sha256)=32 AND octet_length(message_native_sha256)=32 AND "
            "octet_length(selection_native_sha256)=32 AND octet_length(active_selector_sha256)=32",
            name="ck_release_proof_hashes",
        ),
        Index("ix_release_proof_context", "tenant_id", "run_id", "message_id", "projection_version"),
    )
    release_result_id: Mapped[str] = mapped_column(
        ForeignKey(ToolResult.id, ondelete="RESTRICT"), primary_key=True
    )
    projection_version: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey(Tenant.id, ondelete="RESTRICT"))
    thread_id: Mapped[str] = mapped_column(ForeignKey(ChatThread.id, ondelete="RESTRICT"))
    owner_subject: Mapped[str] = mapped_column(String(512))
    run_id: Mapped[str] = mapped_column(ForeignKey(ChatRun.id, ondelete="RESTRICT"))
    message_id: Mapped[str] = mapped_column(ForeignKey(ChatMessage.id, ondelete="RESTRICT"))
    user_message_id: Mapped[str] = mapped_column(ForeignKey(ChatMessage.id, ondelete="RESTRICT"))
    generation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    generation_start_sequence: Mapped[int | None] = mapped_column(nullable=True)
    generation_created_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    reset_sequence: Mapped[int] = mapped_column()
    publication_sequence: Mapped[int] = mapped_column()
    policy_version: Mapped[str] = mapped_column(String(32))
    outcome: Mapped[str] = mapped_column(String(32))
    canonical_seal_sha256: Mapped[bytes] = mapped_column(LargeBinary(32))
    release_native_sha256: Mapped[bytes] = mapped_column(LargeBinary(32))
    message_native_sha256: Mapped[bytes] = mapped_column(LargeBinary(32))
    selection_native_sha256: Mapped[bytes] = mapped_column(LargeBinary(32))
    active_selector_sha256: Mapped[bytes] = mapped_column(LargeBinary(32))
    state_sha256: Mapped[bytes] = mapped_column(LargeBinary(32))
    pin_count: Mapped[int] = mapped_column()
    source_count: Mapped[int] = mapped_column()
    provenance_complete: Mapped[bool] = mapped_column()
    verifier: Mapped[str] = mapped_column(String(64))
    writer_kind: Mapped[str] = mapped_column(String(16))
    worker_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attempt: Mapped[int | None] = mapped_column(nullable=True)
    maintenance_claim_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime())


class AnswerReleaseProofPin(Base):
    __tablename__ = "koinon_answer_release_proof_pins"
    __table_args__ = (
        ForeignKeyConstraint(
            ["release_result_id", "projection_version"],
            [
                "koinon_answer_release_proofs.release_result_id",
                "koinon_answer_release_proofs.projection_version",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "octet_length(canonical_sha256)=32 AND octet_length(native_sha256)=32",
            name="ck_release_pin_hashes",
        ),
    )
    release_result_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    projection_version: Mapped[int] = mapped_column(primary_key=True)
    result_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    result_kind: Mapped[str] = mapped_column(String(32))
    canonical_sha256: Mapped[bytes] = mapped_column(LargeBinary(32))
    native_sha256: Mapped[bytes] = mapped_column(LargeBinary(32))


class AnswerReleaseProofSource(Base):
    __tablename__ = "koinon_answer_release_proof_sources"
    __table_args__ = (
        ForeignKeyConstraint(
            ["release_result_id", "projection_version"],
            [
                "koinon_answer_release_proofs.release_result_id",
                "koinon_answer_release_proofs.projection_version",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("kind IN ('document','dataset','knowledge_version')", name="ck_release_source_kind"),
        CheckConstraint(
            "source_part_sha256 IS NULL OR octet_length(source_part_sha256)=32", name="ck_release_source_hash"
        ),
        CheckConstraint("recorded_page IS NULL OR recorded_page>0", name="ck_release_source_page"),
    )
    release_result_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    projection_version: Mapped[int] = mapped_column(primary_key=True)
    source_reference_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    asset_id: Mapped[str] = mapped_column(String(64))
    source_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_version_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    extraction_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_part_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_part_sha256: Mapped[bytes | None] = mapped_column(LargeBinary(32), nullable=True)
    used_revision: Mapped[str | None] = mapped_column(String(128), nullable=True)
    recorded_page: Mapped[int | None] = mapped_column(nullable=True)
    page_basis: Mapped[str | None] = mapped_column(String(32), nullable=True)
    knowledge_item_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    knowledge_version_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    knowledge_version: Mapped[int | None] = mapped_column(nullable=True)
    snapshot_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    supporting_result_ids: Mapped[list] = mapped_column(JSON)


class AnswerReleaseProjectionJob(Base):
    __tablename__ = "koinon_answer_release_projection_jobs"
    __table_args__ = (
        CheckConstraint("projection_version=1 AND revision>=1", name="ck_release_job_revision"),
        CheckConstraint("state IN ('ready','running','blocked','complete')", name="ck_release_job_state"),
        CheckConstraint(
            "scanned>=0 AND projected>=0 AND already_present>=0 AND invalid>=0 AND blocked>=0",
            name="ck_release_job_counts",
        ),
        CheckConstraint(
            "json_typeof(error_sample)='array' AND json_array_length(error_sample)<=25 AND "
            "octet_length(error_sample::text)<=4096",
            name="ck_release_job_errors",
        ).ddl_if(dialect="postgresql"),
    )
    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    projection_version: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cursor_created_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    cursor_release_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    high_water_created_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    high_water_release_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    state: Mapped[str] = mapped_column(String(16))
    claim_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claim_until: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    revision: Mapped[int] = mapped_column()
    scanned: Mapped[int] = mapped_column()
    projected: Mapped[int] = mapped_column()
    already_present: Mapped[int] = mapped_column()
    invalid: Mapped[int] = mapped_column()
    blocked: Mapped[int] = mapped_column()
    error_sample: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime())
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime())


class AnswerReleaseCoverageEpoch(Base):
    __tablename__ = "koinon_answer_release_coverage_epochs"
    __table_args__ = (CheckConstraint("projection_version=1", name="ck_release_epoch_version"),)
    projection_version: Mapped[int] = mapped_column(primary_key=True)
    epoch: Mapped[str] = mapped_column(String(64), unique=True)
    schema_identity: Mapped[str] = mapped_column(String(64))
    proof_required: Mapped[bool] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(UtcDateTime())


class AnswerReleaseCoverageJob(Base):
    __tablename__ = "koinon_answer_release_coverage_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["job_id", "projection_version"],
            [
                "koinon_answer_release_projection_jobs.job_id",
                "koinon_answer_release_projection_jobs.projection_version",
            ],
        ),
        CheckConstraint("projection_version=1", name="ck_release_coverage_version"),
    )
    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    projection_version: Mapped[int] = mapped_column(primary_key=True)
    coverage_epoch: Mapped[str | None] = mapped_column(String(64), nullable=True)


class AnswerReleaseProjectionRetry(Base):
    __tablename__ = "koinon_answer_release_projection_retries"
    __table_args__ = (
        ForeignKeyConstraint(
            ["job_id", "projection_version"],
            [
                "koinon_answer_release_projection_jobs.job_id",
                "koinon_answer_release_projection_jobs.projection_version",
            ],
        ),
        CheckConstraint("projection_version=1 AND attempt_count>0", name="ck_release_retry_attempt"),
        Index(
            "ix_release_retry_due",
            "job_id",
            "projection_version",
            "next_retry_at",
            "created_at",
            "release_result_id",
        ),
    )
    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    projection_version: Mapped[int] = mapped_column(primary_key=True)
    release_result_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime())
    coverage_epoch: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason: Mapped[str] = mapped_column(String(32))
    attempt_count: Mapped[int] = mapped_column()
    next_retry_at: Mapped[datetime] = mapped_column(UtcDateTime())


class AnswerReleaseProjectionClassification(Base):
    __tablename__ = "koinon_answer_release_projection_classifications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["job_id", "projection_version"],
            [
                "koinon_answer_release_projection_jobs.job_id",
                "koinon_answer_release_projection_jobs.projection_version",
            ],
        ),
        CheckConstraint(
            "outcome IN ('invalid','provenance_incomplete')", name="ck_release_classification_outcome"
        ),
    )
    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    projection_version: Mapped[int] = mapped_column(primary_key=True)
    release_result_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime())
    coverage_epoch: Mapped[str | None] = mapped_column(String(64), nullable=True)
    outcome: Mapped[str] = mapped_column(String(32))
    native_sha256: Mapped[bytes] = mapped_column(LargeBinary(32))


def _memory_parent_key():
    return ForeignKeyConstraint(
        ["release_result_id", "release_projection_version", "memory_projection_version"],
        [
            "koinon_answer_memory_attestations.release_result_id",
            "koinon_answer_memory_attestations.release_projection_version",
            "koinon_answer_memory_attestations.memory_projection_version",
        ],
        ondelete="RESTRICT",
    )


class AnswerMemoryAttestation(Base):
    __tablename__ = "koinon_answer_memory_attestations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["release_result_id", "release_projection_version"],
            [
                "koinon_answer_release_proofs.release_result_id",
                "koinon_answer_release_proofs.projection_version",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("release_projection_version=1 AND memory_projection_version=1"),
        CheckConstraint("state IN ('manifest_present','manifest_absent','generation_free')"),
        CheckConstraint("octet_length(answer_state_sha256)=32 AND octet_length(native_state_sha256)=32"),
        CheckConstraint("writer_kind IN ('publication','backfill')"),
    )
    release_result_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    release_projection_version: Mapped[int] = mapped_column(primary_key=True)
    memory_projection_version: Mapped[int] = mapped_column(primary_key=True)
    answer_state_sha256: Mapped[bytes] = mapped_column(LargeBinary(32))
    native_state_sha256: Mapped[bytes] = mapped_column(LargeBinary(32))
    state: Mapped[str] = mapped_column(String(32))
    verifier: Mapped[str] = mapped_column(String(64))
    writer_kind: Mapped[str] = mapped_column(String(16))
    worker_id: Mapped[str | None] = mapped_column(String(64))
    attempt: Mapped[int | None] = mapped_column()
    maintenance_claim_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime())


class AnswerMemoryManifest(Base):
    __tablename__ = "koinon_answer_memory_manifests"
    __table_args__ = (
        _memory_parent_key(),
        CheckConstraint("policy_version=1 AND start_sequence>=0"),
        CheckConstraint("mode IN ('current_thread','personal_project')"),
        CheckConstraint("organization_policy_revision BETWEEN 0 AND 2147483647"),
    )
    release_result_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    release_projection_version: Mapped[int] = mapped_column(primary_key=True)
    memory_projection_version: Mapped[int] = mapped_column(primary_key=True)
    id: Mapped[str] = mapped_column(String(64))
    generation_id: Mapped[str] = mapped_column(String(64), index=True)
    run_id: Mapped[str] = mapped_column(String(64))
    tenant_id: Mapped[str] = mapped_column(String(64))
    subject: Mapped[str] = mapped_column(String(512))
    thread_id: Mapped[str] = mapped_column(String(64))
    folder_id: Mapped[str | None] = mapped_column(String(64))
    policy_version: Mapped[int] = mapped_column()
    start_sequence: Mapped[int] = mapped_column()
    scope_sha256: Mapped[str] = mapped_column(String(64))
    manifest_sha256: Mapped[str] = mapped_column(String(64))
    native_sha256: Mapped[str] = mapped_column(String(64))
    mode: Mapped[str] = mapped_column(String(32))
    folder_revision: Mapped[int | None] = mapped_column()
    organization_policy_revision: Mapped[int] = mapped_column()
    effective_policy: Mapped[dict] = mapped_column(JSON)
    knowledge_scope: Mapped[dict] = mapped_column(JSON)
    asset_ids: Mapped[list[str]] = mapped_column(JSON)
    origin_token_id: Mapped[str | None] = mapped_column(String(64))
    has_turns: Mapped[bool] = mapped_column()
    authority_sha256: Mapped[str | None] = mapped_column(String(64))


class AnswerMemoryDependency(Base):
    __tablename__ = "koinon_answer_memory_dependencies"
    __table_args__ = (_memory_parent_key(), CheckConstraint("ordinal BETWEEN 0 AND 127"))
    release_result_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    release_projection_version: Mapped[int] = mapped_column(primary_key=True)
    memory_projection_version: Mapped[int] = mapped_column(primary_key=True)
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    thread_id: Mapped[str] = mapped_column(String(64))
    generation_id: Mapped[str | None] = mapped_column(String(64), index=True)
    user_message_id: Mapped[str] = mapped_column(String(64), index=True)
    answer_message_id: Mapped[str] = mapped_column(String(64), index=True)
    user_sha256: Mapped[str] = mapped_column(String(64))
    answer_sha256: Mapped[str] = mapped_column(String(64))
    answer_included: Mapped[bool] = mapped_column()
    scope_sha256: Mapped[str] = mapped_column(String(64))
    source_manifest_sha256: Mapped[str | None] = mapped_column(String(64))
    attachment_sha256: Mapped[str] = mapped_column(String(64))
    origin_token_id: Mapped[str | None] = mapped_column(String(64))
    native_sha256: Mapped[str] = mapped_column(String(64))


class AnswerMemoryPin(Base):
    __tablename__ = "koinon_answer_memory_pins"
    __table_args__ = (
        ForeignKeyConstraint(
            [
                "release_result_id",
                "release_projection_version",
                "memory_projection_version",
                "dependency_ordinal",
            ],
            [
                "koinon_answer_memory_dependencies.release_result_id",
                "koinon_answer_memory_dependencies.release_projection_version",
                "koinon_answer_memory_dependencies.memory_projection_version",
                "koinon_answer_memory_dependencies.ordinal",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("ordinal BETWEEN 0 AND 127"),
    )
    release_result_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    release_projection_version: Mapped[int] = mapped_column(primary_key=True)
    memory_projection_version: Mapped[int] = mapped_column(primary_key=True)
    dependency_ordinal: Mapped[int] = mapped_column(primary_key=True)
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    id: Mapped[str] = mapped_column(String(64), index=True)
    run_id: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(32))
    sha256: Mapped[str] = mapped_column(String(64))
    native_sha256: Mapped[str] = mapped_column(String(64))


class AnswerMemoryTurn(Base):
    __tablename__ = "koinon_answer_memory_turns"
    __table_args__ = (
        ForeignKeyConstraint(
            [
                "release_result_id",
                "release_projection_version",
                "memory_projection_version",
                "dependency_ordinal",
            ],
            [
                "koinon_answer_memory_dependencies.release_result_id",
                "koinon_answer_memory_dependencies.release_projection_version",
                "koinon_answer_memory_dependencies.memory_projection_version",
                "koinon_answer_memory_dependencies.ordinal",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("ordinal BETWEEN 0 AND 19"),
    )
    release_result_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    release_projection_version: Mapped[int] = mapped_column(primary_key=True)
    memory_projection_version: Mapped[int] = mapped_column(primary_key=True)
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    dependency_ordinal: Mapped[int] = mapped_column()


class MemoryOriginAttestation(Base):
    __tablename__ = "koinon_memory_origin_attestations"
    __table_args__ = (
        CheckConstraint("memory_projection_version=1 AND material_schema_version=1"),
        CheckConstraint("octet_length(native_material_sha256)=32"),
    )
    memory_projection_version: Mapped[int] = mapped_column(primary_key=True)
    generation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    manifest_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    original_authority_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    material_schema_version: Mapped[int] = mapped_column()
    native_material_sha256: Mapped[bytes] = mapped_column(LargeBinary(32))


class ReleaseIntegrityRevision(Base):
    """One short global fence also covers existing global-scope coverage jobs."""

    __tablename__ = "koinon_release_integrity_revision"
    __table_args__ = (CheckConstraint("id=1 AND revision>=0"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(BigInteger)


class MemoryPreparation(Base):
    """A transaction-bound observation, never a reusable reader capability."""

    __tablename__ = "koinon_memory_preparations"
    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    transaction_id: Mapped[str] = mapped_column(String(32))
    observation_sha256: Mapped[str] = mapped_column(String(64))
    worker_id: Mapped[str | None] = mapped_column(String(64))
    attempt: Mapped[int | None] = mapped_column()
    release_id: Mapped[str | None] = mapped_column(String(64))
    job_id: Mapped[str | None] = mapped_column(String(64))
    claim_token: Mapped[str | None] = mapped_column(String(64))
    job_revision: Mapped[int | None] = mapped_column()


class ReleaseCoverageAudit(Base):
    __tablename__ = "koinon_release_coverage_audits"
    __table_args__ = (
        CheckConstraint("revision>=1 AND integrity_revision>=0 AND processed>=0"),
        CheckConstraint("unresolved_count BETWEEN 0 AND 1000"),
    )
    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    audit_id: Mapped[str] = mapped_column(String(64), unique=True)
    audit_token: Mapped[str] = mapped_column(String(64))
    revision: Mapped[int] = mapped_column(BigInteger)
    claim_until: Mapped[datetime] = mapped_column(UtcDateTime())
    tenant_id: Mapped[str | None] = mapped_column(String(64))
    coverage_epoch: Mapped[str] = mapped_column(String(64))
    schema_sha256: Mapped[str] = mapped_column(String(64))
    integrity_revision: Mapped[int] = mapped_column(BigInteger)
    high_water_created_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    high_water_release_id: Mapped[str | None] = mapped_column(String(64))
    cursor_created_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    cursor_release_id: Mapped[str | None] = mapped_column(String(64))
    exhausted: Mapped[bool] = mapped_column()
    processed: Mapped[int] = mapped_column(BigInteger)
    unresolved_count: Mapped[int] = mapped_column()
    issued_at: Mapped[datetime | None] = mapped_column(UtcDateTime())


class ReleaseAuditUnresolved(Base):
    __tablename__ = "koinon_release_audit_unresolved"
    job_id: Mapped[str] = mapped_column(ForeignKey(ReleaseCoverageAudit.job_id), primary_key=True)
    release_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime())
    reason: Mapped[str] = mapped_column(String(32))


PROOF_TABLES = tuple(
    cast(Table, model.__table__)
    for model in (
        AnswerReleaseProof,
        AnswerReleaseProofPin,
        AnswerReleaseProofSource,
        AnswerReleaseProjectionJob,
    )
)

COVERAGE_TABLES = tuple(
    cast(Table, model.__table__)
    for model in (
        AnswerReleaseCoverageEpoch,
        AnswerReleaseCoverageJob,
        AnswerReleaseProjectionRetry,
        AnswerReleaseProjectionClassification,
    )
)

MEMORY_TABLES = tuple(
    cast(Table, model.__table__)
    for model in (
        AnswerMemoryAttestation,
        AnswerMemoryManifest,
        AnswerMemoryDependency,
        AnswerMemoryPin,
        AnswerMemoryTurn,
        MemoryOriginAttestation,
    )
)

INTEGRITY_TABLES = tuple(
    cast(Table, model.__table__)
    for model in (
        ReleaseIntegrityRevision,
        MemoryPreparation,
        ReleaseCoverageAudit,
        ReleaseAuditUnresolved,
    )
)


@event.listens_for(Base.metadata, "after_create")
def install_release_proof_guards(metadata, connection, **kwargs):
    if connection.dialect.name != "postgresql":
        return
    created = {table.name for table in kwargs.get("tables", ())}
    if not {table.name for table in PROOF_TABLES}.issubset(created):
        return
    from koinon.answers.release_proof_guards import NATIVE_READ_CAPTURE_SQL, guard_statements

    for statement in guard_statements():
        connection.execute(text(statement))
    connection.execute(text(NATIVE_READ_CAPTURE_SQL))
    if {table.name for table in COVERAGE_TABLES}.issubset(created):
        from koinon.answers.release_proof_guards import coverage_statements

        for statement in coverage_statements():
            connection.execute(text(statement))
    if {table.name for table in (*MEMORY_TABLES, *INTEGRITY_TABLES)}.issubset(created):
        from koinon.answers.release_proof_guards import integrity_statements

        for statement in integrity_statements():
            connection.execute(text(statement))
        from koinon.answers.release_proof_guards import memory_writer_role_statements

        for statement in memory_writer_role_statements():
            connection.execute(text(statement))
