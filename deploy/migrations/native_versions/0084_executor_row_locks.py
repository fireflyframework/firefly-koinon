# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Permit execution-time row locks without write authority over identity or configuration."""

from alembic import op

revision = "koinon_0084_executor_row_locks"
down_revision = "koinon_0083_adopted_outcomes"


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    # A nullable column without a default leaves existing tuples untouched. NOT VALID
    # avoids scanning populated tables. Every future insert and update enforces NULL.
    for table in (
        "lattice_tenants",
        "lattice_memberships",
        "koinon_personal_tokens",
        "koinon_providers",
        "koinon_knowledge_connections",
        "lattice_domain_bindings",
        "koinon_content_connections",
        "koinon_content_mappings",
        "koinon_content_sync_runs",
    ):
        op.execute(
            f"ALTER TABLE public.{table} ADD COLUMN executor_row_lock boolean, "
            "ADD CONSTRAINT ck_executor_row_lock_null CHECK (executor_row_lock IS NULL) NOT VALID"
        )


def downgrade():
    raise RuntimeError(
        "Forward only. Drain workers and revoke the executor login to roll back."
    )
