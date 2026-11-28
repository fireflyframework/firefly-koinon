# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Durable sync contracts; execution is leased through canonical Jobs."""

from datetime import UTC, datetime
from uuid import UUID

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from koinon.workers.row_lock_schema import executor_lockable


class SourceMappingPolicy(Base):
    __tablename__ = "koinon_content_policies"
    __table_args__ = (
        CheckConstraint("api_version IN (1,2)", name="ck_content_policy_api_family"),
        ForeignKeyConstraint(
            ["tenant_id", "owner", "mapping_id"],
            [
                "koinon_content_mappings.tenant_id",
                "koinon_content_mappings.owner",
                "koinon_content_mappings.id",
            ],
        ),
        UniqueConstraint("tenant_id", "mapping_id", "id", name="uq_content_policy_identity"),
        UniqueConstraint(
            "tenant_id", "mapping_id", "id", "revision", name="uq_content_policy_pinned_revision"
        ),
        CheckConstraint("schema_version IN (1,2)", name="ck_content_policy_schema"),
        UniqueConstraint("tenant_id", "mapping_id", "revision", name="uq_content_policy_revision"),
        Index("ix_content_policy_owner", "tenant_id", "owner", "created_at", "id"),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    owner: Mapped[str] = mapped_column(String(512))
    mapping_id: Mapped[str] = mapped_column(String(64))
    revision: Mapped[int]
    api_version: Mapped[int] = mapped_column(SmallInteger, default=1, server_default="1")
    schema_version: Mapped[int] = mapped_column(default=1, server_default="1")
    mapping_revision: Mapped[int]
    authority_sha256: Mapped[str] = mapped_column(String(64))
    policy_json: Mapped[dict] = mapped_column(JSON)
    policy_sha256: Mapped[str] = mapped_column(String(64))
    root_ancestry_json: Mapped[list[str]] = mapped_column(JSON)
    review_id: Mapped[str] = mapped_column(String(64))
    review_digest: Mapped[str] = mapped_column(String(64))
    review_expires_at: Mapped[datetime] = mapped_column(UtcDateTime())
    accepted_by: Mapped[str | None] = mapped_column(String(512))
    accepted_session_hash: Mapped[str | None] = mapped_column(String(64))
    accepted_operation_id: Mapped[str | None] = mapped_column(String(64))
    accepted_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))


class SourcePolicyOperation(Base):
    """Retained policy review/apply receipt, separate from operational controls."""

    __tablename__ = "koinon_content_policy_operations"
    __table_args__ = (
        CheckConstraint("api_version IN (1,2)", name="ck_content_policy_operation_api_family"),
        ForeignKeyConstraint(
            ["tenant_id", "owner", "mapping_id"],
            [
                "koinon_content_mappings.tenant_id",
                "koinon_content_mappings.owner",
                "koinon_content_mappings.id",
            ],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "policy_id"],
            [
                "koinon_content_policies.tenant_id",
                "koinon_content_policies.mapping_id",
                "koinon_content_policies.id",
            ],
        ),
        UniqueConstraint("tenant_id", "owner", "operation_id", name="uq_content_policy_operation"),
        Index("ix_content_policy_operation_policy", "tenant_id", "mapping_id", "policy_id"),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    owner: Mapped[str] = mapped_column(String(512))
    operation_id: Mapped[str] = mapped_column(String(64))
    api_version: Mapped[int] = mapped_column(SmallInteger, default=1, server_default="1")
    action: Mapped[str] = mapped_column(String(32))
    mapping_id: Mapped[str] = mapped_column(String(64))
    policy_id: Mapped[str] = mapped_column(String(64))
    expected_policy_revision: Mapped[int | None]
    result_policy_revision: Mapped[int]
    payload_sha256: Mapped[str] = mapped_column(String(64))
    result_json: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))


