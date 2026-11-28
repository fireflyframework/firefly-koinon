# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Real PostgreSQL consent lifetime, bounded cleanup, and transaction races."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_connection_lifecycle import begin, complete
from test_connection_lifecycle import lifecycle as lifecycle
from test_source_migration_postgres import source_database as source_database

from koinon.integrations.content_sources.authorization_maintenance import SourceAuthorizationMaintenance
from koinon.integrations.content_sources.entities import SourceAuthorizationChallenge as Challenge
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.repositories import SourceChallengeRepository
from koinon.security.authority import primary_authority

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)]


@pytest.fixture
async def independent_sessions(lifecycle):
    _, _, _, context = lifecycle
    engine = create_async_engine(context.config.get("pyfly.data.relational.url"))
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def test_three_cleanup_batches_clear_oldest_expired_secrets_and_preserve_other_state(lifecycle, caplog):
    from prometheus_client import REGISTRY

    service, settings, _, _ = lifecycle
    start, _ = await begin(service)
    expired = datetime.now(UTC) - timedelta(minutes=10)
    async with primary_authority(read_only=False):
        template = await service.challenges.find_by_id(start.challenge_id)
        for n in reversed(range(201)):
            await service.challenges.save(
                Challenge(
                    id=f"expired-{n:03}",
                    connection_id=template.connection_id,
                    tenant_id=template.tenant_id,
                    owner=template.owner,
                    session_hash=template.session_hash,
                    state_hash=f"state-{n}",
                    config_fingerprint=template.config_fingerprint,
                    connection_revision=1,
                    status="pending",
                    secret_ciphertext=b"synthetic-expired",
                    expires_at=expired + timedelta(microseconds=n // 50),
                )
            )
        before = [
            (row.id, row.status, row.expires_at, row.created_at)
            for row in await service.challenges._require_session().scalars(
                select(Challenge).order_by(Challenge.id)
            )
        ]
    cleanup = SourceAuthorizationMaintenance(service.challenges, settings)
    assert await cleanup.cleanup() == 100
    assert REGISTRY.get_sample_value("koinon_source_authorization_cleanup_backlog") == 101
    assert REGISTRY.get_sample_value("koinon_source_authorization_cleanup_oldest_lag_seconds") >= 600
    assert "source_authorization_cleanup_overdue" in caplog.text
    assert "synthetic-expired" not in caplog.text and start.challenge_id not in caplog.text
    async with primary_authority():
        assert [
            row.id
            for row in await service.challenges._require_session().scalars(
                select(Challenge).where(Challenge.secret_ciphertext.is_(None)).order_by(Challenge.id)
            )
        ] == [f"expired-{n:03}" for n in range(100)]
    assert await cleanup.cleanup() == 100
    assert await cleanup.cleanup() == 1
    assert await cleanup.cleanup() == 0
    assert REGISTRY.get_sample_value("koinon_source_authorization_cleanup_backlog") == 0
    async with primary_authority():
        rows = list(
            await service.challenges._require_session().scalars(select(Challenge).order_by(Challenge.id))
        )
        assert [(row.id, row.status, row.expires_at, row.created_at) for row in rows] == before
        assert sum(row.secret_ciphertext is not None for row in rows) == 1
        assert (await service.challenges.find_by_id(start.challenge_id)).secret_ciphertext is not None
        connection = await service.connections.owned("tenant", "issuer|alice", start.connection_id)
        assert connection.status == "pending" and connection.revision == 1


async def test_final_audit_failure_rolls_back_grant_but_does_not_restore_consumed_secret(
    lifecycle, monkeypatch
):
    from koinon.catalog.entities import AuditEvent

    service, _, _, _ = lifecycle
    start, state = await begin(service)
    audit = service.catalog._audit

    async def reject_final_audit(actor, tenant, event, *args, **kwargs):
        result = await audit(actor, tenant, event, *args, **kwargs)
        if event == "source.connected":
            raise RuntimeError("Synthetic audit persistence failure")
        return result

    monkeypatch.setattr(service.catalog, "_audit", reject_final_audit)
    with pytest.raises(RuntimeError, match="Synthetic audit"):
        await complete(service, start, state)
    async with primary_authority():
        connection = await service.connections.owned("tenant", "issuer|alice", start.connection_id)
        challenge = await service.challenges.find_by_id(start.challenge_id)
        assert connection.status == "pending" and connection.secret_ciphertext is None
        assert connection.revision == 1
        assert challenge.status == "exchanging" and challenge.secret_ciphertext is None
        assert (
            await service.challenges._require_session().scalar(
                select(func.count()).select_from(AuditEvent).where(AuditEvent.action == "source.connected")
            )
            == 0
        )


async def test_legacy_completed_and_exchanging_secrets_clear_without_grant_changes(lifecycle):
    service, settings, _, _ = lifecycle
    completed, state = await begin(service)
    await complete(service, completed, state)
    exchanging, _ = await begin(service)
    async with primary_authority(read_only=False):
        first = await service.challenges.find_by_id(completed.challenge_id)
        second = await service.challenges.find_by_id(exchanging.challenge_id)
        first.secret_ciphertext = second.secret_ciphertext = b"synthetic-legacy-secret"
        second.status = "exchanging"
        connection = await service.connections.owned("tenant", "issuer|alice", completed.connection_id)
        grant, revision = connection.secret_ciphertext, connection.revision
    assert await SourceAuthorizationMaintenance(service.challenges, settings).cleanup() == 2
    async with primary_authority():
        first = await service.challenges.find_by_id(completed.challenge_id)
        second = await service.challenges.find_by_id(exchanging.challenge_id)
        assert first.secret_ciphertext is None and second.secret_ciphertext is None
        assert first.status == "completed" and second.status == "exchanging"
        connection = await service.connections.owned("tenant", "issuer|alice", completed.connection_id)
        assert connection.secret_ciphertext == grant and connection.revision == revision


async def test_cleanup_skips_locked_oldest_and_rollback_keeps_it_eligible(lifecycle, independent_sessions):
    service, settings, _, _ = lifecycle
    first, _ = await begin(service)
    second, _ = await begin(service)
    async with primary_authority(read_only=False):
        for i, start in enumerate((first, second)):
            row = await service.challenges.find_by_id(start.challenge_id)
            row.expires_at = datetime.now(UTC) - timedelta(minutes=10 - i)
    async with independent_sessions.begin() as locked:
        oldest = await locked.scalar(
            select(Challenge).where(Challenge.id == first.challenge_id).with_for_update()
        )
        assert oldest.secret_ciphertext is not None
        cleanup = SourceAuthorizationMaintenance(service.challenges, settings)
        assert await cleanup.cleanup() == 1
        assert await cleanup.cleanup() == 0
    async with independent_sessions() as rollback, rollback.begin():
        assert await SourceChallengeRepository(session=rollback).clear_unusable_secrets(100) == 1
        await rollback.rollback()
    assert await cleanup.cleanup() == 1
    assert await cleanup.cleanup() == 0


async def expire(service, start):
    async with primary_authority(read_only=False):
        row = await service.challenges.find_by_id(start.challenge_id)
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)


