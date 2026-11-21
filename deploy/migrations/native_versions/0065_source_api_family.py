# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Retain API family independently of mapping schema and transient payloads.

Expand before enabling v2 mutations. Constant defaults preserve historical rows
without rewriting their evidence. Roll back application traffic to v1 and retain
the expansion; any database correction is a new forward migration.
"""

import sqlalchemy as sa
from alembic import op

revision = "koinon_0065_source_api_family"
down_revision = "koinon_0064_folder_processing"

FAMILIES = (
    ("koinon_content_mapping_validations", "ck_content_validation_api_family"),
    ("koinon_content_policies", "ck_content_policy_api_family"),
    ("koinon_content_policy_operations", "ck_content_policy_operation_api_family"),
    ("koinon_content_control_operations", "ck_content_control_operation_api_family"),
)


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Source API family integrity requires PostgreSQL")
    from koinon.integrations.content_sources.api_family_guards import statements

    guards = tuple(statements())
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    for table, constraint in FAMILIES:
        op.execute(
            f"ALTER TABLE public.{table} "
            "ADD COLUMN IF NOT EXISTS api_version smallint NOT NULL DEFAULT 1"
        )
        present = op.get_bind().scalar(
            sa.text(
                "SELECT 1 FROM pg_constraint WHERE conrelid=to_regclass(:table) AND conname=:name"
            ),
            {"table": "public." + table, "name": constraint},
        )
        if not present:
            op.execute(
                f"ALTER TABLE public.{table} ADD CONSTRAINT {constraint} "
                "CHECK(api_version IN (1,2)) NOT VALID"
            )
    for statement in guards:
        op.execute(statement)
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout='5s'")
        try:
            invalid = op.get_bind().scalar(
                sa.text(
                    "SELECT NOT indisvalid FROM pg_index WHERE indexrelid="
                    "to_regclass('public.ix_content_validation_family')"
                )
            )
            if invalid:
                op.execute(
                    "DROP INDEX CONCURRENTLY public.ix_content_validation_family"
                )
            op.execute(
                "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_content_validation_family "
                "ON public.koinon_content_mapping_validations(tenant_id,owner,api_version,created_at,id)"
            )
            for table, constraint in FAMILIES:
                op.execute(
                    f"ALTER TABLE public.{table} VALIDATE CONSTRAINT {constraint}"
                )
        finally:
            op.execute("RESET lock_timeout")


def downgrade():
    raise RuntimeError(
        "Retain API family evidence; disable v2 mutations and repair forward"
    )
