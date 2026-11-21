# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Certify the complete retained-release keyspace using bounded maintenance pages."""

from alembic import op
from koinon.answers import release_audit_sql as audit

revision = "koinon_0073_retained_audit"
down_revision = "koinon_0072_folder_readiness"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Retained-release audit requires PostgreSQL")
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    for signature, statement in (
        (
            "koinon_release_audit_claim_value(public.koinon_release_coverage_audits)",
            audit.CLAIM_VALUE,
        ),
        ("koinon_lock_release_audit(text,text,integer)", audit.LOAD_CLAIM),
        ("koinon_audit_exact_memory(text[])", audit.VERIFY_MEMORY),
        ("koinon_release_audit_budget(text[])", audit.BUDGET),
        *zip(audit.ENTRYPOINTS, (audit.BEGIN, audit.PAGE, audit.FINISH), strict=True),
    ):
        op.execute(statement)
        op.execute(
            f"ALTER FUNCTION public.{signature} OWNER TO koinon_release_proof_owner"
        )
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
    op.execute(audit.STATUS)


def downgrade():
    raise RuntimeError(
        "Retained audit is forward-only. Pause maintenance and deploy a forward fix."
    )
