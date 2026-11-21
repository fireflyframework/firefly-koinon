# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Seek eligible worker jobs by tenant and persist each job family's scheduling turn."""

import sqlalchemy as sa
from alembic import op

revision = "koinon_0087_worker_fairness"
down_revision = "koinon_0086_credential_presence"


def upgrade():
    indexes = {
        "ix_jobs_queued_tenant_head": "(kind,tenant_id,available_at,created_at,id) WHERE status='queued'",
        "ix_jobs_worker_leases": "(kind,lease_until,tenant_id) WHERE status='running'",
    }
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout='5s'")
        try:
            for name, definition in indexes.items():
                invalid = op.get_bind().scalar(
                    sa.text(
                        "SELECT NOT indisvalid FROM pg_index WHERE indexrelid=to_regclass(:name)"
                    ),
                    {"name": "public." + name},
                )
                if invalid:
                    op.execute(f"DROP INDEX CONCURRENTLY public.{name}")
                op.execute(
                    f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON public.lattice_jobs{definition}"
                )
        finally:
            op.execute("RESET lock_timeout")
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("""
        ALTER TABLE public.koinon_bulk_quotas
            ADD COLUMN IF NOT EXISTS last_intake_tenant varchar(64),
            ADD COLUMN IF NOT EXISTS last_query_tenant varchar(64)
    """)

    op.execute("""
        CREATE OR REPLACE FUNCTION public.koinon_bulk_quotas_guard() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $$
        DECLARE
            mutable text[] := ARRAY['reserved_bytes','active_uploads'];
        BEGIN
            IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Retain bulk originals and receipts'; END IF;
            IF OLD.id='global:workers' THEN
                mutable := mutable || ARRAY['last_intake_tenant','last_query_tenant'];
            END IF;
            IF (to_jsonb(NEW) - mutable) IS DISTINCT FROM (to_jsonb(OLD) - mutable)
               OR NEW.reserved_bytes < OLD.reserved_bytes THEN
                RAISE EXCEPTION 'Immutable bulk identity or receipt';
            END IF;
            RETURN NEW;
        END $$
    """)


def downgrade():
    raise RuntimeError(
        "Forward only. The previous scheduler ignores both nullable cursors and indexes."
    )