class SourceSyncState(Base):
    __tablename__ = "koinon_content_sync_states"
    __table_args__ = (
        *(
            ForeignKeyConstraint(
                ["tenant_id", "mapping_id", column],
                [
                    "koinon_content_sync_runs.tenant_id",
                    "koinon_content_sync_runs.mapping_id",
                    "koinon_content_sync_runs.id",
                ],
                name=name,
                use_alter=True,
            )
            for column, name in (
                ("last_complete_check_run_id", "fk_content_state_check_run"),
                ("last_successful_sync_run_id", "fk_content_state_success_run"),
            )
        ),
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "accepted_policy_id"],
            [
                "koinon_content_policies.tenant_id",
                "koinon_content_policies.mapping_id",
                "koinon_content_policies.id",
            ],
        ),
        Index(
            "ix_content_sync_due",
            "next_run_at",
            "tenant_id",
            "mapping_id",
            postgresql_where=text("enabled AND next_run_at IS NOT NULL"),
        ),
        Index(
            "ix_content_scheduler_fair",
            text("scheduler_last_attempt_at NULLS FIRST"),
            "next_run_at",
            "tenant_id",
            "mapping_id",
            postgresql_where=text("enabled AND next_run_at IS NOT NULL"),
        ).ddl_if(dialect="postgresql"),
        CheckConstraint("scheduler_failure_count>=0", name="ck_content_scheduler_failure"),
        CheckConstraint("scan_observed_count>=0", name="ck_content_scan_count"),
        CheckConstraint("scan_max_items BETWEEN 100 AND 1000000", name="ck_content_scan_max"),
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "scheduler_claim_policy_id"],
            [
                "koinon_content_policies.tenant_id",
                "koinon_content_policies.mapping_id",
                "koinon_content_policies.id",
            ],
            name="fk_content_scheduler_policy",
        ),
    )
    mapping_id: Mapped[str] = mapped_column(ForeignKey("koinon_content_mappings.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    accepted_policy_id: Mapped[str] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column(default=False)
    revision: Mapped[int] = mapped_column(default=1)
    next_run_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    cursor_ciphertext: Mapped[bytes | None]
    scan_generation: Mapped[int] = mapped_column(default=0)
    last_complete_scan_generation: Mapped[int] = mapped_column(default=0)
    scan_observed_count: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    scan_max_items: Mapped[int | None]
    scheduler_last_attempt_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    scheduler_retry_not_before: Mapped[datetime | None] = mapped_column(UtcDateTime())
    scheduler_claim_token: Mapped[UUID | None] = mapped_column(Uuid)
    scheduler_claim_until: Mapped[datetime | None] = mapped_column(UtcDateTime())
    scheduler_claim_policy_id: Mapped[str | None] = mapped_column(String(64))
    scheduler_claim_control_revision: Mapped[int | None]
    scheduler_claim_occurrence_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    scheduler_failure_count: Mapped[int] = mapped_column(default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))
    last_complete_check_run_id: Mapped[str | None] = mapped_column(String(64))
    last_successful_sync_run_id: Mapped[str | None] = mapped_column(String(64))


class SourceControlOperation(Base):
    """Immutable, replayable control receipt; execution belongs to canonical Jobs."""

    __tablename__ = "koinon_content_control_operations"
    __table_args__ = (
        CheckConstraint("api_version IN (1,2)", name="ck_content_control_operation_api_family"),
        ForeignKeyConstraint(
            ["tenant_id", "owner", "mapping_id"],
            [
                "koinon_content_mappings.tenant_id",
                "koinon_content_mappings.owner",
                "koinon_content_mappings.id",
            ],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "target_run_id"],
            [
                "koinon_content_sync_runs.tenant_id",
                "koinon_content_sync_runs.mapping_id",
                "koinon_content_sync_runs.id",
            ],
            name="fk_content_control_run",
            use_alter=True,
        ),
        UniqueConstraint("tenant_id", "owner", "operation_id", name="uq_content_control_operation"),
        UniqueConstraint("tenant_id", "mapping_id", "id", name="uq_content_control_identity"),
        UniqueConstraint("tenant_id", "mapping_id", "result_revision", name="uq_content_control_revision"),
        Index(
            "ix_content_control_run",
            "tenant_id",
            "mapping_id",
            "target_run_id",
            postgresql_where=text("target_run_id IS NOT NULL"),
        ),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    owner: Mapped[str] = mapped_column(String(512))
    operation_id: Mapped[str] = mapped_column(String(64))
    api_version: Mapped[int] = mapped_column(SmallInteger, default=1, server_default="1")
    action: Mapped[str] = mapped_column(String(32))
    mapping_id: Mapped[str] = mapped_column(String(64))
    target_run_id: Mapped[str | None] = mapped_column(String(64))
    expected_revision: Mapped[int]
    result_revision: Mapped[int]
    payload_sha256: Mapped[str] = mapped_column(String(64))
    result_json: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))


