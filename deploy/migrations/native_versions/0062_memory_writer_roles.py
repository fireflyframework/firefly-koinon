# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bind shared memory writers to the exact isolated process role before locks.

Existing attestations and proof-v1 bytes are unchanged. Replacement functions
install atomically; on timeout retry this migration. Keep readers disabled and
repair forward after commit; restoring the previous role dispatch is unsafe.
"""

from alembic import op

revision = "koinon_0062_memory_writer_roles"
down_revision = "koinon_0061_memory_integrity"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Memory writer role isolation requires PostgreSQL")
    from koinon.answers.release_proof_guards import memory_writer_role_statements

    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    for statement in memory_writer_role_statements():
        op.execute(statement)


def downgrade():
    raise RuntimeError("Repair forward; restoring cross-role memory writer access is unsafe")
