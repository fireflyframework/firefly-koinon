# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Add resumable retained-release coverage with an explicitly disabled cutover.

Expand first; this migration neither enables recorded readers nor requires proofs
from existing publishers. Qualify the new publisher before an operator invokes
the restricted cutover. A failed migration rolls back; after commit retain the
new journals and repair forward, leaving recorded reads disabled for rollback.
"""

from alembic import op

revision = "koinon_0060_release_coverage"
down_revision = "koinon_0059_structure_proofs"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Retained release coverage requires PostgreSQL")
    from koinon.answers.release_proof_entities import COVERAGE_TABLES
    from koinon.answers.release_proof_guards import coverage_statements

    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    for table in COVERAGE_TABLES:
        table.create(op.get_bind())
    for statement in coverage_statements():
        op.execute(statement)


def downgrade():
    raise RuntimeError(
        "Disable recorded reads and repair forward; preserve coverage and retry evidence"
    )
