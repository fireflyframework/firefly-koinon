# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Isolated source credential host for one exact folder verification."""

import asyncio
import base64
import hmac
import json
import math
import os
import pwd
import signal
import stat
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from sqlalchemy import text

from koinon.integrations.content_sources.adoption_postgres import _database
from koinon.integrations.content_sources.adoption_runner import _listener, _notify
from koinon.integrations.content_sources.adoption_socket import _strict_object
from koinon.integrations.content_sources.adoption_verification import ObservedProviderFile
from koinon.integrations.content_sources.adoption_work import (
    AdoptionWork,
    OperationVerificationWork,
    PausedVerificationWork,
    VerificationWork,
)
from koinon.integrations.content_sources.credentials import SourceCredentialVault
from koinon.integrations.content_sources.dtos import Account, SourceScope, bounded
from koinon.integrations.content_sources.mapping_ancestry import FolderAncestry
from koinon.integrations.content_sources.metadata_publication import _DigestSink
from koinon.integrations.content_sources.operation_privileges import operation_privileges_match
from koinon.integrations.content_sources.paused_verification_records import (
    _OBSERVER_FUNCTION,
    _POLICY_FUNCTIONS,
    _VERIFIER_FUNCTIONS,
    paused_privileges_match,
)
from koinon.integrations.content_sources.provider_factory import DelegatedSourceFactory
from koinon.integrations.content_sources.provider_observation import (
    DEFAULT_SOCKET,
    MAX_FILE_BYTES,
    ObservationUnavailable,
    OperationObservationFailure,
    ProviderObservationSocket,
    observer_identities,
)
from koinon.integrations.content_sources.provider_ports import ContentSourceFactory, OperationToken
from koinon.integrations.content_sources.registrations import SourceRegistrations
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.operations.native_process_identity import _OWNS_OBJECT_OR_CAN_CREATE
from koinon.operations.process import verify_isolated_process_identity

_LOOKUP = "koinon_adoption.provider_observation(text,text,text,text,text,integer)"


class ObservationCandidates(Protocol):
    async def candidate(self, work: VerificationWork) -> dict | None: ...


class ProviderObservationRecords:
    def __init__(self, url: str, role: str):
        self.engine, self.role = _database(url, role), role

    async def ready(self):
        async with self.engine.begin() as conn:
            await verify_isolated_process_identity(conn, self.role)
            if not await operation_privileges_match(conn, "observer"):
                raise ObservationUnavailable()
            if not await paused_privileges_match(
                conn, allowed=(_OBSERVER_FUNCTION,), forbidden=(*_VERIFIER_FUNCTIONS, *_POLICY_FUNCTIONS)
            ):
                raise ObservationUnavailable()
            allowed = await conn.scalar(
                text("SELECT has_function_privilege(current_user,to_regprocedure(:signature),'EXECUTE')"),
                {"signature": _LOOKUP},
            )
            unsafe = await conn.scalar(
                text("""
                    SELECT has_column_privilege(current_user,'public.koinon_content_connections',
                                                'secret_ciphertext','SELECT')
                        OR EXISTS (SELECT FROM unnest(CAST(:forbidden AS text[])) f(name)
                                   WHERE has_function_privilege(current_user,
                                                                to_regprocedure(f.name),'EXECUTE'))
                """),
                {
                    "forbidden": [
                        "koinon_adoption.workbook_manifest(text,text,text,text,text,integer)",
                        "koinon_adoption.verifier_candidate(text,text,text,text,text,integer)",
                        "koinon_adoption.finish_verification(text,text,text,text,text,integer,jsonb,jsonb,"
                        "text,text,text,bigint)",
                        "public.koinon_consume_folder_verification(text,text,text,text,text,integer,text,text,bigint)",
                    ]
                },
            )
            if allowed is not True or unsafe is not False or await conn.scalar(_OWNS_OBJECT_OR_CAN_CREATE):
                raise ObservationUnavailable()

    async def candidate(self, work: VerificationWork):
        async with self.engine.begin() as conn:
            if isinstance(work, OperationVerificationWork):
                return await conn.scalar(
                    text("""SELECT koinon_adoption.operation_observation(
                        CAST(:operation_id AS uuid), :object_id, :lease)"""),
                    asdict(work),
                )
            if isinstance(work, PausedVerificationWork):
                return await conn.scalar(
                    text("SELECT koinon_adoption.paused_observation(CAST(:challenge_id AS uuid),:object_id)"),
                    asdict(work),
                )
            return await conn.scalar(
                text("""
                SELECT koinon_adoption.provider_observation(
                    :tenant_id,:run_id,:work_id,:observation_id,:worker_id,:job_attempt)
            """),
                asdict(work),
            )


