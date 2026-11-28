# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Index active inventory generations and remote ancestor membership.

Both indexes build concurrently while folder workers keep writing. Retry this
revision after an interrupted build. A forward migration can drop either index
concurrently without changing folder membership or provider checkpoints.
"""

import sqlalchemy as sa
from alembic import op

revision = "koinon_0100_feed_indexes"
down_revision = "koinon_0099_folder_heartbeat"


def upgrade():
    indexes = {
        "ix_content_object_scan_generation": (
            "(tenant_id, mapping_id, last_complete_scan_generation) "
            "WHERE state IN ('pending', 'imported', 'failed')"
        ),
        "ix_content_object_ancestry": "USING gin ((remote_ancestry_json::jsonb) jsonb_path_ops)",
    }
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout='5s'")
        try:
            for name, definition in indexes.items():
                invalid = op.get_bind().scalar(
                    sa.text(
                        "SELECT NOT indisvalid FROM pg_index WHERE indexrelid=to_regclass(:name) "
                        "AND indrelid='public.koinon_content_objects'::regclass"
                    ),
                    {"name": f"public.{name}"},
                )
                if invalid:
                    op.execute(f"DROP INDEX CONCURRENTLY public.{name}")
                op.execute(
                    f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON public.koinon_content_objects {definition}"
                )
        finally:
            op.execute("RESET lock_timeout")


def downgrade():
    raise RuntimeError("Remove recovery indexes concurrently in a forward revision")
