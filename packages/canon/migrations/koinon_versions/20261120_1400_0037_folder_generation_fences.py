# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Register Canon writers for large paused-folder reviews when Koinon is installed."""

from alembic import op

revision = "0037_folder_generations"
down_revision = "0036_adoption_document_epoch"


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("""
        CREATE FUNCTION canon_revision.register_folder_writers() RETURNS void
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $$
        BEGIN
            IF to_regprocedure('koinon_adoption.install_canon_folder_writers()') IS NOT NULL THEN
                PERFORM koinon_adoption.install_canon_folder_writers();
            END IF;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.register_folder_writers() FROM PUBLIC;
        SELECT canon_revision.register_folder_writers();
    """)


def downgrade():
    raise RuntimeError("Disable large-folder starts and repair the writer fences forward.")