@executor_lockable
class SourceSyncRun(Base):
    __tablename__ = "koinon_content_sync_runs"
    __table_args__ = (
        CheckConstraint("telemetry_revision>=0", name="ck_content_run_telemetry"),
        CheckConstraint(
            "(source_checked_at IS NULL AND source_check_kind IS NULL) OR "
            "(source_checked_at IS NOT NULL AND source_check_kind IS NOT NULL "
            "AND source_check_kind IN ('full','changes'))",
            name="ck_content_run_check_fact",
        ),
        CheckConstraint(
            "(completion_outcome IS NULL AND completion_evidence_version IS NULL) OR "
            "(completion_outcome IS NOT NULL AND completion_evidence_version IS NOT NULL AND "
            "completion_outcome IN ('changes_applied','no_changes') AND "
            "completion_evidence_version IN (1,2) AND source_checked_at IS NOT NULL AND "
            "finished_at IS NOT NULL AND status='succeeded')",
            name="ck_content_run_completion_fact",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "policy_id"],
            [
                "koinon_content_policies.tenant_id",
                "koinon_content_policies.mapping_id",
                "koinon_content_policies.id",
            ],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "cancel_operation_id"],
            [
                "koinon_content_control_operations.tenant_id",
                "koinon_content_control_operations.mapping_id",
                "koinon_content_control_operations.id",
            ],
            name="fk_content_run_cancel",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "retry_of_run_id"],
            [
                "koinon_content_sync_runs.tenant_id",
                "koinon_content_sync_runs.mapping_id",
                "koinon_content_sync_runs.id",
            ],
            name="fk_content_run_retry",
        ),
        Index(
            "ix_content_run_retry",
            "tenant_id",
            "mapping_id",
            "retry_of_run_id",
            postgresql_where=text("retry_of_run_id IS NOT NULL"),
        ),
        UniqueConstraint("tenant_id", "mapping_id", "id", name="uq_content_run_identity"),
        UniqueConstraint("tenant_id", "mapping_id", "operation_id", name="uq_content_run_operation"),
        UniqueConstraint("tenant_id", "mapping_id", "occurrence_key", name="uq_content_run_occurrence"),
        Index(
            "uq_content_run_active",
            "tenant_id",
            "mapping_id",
            unique=True,
            postgresql_where=text("status IN ('queued','running','reconciling')"),
        ),
        Index("ix_content_run_history", "tenant_id", "mapping_id", "created_at", "id"),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    mapping_id: Mapped[str] = mapped_column(String(64))
    policy_id: Mapped[str] = mapped_column(String(64))
    mapping_revision: Mapped[int]
    connection_revision: Mapped[int]
    job_id: Mapped[str] = mapped_column(ForeignKey("lattice_jobs.id"), unique=True)
    trigger_kind: Mapped[str] = mapped_column(String(32))
    operation_id: Mapped[str] = mapped_column(String(64))
    payload_sha256: Mapped[str] = mapped_column(String(64))
    occurrence_key: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), default="queued")
    page_sequence: Mapped[int] = mapped_column(default=0)
    cursor_ciphertext: Mapped[bytes | None]
    scan_generation: Mapped[int]
    enumeration_complete: Mapped[bool] = mapped_column(default=False)
    counters_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    cancel_requested_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), default=None)
    cancel_operation_id: Mapped[str | None] = mapped_column(String(64), default=None)
    retry_of_run_id: Mapped[str | None] = mapped_column(String(64), default=None)
    source_checked_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    source_check_kind: Mapped[str | None] = mapped_column(String(16))
    completion_outcome: Mapped[str | None] = mapped_column(String(32))
    completion_evidence_version: Mapped[int | None]
    telemetry_revision: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    processing_revision: Mapped[str | None] = mapped_column(String(64))


