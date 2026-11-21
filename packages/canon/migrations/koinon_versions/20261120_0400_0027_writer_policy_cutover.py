# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Keep the native publication epoch stable until its reader commits."""

from alembic import op

revision = "0027_writer_policy_cutover"
down_revision = "0026_source_lookup_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        CREATE FUNCTION canon_revision.fence_writer_policy_cutover() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $$
        BEGIN
            -- Publication checks retain ACCESS SHARE on this table until commit.
            -- Fail immediately so a busy cutover releases its guarded-table locks.
            LOCK TABLE canon_revision.writer_policy IN ACCESS EXCLUSIVE MODE NOWAIT;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.fence_writer_policy_cutover() FROM PUBLIC;
        CREATE TRIGGER fence_writer_policy_cutover BEFORE UPDATE ON canon_revision.writer_policy
            FOR EACH STATEMENT EXECUTE FUNCTION canon_revision.fence_writer_policy_cutover();
    """)


def downgrade() -> None:
    raise RuntimeError("Keep the native epoch fence and apply a forward migration")
