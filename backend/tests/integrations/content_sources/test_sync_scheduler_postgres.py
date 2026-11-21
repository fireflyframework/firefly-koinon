# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Durable scheduling cannot strand healthy work behind failing providers."""

import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Json
from sqlalchemy import text
from test_folder_processing_schema_postgres import folder
from test_source_concurrency_postgres import source_sessions as source_sessions
from test_source_concurrency_postgres import wait_for_blocked_connection
from test_source_migration_postgres import source_database as source_database
from test_sync_controls_postgres import control_state as control_state
from test_sync_schema_postgres import clone_mapping, policy, state

from koinon.integrations.content_sources import sync_scheduler
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.integrations.content_sources.sync_controls import SourceControlRepository, control_digest
from koinon.integrations.content_sources.sync_dtos import SourceControlInput
from koinon.integrations.content_sources.sync_scheduler import SourceScheduler
from koinon.jobs.errors import JobConflict

pytestmark = pytest.mark.integration


@pytest.fixture
def scheduler_context(control_state, monkeypatch):
    sessions, uri = control_state
    current = ContextVar("scheduler_test_session")

    @asynccontextmanager
    async def transaction(**_options):
        async with sessions.begin() as session:
            token = current.set(session)
            try:
                yield
            finally:
                current.reset(token)

    monkeypatch.setattr(sync_scheduler, "primary_authority", transaction)
    controls = SimpleNamespace(_require_session=current.get)
    return controls, uri


async def test_failing_oldest_batch_does_not_starve_healthy_eleventh(scheduler_context):
    controls, uri = scheduler_context
    with psycopg.connect(uri) as connection:
        for index in range(10):
            identifier = f"mapping-{index:02d}"
            clone_mapping(connection, identifier, root=f"root-{index:02d}")
            policy(connection, identifier, ancestry=[f"root-{index:02d}"])
            state(connection, identifier)
        connection.execute(
            "UPDATE koinon_content_sync_states SET next_run_at=now()-interval '1 minute',revision=revision+1"
        )
    dispatched = []

    async def execute(_owner, _tenant, mapping, *_args, **_kwargs):
        if mapping != "mapping-09":
            raise SourceError("unavailable")
        dispatched.append(mapping)

    scheduler = SourceScheduler(
        SimpleNamespace(controls=controls, execute=execute),
        ContentSourceSettings(enabled=True, synchronization_enabled=True),
        SimpleNamespace(),
    )
    await scheduler.tick()
    assert dispatched == []
    # Make every failed row eligible again: durable attempt order, not merely
    # the retry delay, must put the never-attempted row in the next batch.
    with psycopg.connect(uri) as connection:
        connection.execute(
            "UPDATE koinon_content_sync_states SET scheduler_retry_not_before=now()-interval '1 second'"
        )
    await scheduler.tick()
    assert dispatched == ["mapping-09"]


def scheduler(controls):
    return SourceScheduler(
        SimpleNamespace(controls=controls),
        ContentSourceSettings(enabled=True, synchronization_enabled=True),
        SimpleNamespace(),
    )


async def test_two_workers_claim_once_without_advancing_control_or_occurrence(scheduler_context):
    controls, uri = scheduler_context
    with psycopg.connect(uri) as connection:
        before = connection.execute("SELECT revision,next_run_at FROM koinon_content_sync_states").fetchone()
    first, second = await asyncio.gather(scheduler(controls).claim_due(), scheduler(controls).claim_due())
    assert len(first) + len(second) == 1
    claim = (first or second)[0]
    with psycopg.connect(uri) as connection:
        row = connection.execute(
            "SELECT revision,next_run_at,scheduler_claim_token,scheduler_claim_until-"
            "scheduler_last_attempt_at FROM koinon_content_sync_states"
        ).fetchone()
    assert row[:2] == before and row[2] == claim.token and row[3].total_seconds() == 420