class SourceFileProcessingResolution(Base):
    """One immutable accepted processing choice for one admitted file generation."""

    __tablename__ = "koinon_content_file_processing_resolutions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "object_id"],
            [
                "koinon_content_objects.tenant_id",
                "koinon_content_objects.mapping_id",
                "koinon_content_objects.id",
            ],
            name="fk_content_resolution_object",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "policy_id", "policy_revision"],
            [
                "koinon_content_policies.tenant_id",
                "koinon_content_policies.mapping_id",
                "koinon_content_policies.id",
                "koinon_content_policies.revision",
            ],
            name="fk_content_resolution_policy",
        ),
        UniqueConstraint(
            "tenant_id", "mapping_id", "object_id", "generation", name="uq_content_resolution_generation"
        ),
        UniqueConstraint(
            "tenant_id", "mapping_id", "object_id", "generation", "id", name="uq_content_resolution_identity"
        ),
        UniqueConstraint(
            "tenant_id", "mapping_id", "object_id", "id", name="uq_content_resolution_object_identity"
        ),
        CheckConstraint("generation BETWEEN 1 AND 2147483647", name="ck_content_resolution_generation"),
        CheckConstraint("resolved_mode IN ('document','dataset')", name="ck_content_resolution_mode"),
        CheckConstraint(
            "policy_revision BETWEEN 1 AND 2147483647", name="ck_content_resolution_policy_revision"
        ),
        Index("ix_content_resolution_policy", "tenant_id", "mapping_id", "policy_id", "policy_revision"),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    mapping_id: Mapped[str] = mapped_column(String(64))
    object_id: Mapped[str] = mapped_column(String(64))
    generation: Mapped[int]
    policy_id: Mapped[str] = mapped_column(String(64))
    policy_revision: Mapped[int]
    remote_version: Mapped[str] = mapped_column(String(2048))
    routing_revision: Mapped[str] = mapped_column(String(64))
    processing_revision: Mapped[str] = mapped_column(String(64))
    resolved_mode: Mapped[str] = mapped_column(String(32))
    resolved_format: Mapped[str] = mapped_column(String(128))
    export_mime: Mapped[str | None] = mapped_column(String(255))
    resolution_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))


class SourceSyncWork(Base):
    __tablename__ = "koinon_content_sync_work"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "object_id", "generation", "processing_resolution_id"],
            [
                "koinon_content_file_processing_resolutions.tenant_id",
                "koinon_content_file_processing_resolutions.mapping_id",
                "koinon_content_file_processing_resolutions.object_id",
                "koinon_content_file_processing_resolutions.generation",
                "koinon_content_file_processing_resolutions.id",
            ],
            name="fk_content_work_resolution",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "object_id"],
            [
                "koinon_content_objects.tenant_id",
                "koinon_content_objects.mapping_id",
                "koinon_content_objects.id",
            ],
        ),
        UniqueConstraint(
            "tenant_id", "mapping_id", "object_id", "generation", name="uq_content_work_generation"
        ),
        UniqueConstraint(
            "tenant_id", "mapping_id", "object_id", "generation", "id", name="uq_content_work_identity"
        ),
        Index("ix_content_work_pending", "tenant_id", "mapping_id", "status", "id"),
        Index("ix_content_work_resolution", "processing_resolution_id"),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    mapping_id: Mapped[str] = mapped_column(String(64))
    object_id: Mapped[str] = mapped_column(String(64))
    generation: Mapped[int]
    processing_resolution_id: Mapped[str | None] = mapped_column(String(64))
    remote_version: Mapped[str | None] = mapped_column(String(2048))
    event_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="admitted")
    error_code: Mapped[str | None] = mapped_column(String(64))
    attempt_id: Mapped[str | None] = mapped_column(ForeignKey("koinon_content_imports.id"))
    expected_local_revision: Mapped[str | None] = mapped_column(String(128))
    expected_sha256: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))


class SourceSyncObservation(Base):
    __tablename__ = "koinon_content_sync_observations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "run_id"],
            [
                "koinon_content_sync_runs.tenant_id",
                "koinon_content_sync_runs.mapping_id",
                "koinon_content_sync_runs.id",
            ],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "object_id", "generation", "work_id"],
            [
                "koinon_content_sync_work.tenant_id",
                "koinon_content_sync_work.mapping_id",
                "koinon_content_sync_work.object_id",
                "koinon_content_sync_work.generation",
                "koinon_content_sync_work.id",
            ],
        ),
        UniqueConstraint("run_id", "page_sequence", "item_sequence", name="uq_content_observation_position"),
        UniqueConstraint(
            "tenant_id", "mapping_id", "object_id", "work_id", "id", name="uq_content_observation_publication"
        ),
        Index("ix_content_observation_work", "work_id"),
        Index("ix_content_observation_run_work", "tenant_id", "mapping_id", "run_id", "work_id"),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    mapping_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str] = mapped_column(String(64))
    page_sequence: Mapped[int]
    item_sequence: Mapped[int]
    object_id: Mapped[str] = mapped_column(String(64))
    generation: Mapped[int]
    remote_version: Mapped[str | None] = mapped_column(String(2048))
    event_json: Mapped[dict] = mapped_column(JSON)
    event_sha256: Mapped[str] = mapped_column(String(64))
    work_id: Mapped[str] = mapped_column(String(64))
    observed_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))


