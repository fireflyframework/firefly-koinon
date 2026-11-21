# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Match Python extension ordering without rewriting accepted folder policies.

Replace only the policy trigger function in one bounded transaction. Existing
rows, trigger identities and grants remain intact. Recover by disabling folder
mutations and repairing forward, never by rewriting immutable policy evidence.
"""

from alembic import op

revision = "koinon_0066_format_ordering"
down_revision = "koinon_0065_source_api_family"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Canonical folder format ordering requires PostgreSQL")
    from koinon.integrations.content_sources.folder_processing_guards import (
        POLICY_GUARD,
    )

    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    op.execute(POLICY_GUARD)


def downgrade():
    raise RuntimeError(
        "Retain canonical folder policies; disable folder mutations and repair forward"
    )