async def test_failure_backoff_is_durable_capped_and_does_not_move_occurrence(scheduler_context):
    controls, uri = scheduler_context
    service = scheduler(controls)
    occurrence = None
    for count, seconds in enumerate((30, 60, 120, 240, 480, 900, 900), 1):
        (claim,) = await service.claim_due()
        occurrence = occurrence or claim.occurrence
        assert await service.settle_claim(claim, success=False)
        with psycopg.connect(uri) as connection:
            row = connection.execute(
                "SELECT scheduler_failure_count,scheduler_retry_not_before-clock_timestamp(),"
                "scheduler_claim_token,revision,next_run_at FROM koinon_content_sync_states"
            ).fetchone()
            assert row[0] == count and seconds - 2 < row[1].total_seconds() <= seconds
            assert row[2:] == (None, 1, occurrence)
            connection.execute(
                "UPDATE koinon_content_sync_states SET scheduler_retry_not_before=now()-interval '1 second'"
            )


async def test_stale_or_forged_claim_cannot_settle_newer_worker(scheduler_context):
    controls, uri = scheduler_context
    service = scheduler(controls)
    (old,) = await service.claim_due()
    assert not await service.settle_claim(replace(old, token=uuid4()), success=True)
    assert await service.settle_claim(old, success=False, retry_after=10000)
    with psycopg.connect(uri) as connection:
        remaining = (
            connection.execute(
                "SELECT scheduler_retry_not_before-clock_timestamp() FROM koinon_content_sync_states"
            )
            .fetchone()[0]
            .total_seconds()
        )
        assert 3598 < remaining <= 3600
        connection.execute(
            "UPDATE koinon_content_sync_states SET scheduler_retry_not_before=now()-interval '1 second'"
        )
    (fresh,) = await service.claim_due()
    assert fresh.token != old.token and fresh.operation_id == old.operation_id
    assert not await service.settle_claim(old, success=True)
    with psycopg.connect(uri) as connection:
        assert connection.execute(
            "SELECT scheduler_claim_token,scheduler_failure_count FROM koinon_content_sync_states"
        ).fetchone() == (fresh.token, 1)


async def test_expired_claim_recovers_with_backoff_without_resetting_fairness(scheduler_context):
    controls, uri = scheduler_context
    service = scheduler(controls)
    await service.claim_due()
    with psycopg.connect(uri) as connection:
        attempted = connection.execute(
            "UPDATE koinon_content_sync_states SET scheduler_last_attempt_at=now()-interval '2 seconds',"
            "scheduler_claim_until=now()-interval '1 second' RETURNING scheduler_last_attempt_at"
        ).fetchone()[0]
    assert await service.claim_due() == ()
    with psycopg.connect(uri) as connection:
        row = connection.execute(
            "SELECT scheduler_claim_token,scheduler_failure_count,scheduler_last_attempt_at,"
            "scheduler_retry_not_before>clock_timestamp(),revision FROM koinon_content_sync_states"
        ).fetchone()
        assert row == (None, 1, attempted, True, 1)


async def test_pause_invalidates_claim_without_late_failure_overwriting_state(
    scheduler_context, control_state
):
    controls, uri = scheduler_context
    sessions, _ = control_state
    service = scheduler(controls)
    (claim,) = await service.claim_due()
    async with sessions.begin() as session:
        await SourceControlRepository(session=session).apply(
            claim.tenant,
            claim.owner,
            claim.mapping,
            "pause",
            SourceControlInput(operation_id=str(uuid4()), expected_revision=claim.revision),
        )
    assert not await service.settle_claim(claim, success=False)
    with psycopg.connect(uri) as connection:
        assert connection.execute(
            "SELECT enabled,revision,scheduler_claim_token,scheduler_failure_count "
            "FROM koinon_content_sync_states"
        ).fetchone() == (False, 2, None, 0)