class SourceSyncCompletionEvidence(Base):
    """Immutable checked identities; never a substitute for current reader authority."""

    __tablename__ = "koinon_content_sync_completion_evidence"
    __table_args__ = (
        # Metadata-only databases have no private verifier. The deployment migration
        # replaces this check with the scoped foreign key and guarded receipt.
        CheckConstraint(
            "publication_adoption_id IS NULL AND adoption_sha256 IS NULL",
            name="ck_content_completion_adoption",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "object_id", "generation", "processing_resolution_id"],
            [
                "koinon_content_file_processing_resolutions.tenant_id",
                "koinon_content_file_processing_resolutions.mapping_id",
                "koinon_content_file_processing_resolutions.object_id",
                "koinon_content_file_processing_resolutions.generation",
                "koinon_content_file_processing_resolutions.id",
            ],
            name="fk_content_completion_resolution",
            use_alter=True,
        ),
        CheckConstraint(
            "evidence_version IN (1,2) AND "
            "((processing_resolution_id IS NULL AND resolution_sha256 IS NULL) OR "
            "(evidence_version=2 AND processing_resolution_id IS NOT NULL "
            "AND resolution_sha256 IS NOT NULL))",
            name="ck_content_completion_resolution",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "run_id"],
            [
                "koinon_content_sync_runs.tenant_id",
                "koinon_content_sync_runs.mapping_id",
                "koinon_content_sync_runs.id",
            ],
            name="fk_content_completion_run",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "object_id", "generation", "work_id"],
            [
                "koinon_content_sync_work.tenant_id",
                "koinon_content_sync_work.mapping_id",
                "koinon_content_sync_work.object_id",
                "koinon_content_sync_work.generation",
                "koinon_content_sync_work.id",
            ],
            name="fk_content_completion_work",
        ),
        CheckConstraint(
            "outcome IN ('searchable_file','synchronized_folder','skipped','retired','unchanged')",
            name="ck_content_completion_outcome",
        ),
        CheckConstraint(
            "NOT changed OR outcome IN ('searchable_file','synchronized_folder','retired')",
            name="ck_content_completion_changed",
        ),
        Index("ix_content_completion_work", "work_id"),
        Index("ix_content_completion_attempt", "attempt_id"),
        Index("ix_content_completion_resolution", "processing_resolution_id"),
    )
    tenant_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    mapping_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    work_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    object_id: Mapped[str] = mapped_column(String(64))
    generation: Mapped[int]
    evidence_version: Mapped[int] = mapped_column(default=1, server_default="1")
    processing_resolution_id: Mapped[str | None] = mapped_column(String(64))
    resolution_sha256: Mapped[str | None] = mapped_column(String(64))
    publication_adoption_id: Mapped[str | None] = mapped_column(String(64))
    adoption_sha256: Mapped[str | None] = mapped_column(String(64))
    attempt_id: Mapped[str | None] = mapped_column(ForeignKey("koinon_content_imports.id"))
    published_native_version_id: Mapped[str | None] = mapped_column(String(64))
    published_local_revision: Mapped[str | None] = mapped_column(String(128))
    published_sha256: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(32))
    changed: Mapped[bool]


class SourceFolderBinding(Base):
    __tablename__ = "koinon_content_folder_bindings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id"], ["koinon_content_mappings.tenant_id", "koinon_content_mappings.id"]
        ),
        Index("ix_content_folder_local", "local_folder_id"),
    )
    tenant_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    mapping_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    remote_folder_id: Mapped[str] = mapped_column(String(1024), primary_key=True)
    local_folder_id: Mapped[str] = mapped_column(ForeignKey("lattice_catalog.id"))
    remote_parent_id: Mapped[str | None] = mapped_column(String(1024))
    local_parent_id: Mapped[str] = mapped_column(ForeignKey("lattice_catalog.id"))
    ancestry_json: Mapped[list[str]] = mapped_column(JSON)
    revision: Mapped[int] = mapped_column(default=1)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))


