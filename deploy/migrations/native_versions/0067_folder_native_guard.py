# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Disambiguate prior imports from PostgreSQL's trigger OLD record.

Replace only the native identity function in a bounded transaction. Preserve
rows, trigger identity, ownership and grants. If deployment fails, disable
folder mutations and repair forward; never rewrite immutable publication data.
"""

from alembic import op

revision = "koinon_0067_native_guard"
down_revision = "koinon_0066_format_ordering"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Folder native identity guards require PostgreSQL")
    from koinon.integrations.content_sources.folder_processing_guards import (
        NATIVE_GUARD,
    )

    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    op.execute(NATIVE_GUARD)


def downgrade():
    raise RuntimeError(
        "Retain native publication identities; disable folder mutations and repair forward"
    )
