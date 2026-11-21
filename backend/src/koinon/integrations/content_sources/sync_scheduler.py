# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Fair, bounded dispatch through the existing owner-authorized command boundary."""

import asyncio
import logging
import math
from datetime import timedelta

from pyfly.container import service
from pyfly.kernel import ConflictException, ForbiddenException, ServiceUnavailableException
from pyfly.scheduling import scheduled
from pyfly.security.context_holder import SecurityContextHolder
from sqlalchemy.exc import SQLAlchemyError

from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.mapping_v2_service import FolderMappings
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.integrations.content_sources.sync_dtos import SourceControlInput
from koinon.integrations.content_sources.sync_scheduler_claims import ScheduledClaim
from koinon.integrations.content_sources.sync_scheduler_claims import (
    occurrence_operation as occurrence_operation,
)
from koinon.integrations.content_sources.sync_scheduler_repository import SourceSchedulerRepository
from koinon.knowledge.bulk.authority import execution_context
from koinon.security.authority import primary_authority

logger = logging.getLogger(__name__)
_DISPATCH_ERRORS = (
    SourceError,
    ConflictException,
    ForbiddenException,
    ServiceUnavailableException,
    SQLAlchemyError,
)


@service(name="content_sources.scheduler")
class SourceScheduler:
    def __init__(self, mappings: SourceMappings, settings: ContentSourceSettings, folders: FolderMappings):
        self.mappings, self.settings = mappings, settings
        self.folders = folders
        self._busy = asyncio.Lock()

    async def claim_due(self) -> tuple[ScheduledClaim, ...]:
        self.settings.synchronization_options()
        lifetime = (
            math.ceil(self.settings.sync_scheduler_batch_size / self.settings.sync_scheduler_concurrency)
            * 120
            + 60
        )
        async with asyncio.timeout(5), primary_authority(read_only=False):
            return await SourceSchedulerRepository(self.mappings.controls._require_session()).claim_due(
                limit=self.settings.sync_scheduler_batch_size, lease_seconds=lifetime
            )

    async def settle_claim(self, claim: ScheduledClaim, *, success: bool, retry_after=None) -> bool:
        async with primary_authority(read_only=False):
            return await SourceSchedulerRepository(self.mappings.controls._require_session()).settle_claim(
                claim, success=success, retry_after=retry_after
            )

    async def _dispatch(self, claim: ScheduledClaim) -> None:
        command = SourceControlInput(expected_revision=claim.revision, operation_id=claim.operation_id)
        try:
            # Five seconds are reserved for token-checked settlement. If cancellation
            # leaves commit unknown, the durable claim and original receipt recover it.
            async with asyncio.timeout(120):
                success, retry_after = False, None
                try:
                    async with asyncio.timeout(115):
                        with SecurityContextHolder.using(execution_context(claim.owner, None)):
                            commands = self.folders if claim.schema_version == 2 else self.mappings
                            await commands.execute(
                                claim.owner,
                                claim.tenant,
                                claim.mapping,
                                "sync",
                                command,
                                _occurrence=claim.occurrence,
                                _claim=claim,
                            )
                    success = True
                except (*_DISPATCH_ERRORS, TimeoutError) as error:
                    retry_after = getattr(error, "retry_after", None)
                    logger.info(
                        "source_schedule_not_dispatched",
                        extra={"reason_code": getattr(error, "code", "SOURCE_UNAVAILABLE")},
                    )
                await self.settle_claim(claim, success=success, retry_after=retry_after)
        except (*_DISPATCH_ERRORS, TimeoutError):
            logger.warning("source_schedule_settlement_unknown")

    @scheduled(fixed_delay=timedelta(seconds=30))
    async def tick(self):
        if not self.settings.synchronization_enabled or self._busy.locked():
            return
        async with self._busy:
            pending = iter(await self.claim_due())

            async def worker():
                for claim in pending:
                    await self._dispatch(claim)

            # Only the bounded workers become tasks; queued claims do not create tasks.
            async with asyncio.TaskGroup() as group:
                for _ in range(self.settings.sync_scheduler_concurrency):
                    group.create_task(worker())
