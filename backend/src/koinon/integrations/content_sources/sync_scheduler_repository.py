# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Short, database-clock dispatch claims using the existing source lock order."""

import logging
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import exists, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from koinon.integrations.content_sources.entities import PersonalSourceConnection
from koinon.integrations.content_sources.mapping_entities import SourceMapping
from koinon.integrations.content_sources.sync_dtos import SourceControlInput
from koinon.integrations.content_sources.sync_entities import (
    SourceControlOperation,
    SourceSyncRun,
    SourceSyncState,
)
from koinon.integrations.content_sources.sync_scheduler_claims import (
    ScheduledClaim,
    clear_claim,
    matches_claim,
)

logger = logging.getLogger(__name__)


async def scheduler_transaction_limits(session: AsyncSession) -> None:
    await session.execute(text("SET LOCAL lock_timeout = '1s'"))
    await session.execute(text("SET LOCAL statement_timeout = '4s'"))


class SourceSchedulerRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    @staticmethod
    def _active(mapping):
        return exists().where(
            SourceSyncRun.mapping_id == mapping.id,
            SourceSyncRun.tenant_id == mapping.tenant_id,
            SourceSyncRun.status.in_(("queued", "running", "reconciling")),
        )

    async def claim_due(self, *, limit: int, lease_seconds: int) -> tuple[ScheduledClaim, ...]:
        await scheduler_transaction_limits(self.session)
        now = (await self.session.execute(select(func.clock_timestamp()))).scalar_one()
        eligible = (
            SourceMapping.status == "active",
            SourceSyncState.enabled.is_(True),
            SourceSyncState.next_run_at <= now,
            or_(
                SourceSyncState.scheduler_retry_not_before.is_(None),
                SourceSyncState.scheduler_retry_not_before <= now,
            ),
            or_(
                SourceSyncState.scheduler_claim_token.is_(None),
                SourceSyncState.scheduler_claim_until <= now,
            ),
            ~self._active(SourceMapping),
        )
        oldest = await self.session.scalar(
            select(func.min(SourceSyncState.next_run_at))
            .join(SourceMapping, SourceMapping.id == SourceSyncState.mapping_id)
            .where(SourceSyncState.tenant_id == SourceMapping.tenant_id, *eligible)
        )
        # Lock connections first, then mappings, then state, as source controls do.
        # SKIP LOCKED prevents a busy owner from stalling another worker's batch.
        candidates = await self.session.execute(
            select(SourceMapping.id, SourceMapping.tenant_id)
            .join(PersonalSourceConnection, PersonalSourceConnection.id == SourceMapping.connection_id)
            .join(SourceSyncState, SourceSyncState.mapping_id == SourceMapping.id)
            .where(
                PersonalSourceConnection.tenant_id == SourceMapping.tenant_id,
                PersonalSourceConnection.owner == SourceMapping.owner,
                SourceSyncState.tenant_id == SourceMapping.tenant_id,
                *eligible,
            )
            .order_by(
                SourceSyncState.scheduler_last_attempt_at.asc().nulls_first(),
                SourceSyncState.next_run_at,
                SourceMapping.tenant_id,
                SourceMapping.id,
            )
            .limit(limit)
            .with_for_update(of=PersonalSourceConnection, skip_locked=True)
        )
        claims = []
        for mapping_id, tenant in candidates:
            mapping = await self.session.scalar(
                select(SourceMapping)
                .where(SourceMapping.id == mapping_id, SourceMapping.tenant_id == tenant)
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            )
            if mapping is None:
                continue
            state = await self.session.scalar(
                select(SourceSyncState)
                .join(SourceMapping, SourceMapping.id == SourceSyncState.mapping_id)
                .where(
                    SourceSyncState.mapping_id == mapping_id, SourceSyncState.tenant_id == tenant, *eligible
                )
                .with_for_update(of=SourceSyncState, skip_locked=True)
                .execution_options(populate_existing=True)
            )
            if state is None or state.next_run_at is None:
                continue
            if state.scheduler_claim_token is not None:
                await self._recover_expired(mapping, state, now)
                continue
            claim = ScheduledClaim(
                tenant,
                mapping.owner,
                mapping_id,
                state.accepted_policy_id,
                state.revision,
                state.next_run_at,
                uuid4(),
                now + timedelta(seconds=lease_seconds),
                mapping.schema_version,
            )
            state.scheduler_last_attempt_at = now
            state.scheduler_claim_token = claim.token
            state.scheduler_claim_until = claim.expires_at
            state.scheduler_claim_policy_id = claim.policy
            state.scheduler_claim_control_revision = claim.revision
            state.scheduler_claim_occurrence_at = claim.occurrence
            claims.append(claim)
        await self.session.flush()
        logger.info(
            "source_scheduler_claimed",
            extra={
                "claimed_count": len(claims),
                "oldest_eligible_age_seconds": max(0, (now - oldest).total_seconds()) if oldest else 0,
            },
        )
        return tuple(claims)

    async def _recover_expired(self, mapping, state, now):
        from koinon.integrations.content_sources.sync_controls import control_digest

        claim = ScheduledClaim(
            state.tenant_id,
            mapping.owner,
            state.mapping_id,
            state.scheduler_claim_policy_id,
            state.scheduler_claim_control_revision,
            state.scheduler_claim_occurrence_at,
            state.scheduler_claim_token,
            state.scheduler_claim_until,
            mapping.schema_version,
        )
        request = SourceControlInput(operation_id=claim.operation_id, expected_revision=claim.revision)
        receipt = await self.session.scalar(
            select(SourceControlOperation).where(
                SourceControlOperation.tenant_id == claim.tenant,
                SourceControlOperation.owner == claim.owner,
                SourceControlOperation.operation_id == claim.operation_id,
                SourceControlOperation.mapping_id == claim.mapping,
                SourceControlOperation.api_version == claim.schema_version,
                SourceControlOperation.action == "sync",
                SourceControlOperation.expected_revision == claim.revision,
                SourceControlOperation.target_run_id.is_(None),
                SourceControlOperation.payload_sha256
                == control_digest(
                    claim.mapping, "sync", request, None, claim.occurrence, api_version=claim.schema_version
                ),
            )
        )
        if receipt is not None:
            clear_claim(state, reset_failures=True)
        else:
            self._failed(state, now)
        logger.info(
            "source_scheduler_expired_claim_recovered",
            extra={"receipt_recovered": receipt is not None, "failure_count": state.scheduler_failure_count},
        )

    @staticmethod
    def _failed(state: SourceSyncState, now: datetime, retry_after: int | None = None) -> None:
        state.scheduler_failure_count = min(state.scheduler_failure_count + 1, 2147483647)
        delay = min(900, 30 * 2 ** min(state.scheduler_failure_count - 1, 5))
        if type(retry_after) is int:
            delay = max(delay, min(3600, retry_after))
        state.scheduler_retry_not_before = now + timedelta(seconds=delay)
        clear_claim(state)

    async def settle_claim(
        self, claim: ScheduledClaim, *, success: bool, retry_after: int | None = None
    ) -> bool:
        await scheduler_transaction_limits(self.session)
        connection = await self.session.scalar(
            select(PersonalSourceConnection)
            .join(SourceMapping, SourceMapping.connection_id == PersonalSourceConnection.id)
            .where(
                SourceMapping.id == claim.mapping,
                SourceMapping.tenant_id == claim.tenant,
                SourceMapping.owner == claim.owner,
                PersonalSourceConnection.tenant_id == claim.tenant,
                PersonalSourceConnection.owner == claim.owner,
            )
            .with_for_update(of=PersonalSourceConnection)
        )
        if connection is None:
            return False
        mapping = await self.session.scalar(
            select(SourceMapping)
            .where(SourceMapping.id == claim.mapping, SourceMapping.tenant_id == claim.tenant)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        state = await self.session.scalar(
            select(SourceSyncState)
            .where(SourceSyncState.mapping_id == claim.mapping, SourceSyncState.tenant_id == claim.tenant)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            mapping is None
            or mapping.status != "active"
            or mapping.schema_version != claim.schema_version
            or state is None
            or not matches_claim(state, claim)
        ):
            return False
        now = (await self.session.execute(select(func.clock_timestamp()))).scalar_one()
        if claim.expires_at <= now:
            return False
        age = (
            max(0, (now - state.scheduler_last_attempt_at).total_seconds())
            if state.scheduler_last_attempt_at is not None
            else 0
        )
        if success:
            clear_claim(state, reset_failures=True)
        else:
            self._failed(state, now, retry_after)
        await self.session.flush()
        logger.info(
            "source_scheduler_settled",
            extra={
                "success": success,
                "failure_count": state.scheduler_failure_count,
                "claim_age_seconds": age,
            },
        )
        return True
