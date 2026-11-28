# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Verify that each native folder writer can see its primary transaction in PostgreSQL."""

import asyncio
import secrets
from collections.abc import Awaitable, Callable

from asyncpg import PostgresError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError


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


class FolderDatabaseTimeout(ValueError):
    def __init__(self):
        super().__init__("Folder sync database readiness check timed out or was canceled by PostgreSQL.")


class FolderDatabaseUnavailable(ValueError):
    def __init__(self):
        super().__init__("Folder sync database readiness check is unavailable.")


async def database_check[T](attempt: Callable[[], Awaitable[T]]) -> T:
    try:
        return await attempt()
    except (TimeoutError, PoolTimeoutError):
        raise FolderDatabaseTimeout() from None
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) == "57014":  # PostgreSQL canceled the statement
            raise FolderDatabaseTimeout() from None
        raise FolderDatabaseUnavailable() from None
    except (PostgresError, OSError):
        raise FolderDatabaseUnavailable() from None


async def check_with_timeout_recovery[T](attempt: Callable[[], Awaitable[T]]) -> T:
    """Retry once after the transaction owner has unwound the timed-out challenge."""
    try:
        return await database_check(attempt)
    except FolderDatabaseTimeout:
        pass
    return await database_check(attempt)


async def verify_folder_databases(primary, sources):
    """Pin the caller's primary transaction while each configured writer answers its challenge."""
    if not sources:
        return
    async with asyncio.timeout(5):
        pid, key = await database_challenge(primary)
        if key is None:
            raise FolderDatabaseUnavailable()
        logins = set()
        for source in sources:
            async with source.engine.connect() as connection:
                login = await native_login(connection, pid, key)
            if not login or login in logins:
                raise ValueError(
                    "Folder sync requires restricted writer roles on the same PostgreSQL database."
                )
            logins.add(login)
