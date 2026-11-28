# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Lease maintenance preserves durable ownership without changing work ordering."""

import asyncio
from contextlib import asynccontextmanager
from contextvars import Context
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pyfly.kernel import ConflictException
from sqlalchemy import delete, event, func, select, text
from test_source_concurrency_postgres import wait_for_blocked_connection
from test_sync_scheduler_service import scheduled_service as scheduled_service
from test_sync_worker import empty_listing as empty_listing
from test_sync_worker import lifecycle as lifecycle
from test_sync_worker import review as review
from test_sync_worker import source_database as source_database
from test_sync_worker import worker as worker

from koinon.catalog.entities import Membership
from koinon.catalog.errors import AccessDenied
from koinon.integrations.content_sources import (
    sync_controls,
    sync_execution,
    sync_heartbeat,
    sync_runs,
    sync_worker,
    worker_repository,
)
from koinon.integrations.content_sources.mapping_policies import SourcePolicies
from koinon.integrations.content_sources.sync_dtos import (
    SourceControlInput,
    SourcePolicyApplyInput,
    SourcePolicyReviewInput,
)
from koinon.integrations.content_sources.sync_entities import (
    SourceSyncRun,
    SourceSyncState,
)
from koinon.integrations.content_sources.sync_runs import SourceRunRepository
from koinon.jobs.entities import Job
from koinon.security.authority import primary_authority

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("extra_granted_seconds", [0, 60])
async def test_repeated_owned_claim_preserves_fairness_and_attempt(worker, extra_granted_seconds):
    lease = await worker.worker.operations.claim(
        "tenant",
        "issuer|alice",
        worker.run_id,
        worker.worker.worker_id,
        worker.worker.settings.sync_lease_seconds + extra_granted_seconds,
    )
    assert lease is not None
    async with primary_authority(fresh=True):
        session = worker.mappings.controls._require_session()
        run = await session.get(SourceSyncRun, worker.run_id)
        job = await session.get(Job, run.job_id)
        before = (job.updated_at, run.updated_at, job.attempts, job.worker_id)
    retained = await worker.worker._claim("tenant", "issuer|alice", worker.run_id)
    assert retained is not None and retained.attempt == lease.attempt
    async with primary_authority(fresh=True):
        session = worker.mappings.controls._require_session()
        run = await session.get(SourceSyncRun, worker.run_id)
        job = await session.get(Job, run.job_id)
        assert (job.updated_at, run.updated_at, job.attempts, job.worker_id) == before
        assert job.lease_until == retained.expires_at >= lease.expires_at


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_heartbeat_retains_ownership_while_real_bulk_capacity_is_held(worker):
    current = await worker.worker._claim("tenant", "issuer|alice", worker.run_id)
    original_expiry = datetime.now(UTC) + timedelta(seconds=45)
    async with primary_authority(read_only=False, fresh=True):
        session = worker.mappings.controls._require_session()
        job = await session.get(Job, current.job_id)
        job.lease_until = original_expiry
        before = (job.updated_at, job.attempts, job.worker_id)
    current = replace(current, expires_at=original_expiry)
    control = worker.worker.heartbeat
    slot = control.reserve(current.tenant_id, current.owner, current.run_id)
    control.register(slot, current)
    held, release = asyncio.Event(), asyncio.Event()

    async def native_work():
        async with worker.worker.admission.hold("bulk"):
            held.set()
            await release.wait()

    native = asyncio.create_task(native_work())
    try:
        await held.wait()
        assert worker.worker.admission.worker_active == 1
        await control.renew()
        assert not native.done() and worker.worker.admission.worker_waiting == 0
        async with primary_authority(fresh=True):
            session = worker.mappings.controls._require_session()
            job = await session.get(Job, current.job_id)
            assert job.lease_until > original_expiry + timedelta(seconds=120)
            assert (job.updated_at, job.attempts, job.worker_id) == before
        async with primary_authority(read_only=False, fresh=True):
            session = worker.mappings.controls._require_session()
            challenger = await SourceRunRepository(session=session).claim(
                "tenant",
                "issuer|alice",
                worker.run_id,
                "challenger",
                at=original_expiry + timedelta(seconds=1),
                lease_seconds=360,
            )
            assert challenger is None
    finally:
        release.set()
        await native
        await control.close()


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_owner_revocation_during_page_discards_checkpoint_and_renewal(worker, monkeypatch):
    entered, proceed = asyncio.Event(), asyncio.Event()
    original = worker.mappings.browser.source
    worker.pages.append(worker.page(0, 1))

    @asynccontextmanager
    async def blocked_source(scope, tokens):
        async with original(scope, tokens) as adapter:
            children = adapter.children

            async def blocked_children(identifier, cursor=None):
                entered.set()
                await proceed.wait()
                return await children(identifier, cursor)

            adapter.children = blocked_children
            yield adapter

    monkeypatch.setattr(worker.mappings.browser, "source", blocked_source)
    task = asyncio.create_task(worker.worker.run_once("tenant", "issuer|alice", worker.run_id))
    try:
        await entered.wait()
        async with primary_authority(read_only=False, fresh=True):
            session = worker.mappings.controls._require_session()
            run = await session.get(SourceSyncRun, worker.run_id)
            job = await session.get(Job, run.job_id)
            original_expiry = job.lease_until
            await session.execute(delete(Membership).where(Membership.subject == "issuer|alice"))
        proceed.set()
        with pytest.raises(AccessDenied):
            await task
        await worker.worker.heartbeat.renew()
        async with primary_authority(fresh=True):
            session = worker.mappings.controls._require_session()
            run = await session.get(SourceSyncRun, worker.run_id)
            job = await session.get(Job, run.job_id)
            assert run.page_sequence == 0 and not run.enumeration_complete
            assert job.lease_until == original_expiry
        with pytest.raises(AccessDenied):
            await worker.worker.run_once("tenant", "issuer|alice", worker.run_id)
    finally:
        proceed.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await worker.worker.heartbeat.close()


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("boundary", ["cancelled", "expired"])
async def test_renewal_rejects_wrong_identity_cancelled_and_expired_jobs(worker, boundary):
    current = await worker.worker._claim("tenant", "issuer|alice", worker.run_id)
    async with primary_authority(fresh=True):
        session = worker.mappings.controls._require_session()
        job = await session.get(Job, current.job_id)
        before = (job.lease_until, job.attempts, job.updated_at)
    for changed in (
        {"tenant_id": "other"},
        {"owner": "issuer|other"},
        {"mapping_id": "other"},
        {"run_id": "other"},
        {"job_id": "other"},
        {"worker_id": "other"},
        {"attempt": current.attempt + 1},
        {"mapping_revision": current.mapping_revision + 1},
        {"connection_revision": current.connection_revision + 1},
        {"policy_id": "other"},
        {"reconciliation_only": True},
    ):
        async with primary_authority(read_only=False, fresh=True):
            session = worker.mappings.controls._require_session()
            assert (
                await SourceRunRepository(session=session).renew_owned(
                    replace(current, **changed), lease_seconds=360
                )
                is None
            )
    async with primary_authority(read_only=False, fresh=True):
        session = worker.mappings.controls._require_session()
        job = await session.get(Job, current.job_id)
        assert (job.lease_until, job.attempts, job.updated_at) == before
        revision = (await session.get(SourceSyncState, worker.mapping_id)).revision
        if boundary == "expired":
            job.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    if boundary == "cancelled":
        await worker.mappings.execute(
            "issuer|alice",
            "tenant",
            worker.mapping_id,
            "cancel",
            SourceControlInput(expected_revision=revision, operation_id=str(uuid4())),
            target_run_id=worker.run_id,
        )
    async with primary_authority(read_only=False, fresh=True):
        session = worker.mappings.controls._require_session()
        assert await SourceRunRepository(session=session).renew_owned(current, lease_seconds=360) is None
        job = await session.get(Job, current.job_id)
        if boundary == "expired":
            assert job.lease_until < datetime.now(UTC)
        else:
            assert (await session.get(SourceSyncRun, worker.run_id)).cancel_requested_at is not None


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_all_sixty_four_registrations_receive_committed_bounded_renewal(worker):
    first = await worker.worker._claim("tenant", "issuer|alice", worker.run_id)
    current = [first]
    policies = worker.review.context.get_bean(SourcePolicies)
    for index in range(1, 64):
        root_id = f"heartbeat-root-{index}"
        worker.review.state.parents[root_id] = ("root",)
        accepted = await policies.review(
            "issuer|alice",
            "tenant",
            "browser-a",
            SourcePolicyReviewInput(
                **worker.review.request.model_dump(exclude={"root_id"}),
                root_id=root_id,
                operation_id=str(uuid4()),
            ),
        )
        await policies.apply(
            "issuer|alice",
            "tenant",
            "browser-a",
            accepted.mapping_id,
            SourcePolicyApplyInput(
                operation_id=str(uuid4()),
                expected_revision=1,
                review_id=accepted.policy_id,
                review_digest=accepted.review_digest,
            ),
        )
        queued = await worker.mappings.execute(
            "issuer|alice",
            "tenant",
            accepted.mapping_id,
            "sync",
            SourceControlInput(operation_id=str(uuid4()), expected_revision=1),
        )
        lease = await worker.worker._claim("tenant", "issuer|alice", queued.run_id)
        assert lease is not None
        current.append(lease)
    original_expiry = datetime.now(UTC) + timedelta(seconds=45)
    async with primary_authority(read_only=False, fresh=True):
        session = worker.mappings.controls._require_session()
        engine = (await session.connection()).sync_connection.engine
        for lease in current:
            (await session.get(Job, lease.job_id)).lease_until = original_expiry
    current = [replace(lease, expires_at=original_expiry) for lease in current]
    control = worker.worker.heartbeat
    for item in current:
        slot = control.reserve(item.tenant_id, item.owner, item.run_id)
        assert slot is not None
        control.register(slot, item)
    assert control.reserve("tenant", "issuer|alice", "overflow") is None
    commits = []

    def committed(connection):
        commits.append(connection)

    event.listen(engine, "commit", committed)
    try:
        await control.renew()
        event.remove(engine, "commit", committed)
        assert len(commits) == 2
        async with primary_authority(fresh=True):
            session = worker.mappings.controls._require_session()
            jobs = (
                await session.execute(
                    select(Job.id, Job.lease_until, Job.attempts).where(
                        Job.id.in_([item.job_id for item in current])
                    )
                )
            ).all()
            assert len(jobs) == 64
            assert all(
                row.lease_until > original_expiry + timedelta(seconds=120) and row.attempts == first.attempt
                for row in jobs
            )
    finally:
        if event.contains(engine, "commit", committed):
            event.remove(engine, "commit", committed)
        await control.close()


