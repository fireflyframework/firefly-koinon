# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Schedule bounded folder upgrade work under the deployed worker's SQL identity."""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import UUID

from pydantic import TypeAdapter
from pyfly.container import repository, service
from pyfly.context.conditions import conditional_on_property
from pyfly.scheduling import scheduled
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.folder_policy_upgrades import (
    FolderUpgradeRunner,
    UpgradeClaim,
    UpgradeState,
    UpgradeVerifier,
    UpgradeWork,
    VerificationFailure,
)
from koinon.integrations.content_sources.process_readiness import SourceProcessIdentity
from koinon.integrations.content_sources.read_repository import SourceReadRepository
from koinon.operations.process import verify_isolated_process_identity
from koinon.security.authority import primary_authority

_log = logging.getLogger(__name__)
_CLAIM = TypeAdapter(UpgradeClaim)
_STATE = TypeAdapter(UpgradeState)


class SqlUpgradeWork:
    def __init__(self, transaction, username: str):
        self.transaction, self.username = transaction, username

    async def _scalar(self, statement, **parameters):
        async with asyncio.timeout(5), self.transaction() as session:
            await verify_isolated_process_identity(session, self.username)
            return await session.scalar(statement, parameters)

    async def next_operation(self) -> UUID | None:
        return await self._scalar(text("SELECT koinon_adoption.next_operation()"))

    async def enumerate(self, operation_id: UUID, page_size: int) -> UpgradeState:
        result = await self._scalar(
            text("SELECT koinon_adoption.enumerate_operation(:operation,:page)"),
            operation=operation_id,
            page=page_size,
        )
        if result is None:
            raise SourceError("version_changed")
        return _STATE.validate_python(result["state"])

    async def claim_item(self, operation_id: UUID) -> UpgradeClaim | None:
        result = await self._scalar(
            text("SELECT koinon_adoption.claim_operation(:operation)"), operation=operation_id
        )
        return None if result is None else _CLAIM.validate_python(result)

    async def fail(self, claim: UpgradeClaim, reason: VerificationFailure) -> None:
        await self._scalar(
            text("SELECT koinon_adoption.fail_operation_item(:operation,:object,:lease,:reason)"),
            operation=claim.operation_id,
            object=claim.object_id,
            lease=claim.lease,
            reason=reason,
        )


@repository(name="content_sources.upgrade_worker_records")
class DatabaseUpgradeWork(SqlUpgradeWork):
    def __init__(self, records: SourceReadRepository, identity: SourceProcessIdentity):
        if identity.role != "worker":
            raise ValueError("Folder verification needs the worker database identity")

        @asynccontextmanager
        async def transaction():
            async with primary_authority(read_only=False, fresh=True):
                yield records._require_session()

        super().__init__(transaction, identity.username)


@service(name="content_sources.upgrade_worker_scheduler")
@conditional_on_property("koinon.process.role", having_value="worker")
class FolderUpgradeScheduler:
    def __init__(self, work: UpgradeWork, verifier: UpgradeVerifier):
        self.runner = FolderUpgradeRunner(work, verifier)
        self.busy = asyncio.Lock()

    @scheduled(fixed_delay=timedelta(seconds=1))
    async def tick(self):
        if self.busy.locked():
            return
        async with self.busy:
            try:
                await self.runner.advance()
            except (SourceError, SQLAlchemyError, TimeoutError) as error:
                # The next tick recovers committed work through a fresh transaction.
                _log.warning("Folder upgrade dispatch unavailable (%s)", type(error).__name__)
