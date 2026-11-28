# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Settle a freshly scanned retained file in the verified completion transaction.

No data backfill is needed. Retry unfinished work after upgrading. Repair forward
to preserve both historical producer receipts and verified adoption evidence.
"""

import sqlalchemy as sa
from alembic import op

revision = "koinon_0092_workbook_placement"
down_revision = "koinon_0091_paused_verification"


def upgrade():
    # Preserve the verifier's signature, owner and existing EXECUTE grants.
    signature = (
        "koinon_adoption.finish_verification(text,text,text,text,text,integer,"
        "jsonb,jsonb,text,text,text,bigint)"
    )
    db = op.get_bind()
    db.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
    original = db.scalar(
        sa.text("SELECT pg_get_functiondef(to_regprocedure(:signature))"),
        {"signature": signature},
    )
    admitted = "adoption:=koinon_adoption.admit(witness,w,obs,r,worker,attempt);"
    if original is None or original.count(admitted) != 1:
        raise RuntimeError("Unrecognized predecessor for verified folder settlement")

    # admit holds the canonical object and work row locks. The completion trigger
    # checks current authority, scope, placement and provenance before commit.
    transition = """
        UPDATE public.koinon_content_objects o SET state='imported', updated_at=clock_timestamp()
         WHERE o.id=c->>'object_id' AND o.tenant_id=t AND o.mapping_id=c->>'mapping_id'
           AND o.generation=(c->>'generation')::integer AND o.remote_version=c->>'remote_version'
           AND o.state='pending' AND o.published_local_revision=p->>'effective_revision'
           AND o.published_native_version_id=p->>'native_version_id' AND o.published_sha256=p->>'sha256';"""
    db.exec_driver_sql(
        original.replace(admitted, admitted + transition),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Repair forward to preserve verified folder settlement.")
