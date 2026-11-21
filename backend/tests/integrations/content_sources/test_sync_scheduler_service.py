# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Scheduled commands recover committed receipts without repeating provider calls."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import literal, select
from test_connection_lifecycle import lifecycle as lifecycle
from test_mapping_policy_service import empty_listing as empty_listing
from test_mapping_review import review as review
from test_source_migration_postgres import source_database as source_database

from koinon.catalog.entities import AuditEvent
from koinon.integrations.content_sources import sync_controls
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.mapping_policies import SourcePolicies
from koinon.integrations.content_sources.sync_dtos import (
    SourceControlInput,
    SourcePolicyApplyInput,
    SourcePolicyReviewInput,
)
from koinon.integrations.content_sources.sync_entities import (
    SourceControlOperation,
    SourceSyncRun,
    SourceSyncState,
)
from koinon.integrations.content_sources.sync_scheduler import SourceScheduler
from koinon.jobs.entities import Job
from koinon.jobs.errors import JobConflict
from koinon.security.authority import primary_authority


@pytest.fixture
async def scheduled_service(empty_listing):
    review = empty_listing
    policies = review.context.get_bean(SourcePolicies)
    scheduler = review.context.get_bean(SourceScheduler)
    request = SourcePolicyReviewInput(
        **{**review.request.model_dump(), "schedule": {"kind": "interval", "seconds": 900}},
        operation_id=str(uuid4()),
    )
    reviewed = await policies.review("issuer|alice", "tenant", "browser-a", request)
    await policies.apply(
        "issuer|alice",
        "tenant",
        "browser-a",
        reviewed.mapping_id,
        SourcePolicyApplyInput(
            operation_id=str(uuid4()),
            expected_revision=1,
            review_id=reviewed.policy_id,
            review_digest=reviewed.review_digest,
        ),
    )
    async with primary_authority(read_only=False):
        state = await policies.records._require_session().get(SourceSyncState, reviewed.mapping_id)
        state.next_run_at, state.revision = datetime.now(UTC) - timedelta(seconds=1), 2
    scheduler.settings.enabled = scheduler.settings.synchronization_enabled = True
    return review, policies, scheduler, reviewed


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_lost_dispatch_response_replays_original_receipt_without_provider_io(
    scheduled_service, monkeypatch
):
    review, policies, scheduler, reviewed = scheduled_service
    original = scheduler.mappings.execute
    committed = []

    async def lose_response(*args, **kwargs):
        result = await original(*args, **kwargs)
        committed.append((args, kwargs, result))
        raise SourceError("timeout")

    monkeypatch.setattr(scheduler.mappings, "execute", lose_response)
    await scheduler.tick()
    assert len(committed) == 1
    calls = len(review.state.calls)
    args, kwargs, receipt = committed[0]
    assert await original(*args, **kwargs) == receipt
    await scheduler.tick()
    assert len(review.state.calls) == calls and len(committed) == 1
    async with primary_authority():
        session = policies.records._require_session()
        assert len(list((await session.scalars(select(Job))).all())) == 1
        assert len(list((await session.scalars(select(SourceControlOperation))).all())) == 1
        state = await session.get(SourceSyncState, reviewed.mapping_id)
        assert state.scheduler_claim_token is None and state.scheduler_failure_count == 0


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_cancellation_inside_control_transaction_rolls_back_run_and_receipt(
    scheduled_service, monkeypatch
):
    _, policies, scheduler, reviewed = scheduled_service
    writing, hold = asyncio.Event(), asyncio.Event()

    async def interrupted_audit(*_args, **_kwargs):
        writing.set()
        await hold.wait()

    monkeypatch.setattr(scheduler.mappings.authority.catalog, "_audit", interrupted_audit)
    task = asyncio.create_task(scheduler.tick())
    try:
        await asyncio.wait_for(writing.wait(), 5)
        async with primary_authority():
            session = policies.records._require_session()
            assert list((await session.scalars(select(Job))).all()) == []
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    async with primary_authority():
        session = policies.records._require_session()
        assert list((await session.scalars(select(Job))).all()) == []
        assert list((await session.scalars(select(SourceControlOperation))).all()) == []
        state = await session.get(SourceSyncState, reviewed.mapping_id)
        assert state.revision == 2 and state.scheduler_claim_token is not None
        assert state.next_run_at < datetime.now(UTC)


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("after_expiry", [timedelta(), timedelta(microseconds=1)])
async def test_claim_expiring_during_audit_rolls_back_all_scheduled_effects(
    scheduled_service, monkeypatch, after_expiry
):
    _, policies, scheduler, reviewed = scheduled_service
    (claim,) = await scheduler.claim_due()
    original_audit = scheduler.mappings.authority.catalog._audit

    async def audit_at_expiry(*args, **kwargs):
        await original_audit(*args, **kwargs)
        # Only the clock boundary changes; admission, audit, and persistence stay real.
        monkeypatch.setattr(
            sync_controls,
            "func",
            SimpleNamespace(clock_timestamp=lambda: literal(claim.expires_at + after_expiry)),
        )

    monkeypatch.setattr(scheduler.mappings.authority.catalog, "_audit", audit_at_expiry)
    conflict = None
    try:
        await scheduler.mappings.execute(
            claim.owner,
            claim.tenant,
            claim.mapping,
            "sync",
            SourceControlInput(operation_id=claim.operation_id, expected_revision=claim.revision),
            _occurrence=claim.occurrence,
            _claim=claim,
        )
    except JobConflict as error:
        conflict = error
    async with primary_authority():
        session = policies.records._require_session()
        assert list((await session.scalars(select(Job))).all()) == []
        assert list((await session.scalars(select(SourceSyncRun))).all()) == []
        assert list((await session.scalars(select(SourceControlOperation))).all()) == []
        assert list(
            (await session.scalars(select(AuditEvent).where(AuditEvent.action == "source.sync"))).all()
        ) == []
        state = await session.get(SourceSyncState, reviewed.mapping_id)
        assert state.next_run_at == claim.occurrence and state.revision == claim.revision
        assert state.scheduler_claim_token == claim.token
    assert conflict is not None and conflict.code == "SOURCE_SCHEDULE_CLAIM_CHANGED"