class SourceFolderPublication(Base):
    """Retained exact source observation for one canonical folder publication."""

    __tablename__ = "koinon_content_folder_publications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "object_id"],
            [
                "koinon_content_objects.tenant_id",
                "koinon_content_objects.mapping_id",
                "koinon_content_objects.id",
            ],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "mapping_id", "object_id", "work_id", "observation_id"],
            [
                "koinon_content_sync_observations.tenant_id",
                "koinon_content_sync_observations.mapping_id",
                "koinon_content_sync_observations.object_id",
                "koinon_content_sync_observations.work_id",
                "koinon_content_sync_observations.id",
            ],
        ),
        UniqueConstraint(
            "tenant_id", "mapping_id", "object_id", "observation_id", name="uq_content_folder_observation"
        ),
        UniqueConstraint("local_folder_id", "canonical_revision", name="uq_content_folder_revision"),
        UniqueConstraint("previous_publication_id", name="uq_content_folder_successor"),
        CheckConstraint("canonical_revision>0", name="ck_content_folder_revision"),
        Index("ix_content_folder_publication_history", "tenant_id", "local_folder_id", "canonical_revision"),
        Index("ix_content_folder_publication_parent", "local_parent_id"),
        Index("ix_content_folder_publication_observation", "observation_id"),
        Index("ix_content_folder_publication_work", "work_id"),
        Index(
            "uq_content_folder_initial",
            "local_folder_id",
            unique=True,
            postgresql_where=text("previous_publication_id IS NULL"),
        ),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    mapping_id: Mapped[str] = mapped_column(String(64))
    object_id: Mapped[str] = mapped_column(String(64))
    observation_id: Mapped[str] = mapped_column(String(64))
    work_id: Mapped[str] = mapped_column(String(64))
    local_folder_id: Mapped[str] = mapped_column(ForeignKey("lattice_catalog.id"))
    local_parent_id: Mapped[str] = mapped_column(ForeignKey("lattice_catalog.id"))
    canonical_revision: Mapped[int] = mapped_column(BigInteger)
    canonical_sha256: Mapped[str] = mapped_column(String(64))
    previous_publication_id: Mapped[str | None] = mapped_column(
        ForeignKey("koinon_content_folder_publications.id")
    )
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))


class SourceImportedAsset(Base):
    __tablename__ = "koinon_content_imported_assets"
    __table_args__ = (
        UniqueConstraint("tenant_id", "source_id", "asset_id", name="uq_content_imported_asset_identity"),
        Index("ix_content_imported_source", "tenant_id", "source_id"),
    )
    asset_id: Mapped[str] = mapped_column(ForeignKey("lattice_catalog.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("lattice_tenants.id"))
    source_id: Mapped[str] = mapped_column(ForeignKey("lattice_catalog.id"))
    initial_attempt_id: Mapped[str] = mapped_column(ForeignKey("koinon_content_imports.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))


class SourceImportedVersion(Base):
    __tablename__ = "koinon_content_imported_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "source_id", "asset_id"],
            [
                "koinon_content_imported_assets.tenant_id",
                "koinon_content_imported_assets.source_id",
                "koinon_content_imported_assets.asset_id",
            ],
        ),
        UniqueConstraint(
            "tenant_id",
            "domain",
            "native_workspace_id",
            "native_asset_id",
            "native_version_id",
            name="uq_content_imported_native_version",
        ),
        Index("ix_content_imported_version_asset", "tenant_id", "asset_id", "created_at"),
        CheckConstraint("domain IN ('canon','structured')", name="ck_content_imported_domain"),
    )
    attempt_id: Mapped[str] = mapped_column(ForeignKey("koinon_content_imports.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    source_id: Mapped[str] = mapped_column(String(64))
    asset_id: Mapped[str] = mapped_column(String(64))
    domain: Mapped[str] = mapped_column(String(32))
    native_workspace_id: Mapped[str] = mapped_column(String(64))
    native_source_id: Mapped[str] = mapped_column(String(64))
    native_asset_id: Mapped[str] = mapped_column(String(64))
    native_version_id: Mapped[str] = mapped_column(String(64))
    extraction_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))
