# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Let independent chat writes queue briefly at the existing integrity fence.

Only function bodies change, in one transaction. Existing connections, grants and
audit state remain valid. To revert, restore the two original NOWAIT calls in a
forward migration and then drop the private wait function.
"""

import sqlalchemy as sa
from alembic import op

revision = "koinon_0102_chat_integrity"
down_revision = "koinon_0101_native_proof_scope"


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("""
        CREATE FUNCTION public.koinon_wait_chat_integrity() RETURNS void
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $$
        DECLARE previous_timeout text := current_setting('lock_timeout');
                cap_timeout boolean := previous_timeout::interval = interval '0'
                                    OR previous_timeout::interval > interval '750 milliseconds';
        BEGIN
            IF current_user <> 'koinon_release_proof_owner' THEN
                RAISE EXCEPTION 'private integrity fence required' USING ERRCODE='42501';
            END IF;
            IF current_setting('transaction_isolation') <> 'read committed' THEN
                RAISE EXCEPTION 'fresh READ COMMITTED integrity registration required' USING ERRCODE='P5504';
            END IF;
            IF cap_timeout THEN
                PERFORM set_config('lock_timeout','750ms',true);
            END IF;
            PERFORM revision FROM public.koinon_release_integrity_revision WHERE id=1 FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'integrity revision sentinel missing' USING ERRCODE='P5504';
            END IF;
            IF cap_timeout THEN
                PERFORM set_config('lock_timeout',previous_timeout,true);
            END IF;
        END $$
    """)
    op.execute("ALTER FUNCTION public.koinon_wait_chat_integrity() OWNER TO koinon_release_proof_owner")
    op.execute("REVOKE ALL ON FUNCTION public.koinon_wait_chat_integrity() FROM PUBLIC")
    # Preserve all installed worker, role, lease and audit guards and each function's ACL.
    for signature in (
        "public.koinon_audit_lock_statement()",
        "public.koinon_prepare_memory_publication(text,text,integer)",
    ):
        definition = op.get_bind().scalar(
            sa.text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
            {"signature": signature},
        )
        original = "PERFORM public.koinon_lock_release_integrity(true);"
        if definition.count(original) != 1:
            raise RuntimeError(f"Expected one online integrity fence in {signature}")
        op.execute(definition.replace(original, "PERFORM public.koinon_wait_chat_integrity();"))


def downgrade():
    raise RuntimeError("Restore the original online integrity fences in a forward migration")
