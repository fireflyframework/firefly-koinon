# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Read and attest a single database-issued challenge under the verifier's restricted login."""

import json
from dataclasses import asdict

from sqlalchemy import text

from koinon.integrations.content_sources.adoption_postgres import FolderVerifierRecords
from koinon.integrations.content_sources.adoption_work import PausedVerificationWork
from koinon.integrations.content_sources.file_intake_port import changed
from koinon.integrations.content_sources.operation_privileges import operation_privileges_match

_VERIFIER_FUNCTIONS = (
    "koinon_adoption.paused_candidate(uuid,text)",
    "koinon_adoption.paused_workbook(uuid,text)",
    "koinon_adoption.finish_paused(uuid,text,jsonb,jsonb,text,text,text,bigint)",
)
_OBSERVER_FUNCTION = "koinon_adoption.paused_observation(uuid,text)"
_POLICY_FUNCTIONS = (
    "koinon_adoption.begin_paused(text,text,text,uuid,uuid,text,text,jsonb,integer)",
    "koinon_adoption.consume_paused(uuid,text,text,text,uuid,uuid,text,text,jsonb)",
)


async def paused_privileges_match(connection, *, allowed, forbidden) -> bool:
    authorized = await connection.scalar(
        text("""
            SELECT NOT EXISTS (
                SELECT FROM unnest(CAST(:allowed AS text[])) f(name)
                WHERE has_function_privilege(current_user,to_regprocedure(f.name),'EXECUTE') IS NOT TRUE
            ) AND NOT EXISTS (
                SELECT FROM unnest(CAST(:forbidden AS text[])) f(name)
                WHERE has_function_privilege(current_user,to_regprocedure(f.name),'EXECUTE')
            ) AND NOT EXISTS (
                SELECT FROM (VALUES ('koinon_adoption.paused_challenges'),
                                    ('koinon_adoption.paused_items')) t(name)
                WHERE has_any_column_privilege(current_user, t.name, 'SELECT,INSERT,UPDATE,REFERENCES')
                   OR has_table_privilege(current_user, t.name, 'DELETE,TRUNCATE,TRIGGER')
            )
        """),
        dict(allowed=list(allowed), forbidden=list(forbidden)),
    )
    return authorized is True


class PausedVerificationRecords:
    def __init__(self, records: FolderVerifierRecords):
        self.records = records

    def _primary(self):
        return self.records._connection(self.records.primary, self.records.primary_role)

    async def ready(self):
        async with self._primary() as session:
            if not await operation_privileges_match(session, "verifier"):
                raise changed()
            if not await paused_privileges_match(
                session, allowed=_VERIFIER_FUNCTIONS, forbidden=(_OBSERVER_FUNCTION, *_POLICY_FUNCTIONS)
            ):
                raise changed()

    async def candidate(self, work: PausedVerificationWork):
        async with self._primary() as session:
            return await session.scalar(
                text("SELECT koinon_adoption.paused_candidate(CAST(:challenge_id AS uuid),:object_id)"),
                asdict(work),
            )

    async def workbook(self, work: PausedVerificationWork):
        async with self._primary() as session:
            manifest = await session.scalar(
                text("SELECT koinon_adoption.paused_workbook(CAST(:challenge_id AS uuid),:object_id)"),
                asdict(work),
            )
            if not isinstance(manifest, dict):
                raise changed()
            return manifest

    async def document(self, candidate):
        return await self.records.document(candidate)

    async def finish(self, work, candidate, stamp, complete, remote):
        async with self._primary() as session:
            await session.execute(
                text("""SELECT koinon_adoption.finish_paused(
                    CAST(:challenge_id AS uuid), :object_id, CAST(:candidate AS jsonb), CAST(:stamp AS jsonb),
                    :complete_id, :complete_sha, :remote_sha, :remote_size)
                """),
                {
                    **asdict(work),
                    "candidate": json.dumps(candidate),
                    "stamp": json.dumps(stamp),
                    "complete_id": complete.identity,
                    "complete_sha": complete.sha256,
                    "remote_sha": remote.sha256,
                    "remote_size": remote.size,
                },
            )
        return "settled"
