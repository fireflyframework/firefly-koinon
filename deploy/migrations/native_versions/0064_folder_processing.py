# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Expand immutable folder routing without reclassifying historical evidence.

Deploy before schema2 producers. Existing rows keep schema1 and null route links.
Rollback disables schema2 execution and retains the expanded schema; repair
forward. This migration does not authorize legacy mapping conversion.
"""

import sqlalchemy as sa
from alembic import op

revision = "koinon_0064_folder_processing"
down_revision = "koinon_0063_sync_operational"


def _present(table, name):
    return op.get_bind().scalar(
        sa.text(
            "SELECT 1 FROM pg_constraint WHERE conname=:name AND conrelid=to_regclass(:table)"
        ),
        {"name": name, "table": "public." + table},
    )


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Folder processing integrity requires PostgreSQL")
    from koinon.integrations.content_sources.folder_processing_guards import statements

    # Validate frozen predecessor assembly before any DDL or autocommit boundary.
    guards = tuple(statements())
    with op.get_context().autocommit_block():
        invalid = op.get_bind().scalar(
            sa.text(
                "SELECT NOT indisvalid FROM pg_index WHERE indexrelid="
                "to_regclass('public.uq_content_policy_pinned_revision')"
            )
        )
        if invalid:
            op.execute(
                "DROP INDEX CONCURRENTLY public.uq_content_policy_pinned_revision"
            )
        op.execute(
            "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS uq_content_policy_pinned_revision "
            "ON public.koinon_content_policies(tenant_id,mapping_id,id,revision)"
        )
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    if not _present("koinon_content_policies", "uq_content_policy_pinned_revision"):
        op.execute(
            "ALTER TABLE public.koinon_content_policies ADD CONSTRAINT "
            "uq_content_policy_pinned_revision UNIQUE USING INDEX uq_content_policy_pinned_revision"
        )
    for table in ("koinon_content_mappings", "koinon_content_policies"):
        op.execute(
            f"ALTER TABLE public.{table} ADD COLUMN IF NOT EXISTS schema_version integer NOT NULL DEFAULT 1"
        )
    for table in ("koinon_content_sync_work", "koinon_content_imports"):
        op.execute(
            f"ALTER TABLE public.{table} ADD COLUMN IF NOT EXISTS processing_resolution_id varchar(64)"
        )
    for table in (
        "koinon_content_publication_baselines",
        "koinon_content_sync_completion_evidence",
    ):
        op.execute(
            f"ALTER TABLE public.{table} "
            "ADD COLUMN IF NOT EXISTS evidence_version integer NOT NULL DEFAULT 1, "
            "ADD COLUMN IF NOT EXISTS processing_resolution_id varchar(64), "
            "ADD COLUMN IF NOT EXISTS resolution_sha256 varchar(64)"
        )
    op.execute("""CREATE TABLE IF NOT EXISTS public.koinon_content_file_processing_resolutions (
        id varchar(64) PRIMARY KEY,
        tenant_id varchar(64) NOT NULL,
        mapping_id varchar(64) NOT NULL,
        object_id varchar(64) NOT NULL,
        generation integer NOT NULL,
        policy_id varchar(64) NOT NULL,
        policy_revision integer NOT NULL,
        remote_version varchar(2048) NOT NULL,
        routing_revision varchar(64) NOT NULL,
        processing_revision varchar(64) NOT NULL,
        resolved_mode varchar(32) NOT NULL,
        resolved_format varchar(128) NOT NULL,
        export_mime varchar(255),
        resolution_sha256 varchar(64) NOT NULL,
        created_at timestamptz NOT NULL,
        CONSTRAINT fk_content_resolution_object FOREIGN KEY (tenant_id,mapping_id,object_id)
            REFERENCES public.koinon_content_objects(tenant_id,mapping_id,id),
        CONSTRAINT fk_content_resolution_policy FOREIGN KEY (tenant_id,mapping_id,policy_id,policy_revision)
            REFERENCES public.koinon_content_policies(tenant_id,mapping_id,id,revision),
        CONSTRAINT uq_content_resolution_generation UNIQUE (tenant_id,mapping_id,object_id,generation),
        CONSTRAINT uq_content_resolution_identity UNIQUE (tenant_id,mapping_id,object_id,generation,id),
        CONSTRAINT uq_content_resolution_object_identity UNIQUE (tenant_id,mapping_id,object_id,id),
        CONSTRAINT ck_content_resolution_generation CHECK (generation BETWEEN 1 AND 2147483647),
        CONSTRAINT ck_content_resolution_policy_revision CHECK (policy_revision BETWEEN 1 AND 2147483647),
        CONSTRAINT ck_content_resolution_mode CHECK (resolved_mode IN ('document','dataset'))
    )""")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_content_resolution_policy "
        "ON public.koinon_content_file_processing_resolutions(tenant_id,mapping_id,policy_id,policy_revision)"
    )
    generation_resolution = (
        "FOREIGN KEY (tenant_id,mapping_id,object_id,generation,processing_resolution_id) "
        "REFERENCES public.koinon_content_file_processing_resolutions(tenant_id,mapping_id,object_id,generation,id)"
    )
    constraints = {
        "koinon_content_mappings": {
            "ck_content_mapping_schema": "CHECK (schema_version IN (1,2))"
        },
        "koinon_content_policies": {
            "ck_content_policy_schema": "CHECK (schema_version IN (1,2))"
        },
        "koinon_content_sync_work": {
            "fk_content_work_resolution": generation_resolution
        },
        "koinon_content_imports": {
            "fk_content_import_resolution": generation_resolution
        },
        "koinon_content_publication_baselines": {
            "fk_content_publication_resolution": "FOREIGN KEY (tenant_id,mapping_id,object_id,processing_resolution_id) "
            "REFERENCES public.koinon_content_file_processing_resolutions(tenant_id,mapping_id,object_id,id)",
            "ck_content_publication_resolution": "CHECK ((evidence_version=1 AND processing_resolution_id IS NULL "
            "AND resolution_sha256 IS NULL) OR (evidence_version=2 AND processing_resolution_id IS NOT NULL "
            "AND resolution_sha256 IS NOT NULL))",
        },
        "koinon_content_sync_completion_evidence": {
            "fk_content_completion_resolution": generation_resolution,
            "ck_content_completion_resolution": "CHECK (evidence_version IN (1,2) AND "
            "((processing_resolution_id IS NULL AND resolution_sha256 IS NULL) OR "
            "(evidence_version=2 AND processing_resolution_id IS NOT NULL AND resolution_sha256 IS NOT NULL)))",
        },
        "koinon_content_sync_runs": {
            "ck_content_run_completion_fact": "CHECK ((completion_outcome IS NULL AND completion_evidence_version IS NULL) "
            "OR (completion_outcome IS NOT NULL AND completion_evidence_version IS NOT NULL AND "
            "completion_outcome IN ('changes_applied','no_changes') AND completion_evidence_version IN (1,2) "
            "AND source_checked_at IS NOT NULL AND finished_at IS NOT NULL AND status='succeeded'))",
        },
    }
    op.execute(
        "ALTER TABLE public.koinon_content_sync_runs DROP CONSTRAINT IF EXISTS ck_content_run_completion_fact"
    )
    for table, definitions in constraints.items():
        for name, definition in definitions.items():
            if not _present(table, name):
                op.execute(
                    f"ALTER TABLE public.{table} ADD CONSTRAINT {name} {definition} NOT VALID"
                )
    for statement in guards:
        op.execute(statement)
    indexes = (
        (
            "ix_content_mapping_schema_owner",
            "koinon_content_mappings",
            "tenant_id,owner,schema_version",
        ),
        (
            "ix_content_work_resolution",
            "koinon_content_sync_work",
            "processing_resolution_id",
        ),
        (
            "ix_content_import_resolution",
            "koinon_content_imports",
            "processing_resolution_id",
        ),
        (
            "ix_content_publication_resolution",
            "koinon_content_publication_baselines",
            "processing_resolution_id",
        ),
        (
            "ix_content_completion_resolution",
            "koinon_content_sync_completion_evidence",
            "processing_resolution_id",
        ),
    )
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout='5s'")
        try:
            for name, table, columns in indexes:
                invalid = op.get_bind().scalar(
                    sa.text(
                        "SELECT NOT indisvalid FROM pg_index WHERE indexrelid=to_regclass(:name)"
                    ),
                    {"name": "public." + name},
                )
                if invalid:
                    op.execute(f"DROP INDEX CONCURRENTLY public.{name}")
                op.execute(
                    f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON public.{table}({columns})"
                )
            for table, definitions in constraints.items():
                for name in definitions:
                    op.execute(f"ALTER TABLE public.{table} VALIDATE CONSTRAINT {name}")
        finally:
            op.execute("RESET lock_timeout")


def downgrade():
    raise RuntimeError(
        "Retain processing and publication evidence; disable schema2 execution and repair forward"
    )
