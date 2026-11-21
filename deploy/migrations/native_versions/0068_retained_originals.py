# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Keep the managed storage route and exact held version for each source attempt."""

import sqlalchemy as sa
from alembic import op

revision = "koinon_0068_retained_originals"
down_revision = "koinon_0067_native_guard"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Managed source original retention requires PostgreSQL")
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    op.create_table(
        "koinon_content_original_reservations",
        sa.Column(
            "attempt_id",
            sa.String(64),
            sa.ForeignKey("koinon_content_imports.id"),
            primary_key=True,
        ),
        sa.Column("route", sa.String(64), nullable=False),
        sa.CheckConstraint(
            "route ~ '^[0-9a-f]{64}$'", name="ck_original_reservation_route"
        ),
    )
    op.create_table(
        "koinon_content_original_versions",
        sa.Column(
            "attempt_id",
            sa.String(64),
            sa.ForeignKey("koinon_content_original_reservations.attempt_id"),
            primary_key=True,
        ),
        sa.Column("endpoint", sa.String(2048), nullable=False),
        sa.Column("namespace", sa.String(255), nullable=False),
        sa.Column("key", sa.String(2048), nullable=False),
        sa.Column("version_id", sa.String(1024), nullable=False),
        sa.CheckConstraint(
            "endpoint <> '' AND namespace <> '' AND key <> '' AND version_id <> '' AND version_id <> 'null'",
            name="ck_original_version_reference",
        ),
    )
    op.execute("""
        CREATE FUNCTION public.koinon_reject_original_rewrite() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
          RAISE EXCEPTION 'Retained source original evidence is immutable' USING ERRCODE = '23514';
        END $$;
    """)
    for table in (
        "koinon_content_original_reservations",
        "koinon_content_original_versions",
    ):
        op.execute(
            f"CREATE TRIGGER immutable_original_evidence BEFORE UPDATE OR DELETE OR TRUNCATE "
            f"ON public.{table} FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_reject_original_rewrite()"
        )


def downgrade():
    raise RuntimeError("Preserve managed version bindings and repair forward")
