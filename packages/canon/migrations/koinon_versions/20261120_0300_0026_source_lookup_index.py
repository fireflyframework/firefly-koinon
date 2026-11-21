# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Index scoped Canon version lookups in version ID order while writers remain online.

Rerun after an interrupted build. A completed index survives a retry before
the revision was stamped. Retire it with a separate forward migration.
"""

import sqlalchemy as sa
from alembic import op

revision = "0026_source_lookup_index"
down_revision = "0025_source_writer_participation"
branch_labels = None
depends_on = None

INDEX = "ix_canon_source_versions_source_lookup"
COLUMNS = "(source_id, tenant_id, workspace_id, id)"


def upgrade() -> None:
    connection = op.get_bind()
    existing = connection.execute(
        sa.text("""
            SELECT indisvalid, pg_get_indexdef(indexrelid)
              FROM pg_catalog.pg_index
             WHERE indexrelid = to_regclass(:name)
        """),
        {"name": f"public.{INDEX}"},
    ).one_or_none()
    if existing is not None:
        expected = f"CREATE INDEX {INDEX} ON public.canon_source_versions USING btree {COLUMNS}"
        if existing[1] != expected:
            raise RuntimeError(f"Unexpected definition for {INDEX}")
        if existing[0]:
            return

    with op.get_context().autocommit_block():
        previous_timeout = connection.exec_driver_sql("SHOW lock_timeout").scalar_one()
        connection.exec_driver_sql("SET lock_timeout = '5s'")
        try:
            if existing is not None:
                op.execute(f"DROP INDEX CONCURRENTLY public.{INDEX}")
            op.execute(f"CREATE INDEX CONCURRENTLY {INDEX} ON public.canon_source_versions {COLUMNS}")
        finally:
            connection.execute(
                sa.text("SELECT set_config('lock_timeout', :timeout, false)"), {"timeout": previous_timeout}
            )


def downgrade() -> None:
    raise RuntimeError("Retain the source lookup index and apply a reviewed forward migration")
