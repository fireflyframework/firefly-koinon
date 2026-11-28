# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Include observed assets in release proof scope while retaining exact citation support.

Replace only the capture function. Existing proof identities, privileges and rows stay
valid. If replacement fails, the DDL transaction rolls back. Repair forward after commit.
"""

from alembic import op
from koinon.answers.release_proof_guards import NATIVE_READ_CAPTURE_SQL

revision = "koinon_0101_native_proof_scope"
down_revision = "koinon_0100_feed_indexes"


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute(NATIVE_READ_CAPTURE_SQL)


def downgrade():
    raise RuntimeError(
        "Preserve immutable proof identities and repair native read scope forward"
    )
