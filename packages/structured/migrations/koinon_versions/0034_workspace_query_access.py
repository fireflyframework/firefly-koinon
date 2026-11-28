# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Version workspace direct SQL settings without changing existing opt-ins."""

from alembic import op

revision = "0034_workspace_query_access"
down_revision = "0033_metadata_command_results"


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE flyquery_workspaces ADD COLUMN direct_sql_revision bigint NOT NULL DEFAULT 0")


def downgrade():
    raise RuntimeError("Workspace query access revisions require a forward migration")