async def test_dispatch_admits_only_four_concurrent_commands_and_cancels_them(scheduler_context):
    controls, uri = scheduler_context
    with psycopg.connect(uri) as connection:
        for index in range(4):
            identifier = f"mapping-{index}"
            clone_mapping(connection, identifier, root=f"root-{index}")
            policy(connection, identifier, ancestry=[f"root-{index}"])
            state(connection, identifier)
    started, release = asyncio.Event(), asyncio.Event()
    entered, cancelled = [], []

    async def execute(_owner, _tenant, mapping, *_args, **_kwargs):
        entered.append(mapping)
        if len(entered) == 4:
            started.set()
        try:
            await release.wait()
        finally:
            cancelled.append(mapping)

    service = scheduler(controls)
    service.mappings.execute = execute
    task = asyncio.create_task(service.tick())
    try:
        await asyncio.wait_for(started.wait(), 2)
        assert len(entered) == 4
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert sorted(cancelled) == sorted(entered)
    with psycopg.connect(uri) as connection:
        assert connection.execute(
            "SELECT count(*) FROM koinon_content_sync_states WHERE scheduler_claim_token IS NOT NULL"
        ).fetchone() == (5,)
        assert connection.execute(
            "SELECT sum(scheduler_failure_count) FROM koinon_content_sync_states"
        ).fetchone() == (0,)


async def test_command_deadline_cancels_provider_and_records_retry(scheduler_context, monkeypatch):
    controls, uri = scheduler_context
    cancelled = False
    original_timeout = asyncio.timeout

    def immediate_command_deadline(seconds):
        return original_timeout(0 if seconds == 115 else seconds)

    async def execute(*_args, **_kwargs):
        nonlocal cancelled
        try:
            await asyncio.Event().wait()
        finally:
            cancelled = True

    service = scheduler(controls)
    service.mappings.execute = execute
    monkeypatch.setattr(sync_scheduler.asyncio, "timeout", immediate_command_deadline)
    await asyncio.wait_for(service.tick(), 2)
    assert cancelled
    with psycopg.connect(uri) as connection:
        assert connection.execute(
            "SELECT scheduler_claim_token,scheduler_failure_count,"
            "scheduler_retry_not_before>clock_timestamp(),revision FROM koinon_content_sync_states"
        ).fetchone() == (None, 1, True, 1)


@pytest.fixture
def folder_schedule(scheduler_context):
    controls, uri = scheduler_context
    with psycopg.connect(uri) as connection:
        folder(connection)
        connection.execute(
            "UPDATE koinon_content_sync_states SET enabled=(mapping_id='folder-map'),revision=revision+1"
        )
    return scheduler(controls), uri


async def test_folder_schedule_selects_owner_authorized_folder_commands(folder_schedule):
    service, _ = folder_schedule
    calls = []

    async def legacy(*args, **kwargs):
        calls.append(("legacy", args[2]))

    async def mixed(owner, tenant, mapping, action, command, *, _occurrence, _claim):
        calls.append(("folder", owner, tenant, mapping, action, command.operation_id == _claim.operation_id))

    service.mappings.execute = legacy
    service.folders.execute = mixed
    await service.tick()
    assert calls == [("folder", "issuer|alice", "retained", "folder-map", "sync", True)]


def insert_scheduled_receipt(connection, claim, receipt_family, digest_family):
    request = SourceControlInput(operation_id=claim.operation_id, expected_revision=claim.revision)
    digest = control_digest(claim.mapping, "sync", request, None, claim.occurrence, api_version=digest_family)
    result = {
        "receipt_id": "receipt",
        "operation_id": claim.operation_id,
        "action": "sync",
        "control_revision": claim.revision + 1,
        "disposition": "queued",
    }
    connection.execute(
        "INSERT INTO koinon_content_control_operations "
        "(id,tenant_id,owner,operation_id,action,mapping_id,expected_revision,result_revision,"
        "payload_sha256,result_json,created_at,api_version) "
        "VALUES('receipt',%s,%s,%s,'sync',%s,%s,%s,%s,%s,now(),%s)",
        (
            claim.tenant,
            claim.owner,
            claim.operation_id,
            claim.mapping,
            claim.revision,
            claim.revision + 1,
            digest,
            Json(result),
            receipt_family,
        ),
    )


