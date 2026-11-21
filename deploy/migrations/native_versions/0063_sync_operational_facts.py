# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Retain qualified synchronization facts without inventing historical success.

Build the history lookup index concurrently, then expand nullable columns and
guards under a bounded lock. Interrupted index creation is repaired on retry;
transactional expansion is idempotent if later constraint validation times out.
Deploy producers after this migration. Disable new presentation on rollback,
retain evidence, and repair forward instead of downgrading.
"""

import sqlalchemy as sa
from alembic import op

revision = "koinon_0063_sync_operational"
down_revision = "koinon_0062_memory_writer_roles"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Synchronization operational integrity requires PostgreSQL")
    from koinon.integrations.content_sources.sync_operational_guards import statements

    with op.get_context().autocommit_block():
        invalid = op.get_bind().scalar(
            sa.text(
                "SELECT NOT indisvalid FROM pg_index WHERE indexrelid="
                "to_regclass('public.ix_content_observation_run_work')"
            )
        )
        if invalid:
            op.execute("DROP INDEX CONCURRENTLY public.ix_content_observation_run_work")
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_content_observation_run_work "
            "ON public.koinon_content_sync_observations(tenant_id,mapping_id,run_id,work_id)"
        )
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    op.execute("""ALTER TABLE public.koinon_content_sync_runs
      ADD COLUMN IF NOT EXISTS source_checked_at timestamptz,
      ADD COLUMN IF NOT EXISTS source_check_kind varchar(16),
      ADD COLUMN IF NOT EXISTS completion_outcome varchar(32),
      ADD COLUMN IF NOT EXISTS completion_evidence_version integer,
      ADD COLUMN IF NOT EXISTS telemetry_revision bigint NOT NULL DEFAULT 0,
      ADD COLUMN IF NOT EXISTS processing_revision varchar(64)""")
    op.execute("""ALTER TABLE public.koinon_content_sync_states
      ADD COLUMN IF NOT EXISTS last_complete_check_run_id varchar(64),
      ADD COLUMN IF NOT EXISTS last_successful_sync_run_id varchar(64)""")
    op.execute("""ALTER TABLE public.koinon_content_mapping_validations
      ADD COLUMN IF NOT EXISTS processing_revision varchar(64)""")
    op.execute("""CREATE TABLE IF NOT EXISTS public.koinon_content_sync_completion_evidence (
        tenant_id varchar(64) NOT NULL,
        mapping_id varchar(64) NOT NULL,
        run_id varchar(64) NOT NULL,
        work_id varchar(64) NOT NULL,
        object_id varchar(64) NOT NULL,
        generation integer NOT NULL,
        attempt_id varchar(64) REFERENCES public.koinon_content_imports(id),
        published_native_version_id varchar(64),
        published_local_revision varchar(128),
        published_sha256 varchar(64),
        outcome varchar(32) NOT NULL,
        changed boolean NOT NULL,
        PRIMARY KEY (tenant_id,mapping_id,run_id,work_id),
        CONSTRAINT fk_content_completion_run FOREIGN KEY (tenant_id,mapping_id,run_id)
            REFERENCES public.koinon_content_sync_runs(tenant_id,mapping_id,id),
        CONSTRAINT fk_content_completion_work FOREIGN KEY (tenant_id,mapping_id,object_id,generation,work_id)
            REFERENCES public.koinon_content_sync_work(tenant_id,mapping_id,object_id,generation,id),
        CONSTRAINT ck_content_completion_outcome
            CHECK (outcome IN ('searchable_file','synchronized_folder','skipped','retired','unchanged')),
        CONSTRAINT ck_content_completion_changed
            CHECK (NOT changed OR outcome IN ('searchable_file','synchronized_folder','retired'))
    )""")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_content_completion_attempt "
        "ON public.koinon_content_sync_completion_evidence(attempt_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_content_completion_work "
        "ON public.koinon_content_sync_completion_evidence(work_id)"
    )
    constraints = {
        "koinon_content_sync_runs": {
            "ck_content_run_telemetry": "CHECK(telemetry_revision>=0)",
            "ck_content_run_check_fact": "CHECK((source_checked_at IS NULL AND source_check_kind IS NULL) "
            "OR (source_checked_at IS NOT NULL AND source_check_kind IS NOT NULL "
            "AND source_check_kind IN ('full','changes')))",
            "ck_content_run_completion_fact": "CHECK((completion_outcome IS NULL AND "
            "completion_evidence_version IS NULL) OR (completion_outcome IS NOT NULL AND "
            "completion_evidence_version IS NOT NULL AND completion_outcome IN ('changes_applied','no_changes') "
            "AND completion_evidence_version=1 AND source_checked_at IS NOT NULL "
            "AND finished_at IS NOT NULL AND status='succeeded'))",
        },
        "koinon_content_sync_states": {
            "fk_content_state_check_run": "FOREIGN KEY(tenant_id,mapping_id,last_complete_check_run_id) "
            "REFERENCES public.koinon_content_sync_runs(tenant_id,mapping_id,id)",
            "fk_content_state_success_run": "FOREIGN KEY(tenant_id,mapping_id,last_successful_sync_run_id) "
            "REFERENCES public.koinon_content_sync_runs(tenant_id,mapping_id,id)",
        },
    }
    for table, definitions in constraints.items():
        for name, definition in definitions.items():
            present = op.get_bind().scalar(
                sa.text(
                    "SELECT 1 FROM pg_constraint WHERE conname=:name AND conrelid=to_regclass(:table)"
                ),
                {"name": name, "table": "public." + table},
            )
            if not present:
                op.execute(
                    f"ALTER TABLE public.{table} ADD CONSTRAINT {name} {definition} NOT VALID"
                )
    for statement in statements():
        op.execute(statement)
    # Release expansion locks before validating old rows with a weaker lock.
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout='5s'")
        try:
            for table, definitions in constraints.items():
                for name in definitions:
                    op.execute(f"ALTER TABLE public.{table} VALIDATE CONSTRAINT {name}")
        finally:
            op.execute("RESET lock_timeout")


def downgrade():
    raise RuntimeError(
        "Retain synchronization evidence; disable new readers and repair forward"
    )
