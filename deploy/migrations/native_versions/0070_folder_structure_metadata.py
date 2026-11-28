# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Attest flattened moves and provider export names while retaining earlier publication proofs."""

from alembic import op

revision = "koinon_0070_folder_structure"
down_revision = "koinon_0069_native_ack"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Folder structural publication requires PostgreSQL")
    from koinon.integrations.content_sources.structure_publication_guards import (
        folder_structure_statement,
    )

    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    op.execute(folder_structure_statement())


def downgrade():
    raise RuntimeError(
        "Disable metadata dispatch and repair the guard forward, preserving retained proofs"
    )