async def _current_item(adapter, scope, candidate):
    item = await adapter.check_access(candidate["item_id"])
    if (item.scope, item.item_id, item.kind, item.version) != (
        scope,
        candidate["item_id"],
        "file",
        candidate["remote_version"],
    ) or len(item.parents) != 1:
        raise OperationObservationFailure("changed")
    root, parent = candidate["root_id"], item.parents[0]
    proof = await FolderAncestry(adapter, scope, max_roots=2, max_depth=256).capture((root, parent))
    path = (parent, *proof.ancestors(parent))
    if (
        proof.root_kind(parent) != "folder"
        or proof.root_kind(root) != "folder"
        or root not in path
        or list(reversed(path[: path.index(root) + 1])) != candidate["ancestry"]
        or [root, *proof.ancestors(root)] != candidate["root_ancestry"]
    ):
        raise OperationObservationFailure("changed")
    return item


class DelegatedProviderObservation:
    def __init__(
        self, records: ObservationCandidates, factory: ContentSourceFactory, settings: ContentSourceSettings
    ):
        self.records, self.factory = records, factory
        self.vault, self.registrations = SourceCredentialVault(settings), SourceRegistrations(settings)

    async def observe(self, work: VerificationWork) -> ObservedProviderFile:
        async with asyncio.timeout(26):
            candidate = await self.records.candidate(work)
            if (
                candidate is None
                or isinstance(work, AdoptionWork)
                and candidate["tenant_id"] != work.tenant_id
            ):
                raise OperationObservationFailure("changed")
            account = Account(candidate["provider"], candidate["remote_subject"], candidate["remote_tenant"])
            scope = SourceScope(account, candidate["drive_id"])
            registration = self.registrations.get(account.provider)
            if registration.fingerprint != candidate["config_fingerprint"]:
                raise OperationObservationFailure("changed")
            grant = self.vault.decrypt(
                candidate["tenant_id"],
                candidate["owner"],
                candidate["connection_id"],
                "grant",
                base64.b64decode(candidate["credential"], validate=True),
            )
            expires = grant.get("expires_at")
            if (
                type(expires) not in {int, float}
                or not math.isfinite(expires)
                or expires <= datetime.now(UTC).timestamp() + 30
            ):
                raise OperationObservationFailure("denied")
            token = OperationToken(account, bounded(grant["access_token"], limit=16384))
            sink = _DigestSink(MAX_FILE_BYTES)
            async with self.factory.source(scope, token) as adapter:
                item = await _current_item(adapter, scope, candidate)
                receipt = await adapter.download(item, sink, max_bytes=MAX_FILE_BYTES)
                if await _current_item(adapter, scope, candidate) != item:
                    raise OperationObservationFailure("changed")
            if (
                (receipt.scope, receipt.item_id, receipt.version, receipt.mime_type)
                != (scope, item.item_id, item.version, item.mime_type)
                or not 0 < sink.size == receipt.size_bytes <= MAX_FILE_BYTES
                or item.size_bytes is not None
                and sink.size != item.size_bytes
                or not hmac.compare_digest(receipt.sha256, sink.digest.hexdigest())
                or await self.records.candidate(work) != candidate
            ):
                raise OperationObservationFailure("changed")
            self.registrations.require_current(registration)
            return ObservedProviderFile(
                account.provider,
                account.subject,
                account.tenant_id,
                scope.drive_id,
                receipt.item_id,
                receipt.version,
                candidate["connection_revision"],
                receipt.sha256,
                receipt.size_bytes,
            )


async def serve():
    host, _, verifier = observer_identities()
    path = Path(os.environ.get("KOINON_PROVIDER_OBSERVATION_SOCKET", DEFAULT_SOCKET))
    if host != os.geteuid() or not path.is_absolute():
        raise ValueError("The observer requires its isolated system identity and a private socket path")
    settings_file = Path(os.environ["KOINON_PROVIDER_OBSERVATION_SETTINGS_FILE"])
    with settings_file.open("rb") as stream:
        metadata = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid not in {0, host}
            or metadata.st_mode & 0o137
            or (metadata.st_mode & 0o040 and metadata.st_gid != pwd.getpwuid(host).pw_gid)
        ):
            raise ValueError("The observer requires a private source settings file")
        raw = stream.read(256 * 1024 + 1)
    if len(raw) > 256 * 1024:
        raise ValueError("The source settings file exceeds its size limit")
    settings = ContentSourceSettings(**json.loads(raw, object_pairs_hook=_strict_object))
    if (
        len(base64.b64decode(settings.master_key, altchars=b"-_", validate=True)) != 32
        or not settings.providers
    ):
        raise ValueError("Source settings require the deployment credential key and registered providers")
    for provider in settings.providers:
        SourceRegistrations(settings).get(provider)
    settings.transport_options()
    records = ProviderObservationRecords(
        os.environ["KOINON_PROVIDER_OBSERVATION_DATABASE_URL"],
        os.environ["KOINON_PROVIDER_OBSERVATION_DATABASE_ROLE"],
    )
    try:
        async with asyncio.timeout(20):
            await records.ready()
        handler = ProviderObservationSocket(
            DelegatedProviderObservation(records, DelegatedSourceFactory(settings), settings),
            peer_uid=verifier,
        )
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        with _listener(path) as listener:
            async with await asyncio.start_unix_server(handler.handle, sock=listener, limit=1024):
                _notify("READY=1")
                await stop.wait()
    finally:
        await records.engine.dispose()


if __name__ == "__main__":
    asyncio.run(serve())
