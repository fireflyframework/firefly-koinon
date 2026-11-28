# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Add private original-memory attestations and revision-fenced preparation.

This additive migration leaves proof cutover disabled and preserves proof-v1
bytes. Coverage requires an independently issued audit certificate; the migration
issues none. Existing publication remains available before cutover. Recorded
readers and optional origin/attachment translation remain unqualified.

DDL and guards install atomically. On timeout retry the whole migration; after
commit keep readers disabled and repair forward without deleting retained proof
or audit evidence. A later migration supplies qualified audit and reader paths.
"""

from alembic import op

revision = "koinon_0061_memory_integrity"
down_revision = "koinon_0060_release_coverage"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Memory integrity attestations require PostgreSQL")
    from koinon.answers.release_proof_entities import INTEGRITY_TABLES, MEMORY_TABLES
    from koinon.answers.release_proof_guards import integrity_statements

    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    for table in (*MEMORY_TABLES, *INTEGRITY_TABLES):
        table.create(op.get_bind())
    for statement in integrity_statements():
        op.execute(statement)


def downgrade():
    raise RuntimeError(
        "Keep recorded readers disabled and repair forward; preserve memory integrity evidence"
    )
