# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Dedicated database connections for the isolated folder verifier."""

import json
from contextlib import asynccontextmanager
from dataclasses import asdict

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from koinon.integrations.content_sources.adoption_native_documents import document_manifest
from koinon.integrations.content_sources.file_intake_port import changed
from koinon.operations.native_process_identity import _OWNS_OBJECT_OR_CAN_CREATE
from koinon.operations.process import verify_isolated_process_identity


def _database(url, role):
    credential = make_url(url)
    if not role or credential.username != role or credential.get_backend_name() != "postgresql":
        raise ValueError("The isolated folder verifier requires a dedicated PostgreSQL login")
    return create_async_engine(
        credential.set(drivername="postgresql+psycopg"),
        pool_size=2,
        max_overflow=0,
        pool_timeout=3,
        pool_pre_ping=True,
    )


class FolderVerifierRecords:
    def __init__(self, primary_url, primary_role, canon_url, canon_role):
        if primary_role == canon_role:
            raise ValueError("The two folder verifier logins must be distinct")
        self.primary = _database(primary_url, primary_role)
        self.canon = _database(canon_url, canon_role)
        self.primary_role, self.canon_role = primary_role, canon_role

    @asynccontextmanager
    async def _connection(self, engine, role):
        async with engine.begin() as connection:
            await verify_isolated_process_identity(connection, role)
            yield connection

    async def ready(self):
        for engine, role, functions in (
            (
                self.primary,
                self.primary_role,
                (
                    "koinon_adoption.workbook_manifest(text,text,text,text,text,integer)",
                    "koinon_adoption.verifier_candidate(text,text,text,text,text,integer)",
                    "koinon_adoption.finish_verification(text,text,text,text,text,integer,jsonb,jsonb,text,text,text,bigint)",
                ),
            ),
            (self.canon, self.canon_role, ("public.canon_adoption_document_epoch(text,text,text)",)),
        ):
            async with self._connection(engine, role) as conn:
                if await conn.scalar(_OWNS_OBJECT_OR_CAN_CREATE):
                    raise changed()
                if engine is self.primary:
                    unsafe = await conn.scalar(
                        text("""
                        SELECT has_column_privilege(current_user,'koinon_content_connections',
                                                    'secret_ciphertext','SELECT')
                          OR has_table_privilege(current_user,'koinon_adoption.verifications','INSERT')
                          OR has_schema_privilege(current_user,'structured_revision','USAGE,CREATE')
                          OR has_function_privilege(current_user,
                               'koinon_adoption.provider_observation(text,text,text,text,text,integer)','EXECUTE')
                    """)
                    )
                else:
                    unsafe = await conn.scalar(
                        text("""
                        SELECT has_any_column_privilege(current_user,'canon_chunks','INSERT,UPDATE')
                           OR has_table_privilege(current_user,'canon_chunks','DELETE,TRUNCATE')
                    """)
                    )
                if unsafe is not False:
                    raise changed()
                for function in functions:
                    if (
                        await conn.scalar(
                            text(
                                "SELECT has_function_privilege(current_user,"
                                " to_regprocedure(:name), 'EXECUTE')"
                            ),
                            dict(name=function),
                        )
                        is not True
                    ):
                        raise changed()

    async def candidate(self, work):
        async with self._connection(self.primary, self.primary_role) as session:
            return await session.scalar(
                text("""SELECT koinon_adoption.verifier_candidate(
                   :tenant_id,:run_id,:work_id,:observation_id,:worker_id,:job_attempt)"""),
                asdict(work),
            )

    async def workbook(self, work):
        async with self._connection(self.primary, self.primary_role) as session:
            manifest = await session.scalar(
                text("""SELECT koinon_adoption.workbook_manifest(
                    :tenant_id,:run_id,:work_id,:observation_id,:worker_id,:job_attempt)"""),
                asdict(work),
            )
            if not isinstance(manifest, dict):
                raise changed()
            return manifest

    async def document(self, candidate):
        producer = candidate["producer"]
        scope = dict(
            t=candidate["tenant_id"], w=producer["native_workspace_id"], s=producer["native_source_id"]
        )
        async with self._connection(self.canon, self.canon_role) as session:
            await session.execute(
                text("SELECT set_config('app.tenant_id',:t,true),set_config('app.workspace_id',:w,true)"),
                scope,
            )
            epoch = text("SELECT public.canon_adoption_document_epoch(:t,:w,:s)")
            before = await session.scalar(epoch, scope)
            if not isinstance(before, dict):
                raise changed()
            manifest = await document_manifest(session, candidate["tenant_id"], producer)
            if await session.scalar(epoch, scope) != before:
                raise changed()
            return manifest, before

    async def finish(self, work, candidate, stamp, complete, remote):
        values = {
            **asdict(work),
            "candidate": json.dumps(candidate),
            "stamp": json.dumps(stamp),
            "id": complete.identity,
            "digest": complete.sha256,
            "remote": remote.sha256,
            "size": remote.size,
        }
        async with self._connection(self.primary, self.primary_role) as session:
            result = await session.scalar(
                text("""SELECT koinon_adoption.finish_verification(
                 :tenant_id,:run_id,:work_id,:observation_id,:worker_id,:job_attempt,
                 CAST(:candidate AS jsonb),CAST(:stamp AS jsonb),:id,:digest,:remote,:size)"""),
                values,
            )
            if result not in ("settled", "replace", "metadata"):
                raise changed()
            return result

    async def close(self):
        await self.canon.dispose()
        await self.primary.dispose()
