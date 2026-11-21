# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Retain the exact prior generation and payload across operator-managed projection recovery."""

from alembic import op

revision = "0031_projection_recovery"
down_revision = "0030_projection_ack"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        ALTER TABLE canon_revision.projection_targets ADD COLUMN invalidated_at timestamptz;
        CREATE INDEX projection_invalidated_source ON canon_revision.projection_targets
            (tenant_id,workspace_id,source_id) WHERE invalidated_at IS NOT NULL;
        CREATE FUNCTION public.canon_projection_invalidate(j jsonb) RETURNS boolean
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            PERFORM canon_revision.projection_scope(j->>'tenant_id',j->>'workspace_id');
            IF NOT canon_revision.projection_route(j) OR NOT canon_revision.hold_promotion(
                j->>'tenant_id',j->>'workspace_id',j->>'source_id',j->>'operation_id',
                j->>'attempt_id',j->>'descriptor_sha256',j->>'version_id',j->>'extraction_id')
            THEN RETURN false; END IF;
            UPDATE canon_revision.projection_targets SET state='failed',invalidated_at=clock_timestamp()
                WHERE generation_id=(j->>'generation_id')::uuid AND target=j AND state='ready'
                      AND verified_at IS NOT NULL;
            RETURN FOUND;
        END $$;
        REVOKE ALL ON FUNCTION public.canon_projection_invalidate(jsonb) FROM PUBLIC;

        CREATE TABLE canon_revision.projection_recovery_history (
            generation_id uuid PRIMARY KEY,
            archived_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            previous jsonb NOT NULL,
            payload text NOT NULL
        );
        REVOKE ALL ON canon_revision.projection_recovery_history FROM PUBLIC;
        CREATE FUNCTION canon_revision.protect_archived_projection() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            IF TG_TABLE_NAME='projection_recovery_history' THEN
                RAISE EXCEPTION 'Archived projection history is immutable' USING ERRCODE='23514';
            END IF;
            IF EXISTS (SELECT 1 FROM canon_revision.projection_recovery_history h
                       WHERE h.generation_id=NEW.generation_id) THEN
                RAISE EXCEPTION 'Archived projection generations cannot be reused' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.protect_archived_projection() FROM PUBLIC;
        CREATE TRIGGER protect_recovery_history BEFORE UPDATE OR DELETE OR TRUNCATE
            ON canon_revision.projection_recovery_history FOR EACH STATEMENT
            EXECUTE FUNCTION canon_revision.protect_archived_projection();
        CREATE TRIGGER prevent_recovery_generation_reuse BEFORE INSERT OR UPDATE OF generation_id
            ON canon_revision.projection_targets FOR EACH ROW
            EXECUTE FUNCTION canon_revision.protect_archived_projection();
    """)


def downgrade() -> None:
    raise RuntimeError("Disable the projection route and retain its recovery history; apply a forward repair")