async def test_consume_lock_first_blocks_neither_cleanup_nor_expiry(lifecycle, monkeypatch):
    service, settings, remote, _ = lifecycle
    start, state = await begin(service)
    await expire(service, start)
    locked, release = asyncio.Event(), asyncio.Event()
    database_time = service.challenges.database_time
    consumer = None

    async def time_after_lock():
        if asyncio.current_task() is consumer:
            locked.set()
            await release.wait()
        return await database_time()

    monkeypatch.setattr(service.challenges, "database_time", time_after_lock)
    consumer = asyncio.create_task(complete(service, start, state))
    try:
        async with asyncio.timeout(2):
            await locked.wait()
            assert await SourceAuthorizationMaintenance(service.challenges, settings).cleanup() == 0
        release.set()
        with pytest.raises(SourceError):
            await consumer
    finally:
        release.set()
        if not consumer.done():
            consumer.cancel()
        await asyncio.gather(consumer, return_exceptions=True)
    assert remote["calls"] == []
    assert await SourceAuthorizationMaintenance(service.challenges, settings).cleanup() == 1


async def test_cleanup_lock_first_prevents_expired_consume_after_wait(
    lifecycle, independent_sessions, monkeypatch
):
    service, settings, remote, _ = lifecycle
    start, state = await begin(service)
    await expire(service, start)
    entered = asyncio.Event()
    backend_pid = None
    consume = service.challenges.consume

    async def observe_consume(*args, **kwargs):
        nonlocal backend_pid
        backend_pid = await service.challenges._require_session().scalar(select(func.pg_backend_pid()))
        entered.set()
        return await consume(*args, **kwargs)

    monkeypatch.setattr(service.challenges, "consume", observe_consume)
    consumer = None
    try:
        async with independent_sessions.begin() as cleanup_session:
            assert await SourceChallengeRepository(session=cleanup_session).clear_unusable_secrets(100) == 1
            consumer = asyncio.create_task(complete(service, start, state))
            async with asyncio.timeout(2):
                await entered.wait()
                while not await cleanup_session.scalar(
                    select(func.cardinality(func.pg_blocking_pids(backend_pid)))
                ):
                    # Await the database lock condition, never a timing-dependent sleep.
                    continue
                assert not consumer.done()
        with pytest.raises(SourceError):
            await consumer
    finally:
        if consumer is not None:
            if not consumer.done():
                consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
    assert remote["calls"] == []
    async with primary_authority():
        row = await service.challenges.find_by_id(start.challenge_id)
        assert row.status == "pending" and row.secret_ciphertext is None
    assert await SourceAuthorizationMaintenance(service.challenges, settings).cleanup() == 0


