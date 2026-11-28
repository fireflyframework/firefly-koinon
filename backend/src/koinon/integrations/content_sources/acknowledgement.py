# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL acknowledgement adapter binding one physical transaction to one folder claim."""

import asyncio
import secrets
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager

from pyfly.data.transaction import current_unit_of_work, infrastructure_unit
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from koinon.integrations.content_sources.acknowledgement_port import PublicationFences, unavailable
from koinon.knowledge.adapters import native_scope
from koinon.knowledge.bulk.ports import NativePublicationLocation
from koinon.security.authority import primary_authority


class PostgresAcknowledgements:
    def for_writer(self, writer: PublicationFences, location: NativePublicationLocation):
        return PostgresSourceAcknowledgement(writer, location)


def require_unowned_primary():
    existing = current_unit_of_work("primary")
    if existing is not None and not existing.completed:
        raise unavailable()


@asynccontextmanager
async def owned_primary():
    # Preparation also has to release any primary transaction before this unit can own COMMIT.
    require_unowned_primary()
    async with primary_authority(read_only=False, fresh=True) as unit:
        yield unit


class PostgresNativePublicationLocation:
    """Check only the primary challenge through the same resource the native producer uses."""

    def __init__(self, admission, receipt, domains, structured_operations):
        self.admission = admission
        self.receipt = receipt
        self.domains = domains
        self.structured_operations = structured_operations

    async def require_shared_database(self) -> None:
        primary = current_unit_of_work("primary")
        if primary is None or primary.read_only or primary.completed:
            raise unavailable()
        key = secrets.randbits(63)
        try:
            pid, acquired, installed = (
                await primary.resource.execute(
                    text("""
                        SELECT pg_backend_pid(), pg_try_advisory_xact_lock(CAST(:key AS bigint)),
                          EXISTS (SELECT 1 FROM pg_catalog.pg_trigger
                            WHERE tgrelid='public.koinon_content_publication_transactions'::regclass
                              AND tgname='koinon_hold_claimed_native_publication'
                              AND tgfoid=to_regprocedure('public.koinon_hold_claimed_native_publication()')
                              AND tgenabled IN ('O','A'))
                    """),
                    {"key": key},
                )
            ).one()
            if not acquired or not installed:
                raise unavailable()
            await self._verify_challenge(pid, key)
        except DBAPIError as error:
            raise unavailable() from error

    async def _verify_challenge(self, primary_pid: int, lock_key: int) -> None:
        receipt, admission = self.receipt, self.admission
        with native_scope(receipt.domain, admission.tenant_id, receipt.native_workspace_id, admission.owner):
            if receipt.domain == "canon":
                from flycanon.core.services.sources.lineage.service import DocumentLineage

                resource = self.domains._resolve(DocumentLineage).repository.raw_write()
            elif receipt.domain == "structured":
                operations = self.structured_operations()
                if operations is None:
                    raise unavailable()
                resource = infrastructure_unit(operations.native())
            else:
                raise unavailable()
            async with resource as native:
                same = await native.scalar(
                    text("""
                        SELECT EXISTS (
                          SELECT 1 FROM pg_catalog.pg_locks WHERE locktype='advisory' AND granted
                            AND mode='ExclusiveLock' AND pid=:pid AND objsubid=1
                            AND database=(SELECT oid FROM pg_catalog.pg_database
                                          WHERE datname=current_database())
                            AND classid=CAST(:hi AS bigint)::oid AND objid=CAST(:lo AS bigint)::oid)
                    """),
                    {"pid": primary_pid, "hi": lock_key >> 32, "lo": lock_key & 0xFFFFFFFF},
                )
                if same is not True:
                    raise unavailable()


class PostgresSourceAcknowledgement:
    def __init__(self, writer: PublicationFences, location: NativePublicationLocation):
        self.writer = writer
        self.location = location

    async def acknowledge[T](
        self,
        admission,
        execution,
        receipt,
        write_primary: Callable[[], Awaitable[T]],
    ) -> T:
        require_unowned_primary()
        async with (
            self.writer.prepare(admission, execution=execution),
            owned_primary() as unit,
            self.writer.fence(admission) as header,
        ):
            task = asyncio.current_task()
            if (
                unit is None
                or unit.read_only
                or unit.owner_task is not task
                or not self.writer.owns_publication_resource(unit.resource)
            ):
                raise unavailable()
            session = unit.resource
            transaction = session.get_transaction()
            if (
                header is None
                or header.tenant_id != admission.tenant_id
                or header.evidence_version not in (1, 2)
                or header.attempt_id != receipt.source_attempt_id
                or header.descriptor_sha256 != receipt.source_publication_sha256
            ):
                raise unavailable()
            if header.evidence_version == 2:
                await self.location.require_shared_database()
            try:
                result = await write_primary()
            except DBAPIError as error:
                if getattr(error.orig, "sqlstate", None) in {"23514", "42501", "42P01", "42883", "3F000"}:
                    raise unavailable() from error
                raise
            if (
                transaction is None
                or not transaction.is_active
                or session.get_transaction() is not transaction
                or current_unit_of_work("primary") is not unit
                or asyncio.current_task() is not task
                or not self.writer.owns_publication_resource(session)
            ):
                raise unavailable()
            await session.flush()
        return result