def skew_worker_clocks(monkeypatch, hours_ahead):
    class SkewedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(hours=hours_ahead)

    for module in (sync_runs, worker_repository, sync_controls, sync_execution, sync_heartbeat, sync_worker):
        monkeypatch.setattr(module, "datetime", SkewedClock, raising=False)


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("hours_ahead", [-12, 12])
async def test_worker_clocks_cannot_change_database_lease_authority(worker, monkeypatch, hours_ahead):
    scope = ("tenant", "issuer|alice", worker.run_id)
    operations = worker.worker.operations
    lease = await operations.claim(*scope, "original-worker", 360)
    assert lease is not None

    skew_worker_clocks(monkeypatch, hours_ahead)

    assert await operations.candidate("other-worker") is None
    assert await operations.claim(*scope, "other-worker", 360) is None
    async with primary_authority(read_only=False, fresh=True):
        session = worker.mappings.controls._require_session()
        records = SourceRunRepository(session=session)
        _, _, job = await records.fenced(lease, publication=True)
        job.lease_until = await session.scalar(select(func.clock_timestamp())) - timedelta(seconds=1)

    async with primary_authority(read_only=False, fresh=True):
        session = worker.mappings.controls._require_session()
        with pytest.raises(ConflictException, match="Source execution lease is unavailable"):
            await SourceRunRepository(session=session).fenced(lease, publication=True)

    assert not await operations.defer(*scope, lease, "original-worker", 60)
    assert await operations.candidate("other-worker") == scope
    takeover = await operations.claim(*scope, "other-worker", 360)
    assert takeover is not None and takeover.attempt == lease.attempt + 1
    assert await operations.defer(*scope, takeover, "other-worker", 60)
    async with primary_authority(fresh=True):
        session = worker.mappings.controls._require_session()
        now = await session.scalar(select(func.clock_timestamp()))
        job = await session.get(Job, takeover.job_id)
        assert timedelta(seconds=350) < job.lease_until - now <= timedelta(seconds=360)
        assert timedelta(seconds=50) < job.available_at - now <= timedelta(seconds=60)


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("trigger", ["manual", "scheduled"])
async def test_new_runs_are_due_on_the_database_clock(scheduled_service, monkeypatch, trigger):
    _, policies, scheduler, reviewed = scheduled_service
    skew_worker_clocks(monkeypatch, -12 if trigger == "scheduled" else 12)
    if trigger == "scheduled":
        await scheduler.tick()
    else:
        await scheduler.mappings.execute(
            "issuer|alice",
            "tenant",
            reviewed.mapping_id,
            "sync",
            SourceControlInput(expected_revision=2, operation_id=str(uuid4())),
        )
    async with primary_authority(fresh=True):
        session = policies.records._require_session()
        now = await session.scalar(select(func.clock_timestamp()))
        job = (await session.scalars(select(Job))).one()
        assert timedelta() <= now - job.available_at < timedelta(seconds=60)


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_fence_rechecks_expiry_after_waiting_for_job_lock(worker, source_database, monkeypatch):
    lease = await worker.worker._claim("tenant", "issuer|alice", worker.run_id)
    url, _, _ = source_database
    uri = url.set(drivername="postgresql").render_as_string(hide_password=False)

    async def fence():
        async with primary_authority(read_only=False, fresh=True):
            session = worker.mappings.controls._require_session()
            await session.execute(text("SET LOCAL application_name='sync_clock_lock_wait'"))
            await SourceRunRepository(session=session).fenced(lease, publication=True)

    checking = None
    try:
        async with primary_authority(read_only=False, fresh=True):
            session = worker.mappings.controls._require_session()
            job = await session.scalar(select(Job).where(Job.id == lease.job_id).with_for_update())
            started = await session.scalar(select(func.clock_timestamp()))

            class AdmissionClock(datetime):
                @classmethod
                def now(cls, tz=None):
                    return started

            monkeypatch.setattr(sync_runs, "datetime", AdmissionClock, raising=False)
            checking = asyncio.create_task(fence(), context=Context())
            await wait_for_blocked_connection(uri, "sync_clock_lock_wait")
            job.lease_until = await session.scalar(select(func.clock_timestamp()))
        with pytest.raises(ConflictException, match="Source execution lease is unavailable"):
            await asyncio.wait_for(checking, 10)
    finally:
        if checking is not None:
            checking.cancel()
            await asyncio.gather(checking, return_exceptions=True)


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_worker_renews_and_finishes_real_page_on_a_fast_host(worker, monkeypatch):
    scope = ("tenant", "issuer|alice", worker.run_id)
    current = await worker.worker._claim(*scope)
    skew_worker_clocks(monkeypatch, 12)
    control = worker.worker.heartbeat
    slot = control.reserve(*scope)
    control.register(slot, current)
    try:
        await control.renew()
        assert control.reserve(*scope) is slot
        worker.pages.append(worker.page(0, 0))
        assert await worker.worker.run_once(*scope) == "succeeded"
        async with primary_authority(fresh=True):
            session = worker.mappings.controls._require_session()
            run = await session.get(SourceSyncRun, worker.run_id)
            assert run.enumeration_complete and run.page_sequence == 1
            assert (await session.get(Job, current.job_id)).attempts == current.attempt
    finally:
        await control.close()


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("existing_owner", [False, True])
async def test_local_budget_includes_database_round_trip(worker, monkeypatch, existing_owner):
    scope = ("tenant", "issuer|alice", worker.run_id)
    operations = worker.worker.operations
    if existing_owner:
        assert await operations.claim(*scope, "worker", 360)
    elapsed = 1000.0
    monkeypatch.setattr(sync_execution, "monotonic", lambda: elapsed, raising=False)
    monkeypatch.setattr(sync_runs, "monotonic", lambda: elapsed, raising=False)

    def delay_clock_reply(_conn, _cur, statement, _params, _ctx, _many):
        nonlocal elapsed
        if "clock_timestamp()" in statement:
            elapsed += 20

    async with primary_authority(fresh=True):
        session = worker.mappings.controls._require_session()
        engine = (await session.connection()).sync_connection.engine
    event.listen(engine, "after_cursor_execute", delay_clock_reply)
    try:
        current = await operations.claim(*scope, "worker", 360)
    finally:
        event.remove(engine, "after_cursor_execute", delay_clock_reply)
    assert current is not None
    control = worker.worker.heartbeat
    slot = control.reserve(*scope)
    control.register(slot, current)
    try:
        elapsed += 335
        # The 20s transfer and 335s elapsed leave 5s, inside the 10s cancellation margin.
        assert control.reserve(*scope) is not slot
    finally:
        await control.close()