async def test_cleanup_commits_independently_of_an_enclosing_write(lifecycle):
    service, settings, _, _ = lifecycle
    start, _ = await begin(service)
    await expire(service, start)
    with pytest.raises(RuntimeError, match="Abort outer write"):
        async with primary_authority(read_only=False):
            assert await SourceAuthorizationMaintenance(service.challenges, settings).cleanup() == 1
            raise RuntimeError("Abort outer write")
    async with primary_authority():
        row = await service.challenges.find_by_id(start.challenge_id)
        assert row.secret_ciphertext is None and row.status == "pending"


async def test_cleanup_deadline_rolls_back_and_reports_retryable_failure(lifecycle, monkeypatch, caplog):
    from prometheus_client import REGISTRY

    service, settings, _, _ = lifecycle
    start, _ = await begin(service)
    await expire(service, start)
    cleanup = SourceAuthorizationMaintenance(service.challenges, settings)
    original = service.challenges.clear_unusable_secrets
    failures = REGISTRY.get_sample_value("koinon_source_authorization_cleanup_failures_total")

    async def stall_after_update(limit):
        await original(limit)
        await asyncio.Event().wait()

    with monkeypatch.context() as patch:
        patch.setattr(service.challenges, "clear_unusable_secrets", stall_after_update)
        async with asyncio.timeout(8):
            await cleanup.tick()
    assert REGISTRY.get_sample_value("koinon_source_authorization_cleanup_failures_total") == failures + 1
    assert "source_authorization_cleanup_failed" in caplog.text
    async with primary_authority():
        assert (await service.challenges.find_by_id(start.challenge_id)).secret_ciphertext is not None
    assert await cleanup.cleanup() == 1


async def test_telemetry_failure_cannot_prevent_committed_secret_removal(lifecycle, monkeypatch, caplog):
    import math

    from prometheus_client import REGISTRY

    service, settings, _, _ = lifecycle
    start, _ = await begin(service)
    await expire(service, start)

    async def failed_observation():
        raise TimeoutError("Synthetic metric scan deadline")

    monkeypatch.setattr(service.challenges, "cleanup_backlog", failed_observation)
    assert await SourceAuthorizationMaintenance(service.challenges, settings).cleanup() == 1
    async with primary_authority():
        assert (await service.challenges.find_by_id(start.challenge_id)).secret_ciphertext is None
    assert math.isnan(REGISTRY.get_sample_value("koinon_source_authorization_cleanup_backlog"))
    assert "source_authorization_cleanup_observation_failed" in caplog.text


async def test_decryption_failure_rolls_back_consume_before_recovery(lifecycle):
    from pyfly.kernel import ServiceUnavailableException

    service, _, remote, _ = lifecycle
    start, state = await begin(service)
    async with primary_authority(read_only=False):
        row = await service.challenges.find_by_id(start.challenge_id)
        ciphertext = row.secret_ciphertext
        row.secret_ciphertext = b"invalid-envelope"
    with pytest.raises(ServiceUnavailableException):
        await complete(service, start, state)
    assert remote["calls"] == []
    async with primary_authority(read_only=False):
        row = await service.challenges.find_by_id(start.challenge_id)
        assert row.status == "pending" and row.secret_ciphertext == b"invalid-envelope"
        row.secret_ciphertext = ciphertext

    observed = []

    async def inspect():
        async with primary_authority():
            row = await service.challenges.find_by_id(start.challenge_id)
            observed.append((row.status, row.secret_ciphertext))

    remote["during"] = inspect
    assert (await complete(service, start, state)).status == "connected"
    assert observed == [("exchanging", None)]


async def test_exchange_crossing_expiry_cannot_install_grant_or_restore_secret(lifecycle):
    service, _, remote, _ = lifecycle
    start, state = await begin(service)

    async def cross_expiry():
        await expire(service, start)

    remote["during"] = cross_expiry
    with pytest.raises(SourceError):
        await complete(service, start, state)
    async with primary_authority():
        challenge = await service.challenges.find_by_id(start.challenge_id)
        connection = await service.connections.owned("tenant", "issuer|alice", start.connection_id)
        assert challenge.status == "exchanging" and challenge.secret_ciphertext is None
        assert connection.status == "pending" and connection.secret_ciphertext is None
    assert remote["calls"] == ["exchange"]