@pytest.mark.parametrize(
    ("receipt_family", "digest_family", "recovered"), [(2, 2, True), (1, 1, False), (1, 2, False)]
)
async def test_expired_folder_claim_only_recovers_its_family_receipt(
    folder_schedule, receipt_family, digest_family, recovered
):
    service, uri = folder_schedule
    (claim,) = await service.claim_due()
    with psycopg.connect(uri) as connection:
        insert_scheduled_receipt(connection, claim, receipt_family, digest_family)
        connection.execute(
            "UPDATE koinon_content_sync_states SET scheduler_last_attempt_at=now()-interval '2 seconds',"
            "scheduler_claim_until=now()-interval '1 second' WHERE mapping_id='folder-map'"
        )
    assert await service.claim_due() == ()
    with psycopg.connect(uri) as connection:
        assert connection.execute(
            "SELECT scheduler_claim_token,scheduler_failure_count,scheduler_retry_not_before IS NULL "
            "FROM koinon_content_sync_states WHERE mapping_id='folder-map'"
        ).fetchone() == (None, 0 if recovered else 1, recovered)


async def test_wrong_family_cannot_settle_folder_claim(folder_schedule):
    service, uri = folder_schedule
    (claim,) = await service.claim_due()
    assert not await service.settle_claim(replace(claim, schema_version=1), success=True)
    with psycopg.connect(uri) as connection:
        assert connection.execute(
            "SELECT scheduler_claim_token FROM koinon_content_sync_states WHERE mapping_id='folder-map'"
        ).fetchone() == (claim.token,)


async def test_expired_claim_requires_receipt_recovery_before_settlement(folder_schedule):
    service, uri = folder_schedule
    (claim,) = await service.claim_due()
    with psycopg.connect(uri) as connection:
        expired = connection.execute(
            "UPDATE koinon_content_sync_states SET scheduler_last_attempt_at=now()-interval '2 seconds',"
            "scheduler_claim_until=now()-interval '1 second' WHERE mapping_id='folder-map' "
            "RETURNING scheduler_claim_until"
        ).fetchone()[0]
    assert not await service.settle_claim(replace(claim, expires_at=expired), success=True)
    assert await service.claim_due() == ()
    with psycopg.connect(uri) as connection:
        assert connection.execute(
            "SELECT scheduler_failure_count FROM koinon_content_sync_states WHERE mapping_id='folder-map'"
        ).fetchone() == (1,)


@pytest.mark.parametrize(
    ("command_family", "receipt_family", "code"),
    [
        (1, 1, "SOURCE_SCHEDULE_CLAIM_CHANGED"),
        (2, 1, "IDEMPOTENCY_CONFLICT"),
    ],
)
async def test_locked_scheduled_command_rejects_competing_family_receipt(
    folder_schedule, control_state, command_family, receipt_family, code
):
    service, uri = folder_schedule
    sessions, _ = control_state
    (claim,) = await service.claim_due()
    request = SourceControlInput(operation_id=claim.operation_id, expected_revision=claim.revision)
    with psycopg.connect(uri) as competing:
        competing.execute("SELECT id FROM koinon_content_mappings WHERE id='folder-map' FOR UPDATE")
        async with sessions.begin() as session:
            await session.execute(text("SET LOCAL application_name='scheduler-family-replay'"))
            replay = asyncio.create_task(
                SourceControlRepository(session=session).apply(
                    claim.tenant,
                    claim.owner,
                    claim.mapping,
                    "sync",
                    request,
                    _occurrence=claim.occurrence,
                    _claim=claim,
                    api_version=command_family,
                )
            )
            try:
                await wait_for_blocked_connection(uri, "scheduler-family-replay")
                insert_scheduled_receipt(competing, claim, receipt_family, command_family)
                competing.commit()
                with pytest.raises(JobConflict) as rejected:
                    await asyncio.wait_for(replay, 5)
                assert rejected.value.code == code
            finally:
                competing.rollback()
                if not replay.done():
                    replay.cancel()
                    await asyncio.gather(replay, return_exceptions=True)
