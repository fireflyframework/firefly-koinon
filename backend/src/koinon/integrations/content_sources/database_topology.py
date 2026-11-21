# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Verify that each native folder writer can see its primary transaction in PostgreSQL."""

import asyncio
import secrets

from sqlalchemy import text


async def database_challenge(primary):
    key = int.from_bytes(secrets.token_bytes(8), signed=True)
    pid, acquired = (
        await primary.execute(
            text("SELECT pg_backend_pid(),pg_try_advisory_xact_lock(CAST(:key AS bigint))"), {"key": key}
        )
    ).one()
    return pid, (key if acquired else None)


async def native_login(native, pid, key, mode=None):
    claim = (
        {
            "document": "public.canon_claim_source_writes(text,text,text[])",
            "dataset": "public.flyquery_claim_dataset_writes(text,uuid,uuid[])",
        }[mode]
        if mode is not None
        else None
    )
    result = await native.scalar(
        text("""
        SELECT current_user FROM pg_roles r WHERE r.rolname=current_user AND current_user=session_user
          AND EXISTS (SELECT FROM pg_stat_activity primary_connection
              WHERE primary_connection.pid=:pid AND primary_connection.usename<>current_user)
          AND (CAST(:claim AS text) IS NULL
               OR has_function_privilege(current_user,to_regprocedure(:claim),'EXECUTE'))
          AND NOT EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid OR m.roleid=r.oid)
          AND NOT pg_is_in_recovery()
          AND NOT EXISTS (SELECT FROM pg_database d WHERE d.datname=current_database() AND d.datdba=r.oid)
          AND r.rolcanlogin AND NOT (r.rolinherit OR r.rolsuper OR r.rolcreatedb OR r.rolcreaterole
                OR r.rolbypassrls OR r.rolreplication)
          AND EXISTS (SELECT 1 FROM pg_locks WHERE locktype='advisory' AND granted
            AND mode='ExclusiveLock' AND pid=:pid AND objsubid=1 AND database=
            (SELECT oid FROM pg_database WHERE datname=current_database())
            AND classid=CAST(:hi AS bigint)::oid AND objid=CAST(:lo AS bigint)::oid)
    """),
        {"claim": claim, "pid": pid, "hi": (key >> 32) & 0xFFFFFFFF, "lo": key & 0xFFFFFFFF},
    )
    return result


async def verify_folder_databases(primary, sources):
    """Pin the caller's primary transaction while each configured writer answers its challenge."""
    if not sources:
        return
    try:
        async with asyncio.timeout(5):
            pid, key = await database_challenge(primary)
            if key is None:
                raise ValueError
            logins = set()
            for source in sources:
                async with source.engine.connect() as connection:
                    login = await native_login(connection, pid, key)
                if not login or login in logins:
                    raise ValueError
                logins.add(login)
    except Exception:
        raise ValueError(
            "Folder sync requires restricted writer roles on the same PostgreSQL database."
        ) from None
