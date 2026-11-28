# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Hold the actual content mutation counters through the authorized historical read."""

from alembic import op

revision = "0035_recorded_part_fence"
down_revision = "0034_recorded_predicates"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION public.canon_lock_recorded_part(
            t text, w text, s text, expected_installation uuid, expected_epoch bigint, expected_truncations bigint
        ) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
        SET search_path=pg_catalog SET lock_timeout='2s' AS $$
        BEGIN
            IF current_setting('app.tenant_id',true) IS DISTINCT FROM t
                OR current_setting('app.workspace_id',true) IS DISTINCT FROM w
                OR t IS NULL OR w IS NULL OR s IS NULL THEN RETURN false; END IF;
            PERFORM 1 FROM canon_revision.predicate_store
              WHERE singleton AND installation=expected_installation AND truncations=expected_truncations
              FOR SHARE;
            IF NOT FOUND THEN RETURN false; END IF;
            PERFORM 1 FROM canon_revision.document_content_epochs
              WHERE tenant_id=t AND workspace_id=w AND source_id=s AND epoch=expected_epoch
              FOR SHARE;
            RETURN FOUND;
        END $$;
        REVOKE ALL ON FUNCTION public.canon_lock_recorded_part(text,text,text,uuid,bigint,bigint) FROM PUBLIC;
    """)


def downgrade():
    op.execute("DROP FUNCTION public.canon_lock_recorded_part(text,text,text,uuid,bigint,bigint)")
