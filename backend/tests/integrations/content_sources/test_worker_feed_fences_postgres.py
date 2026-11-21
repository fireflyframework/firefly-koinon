# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A committed ancestor tombstone fences an unchanged child's exact work across recovery."""

import asyncio
from uuid import uuid4

import psycopg
import pytest
from provider_http_fixture import Entry
from provider_http_fixture import provider_http as provider_http
from pyfly.kernel import ConflictException
from test_connection_lifecycle import lifecycle as lifecycle
from test_feed_repository_postgres import feed as feed
from test_feed_repository_postgres import page as receipt_page
from test_folder_activation_journey_postgres import activation_request, public_client, review_folder
from test_folder_activation_journey_postgres import folder_process as folder_process
from test_folder_activation_journey_postgres import folder_roles as folder_roles
from test_folder_sync_execution_postgres import folder_execution as folder_execution
from test_mapping_review import review as review
from test_source_concurrency_postgres import source_sessions as source_sessions
from test_source_migration_postgres import load
from test_source_migration_postgres import source_database as source_database

from koinon.integrations.content_sources.dtos import Account, RemoteItem, SourceScope
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.feed_entities import SourceFeedResolution, SourceFeedState
from koinon.integrations.content_sources.feed_ports import FeedEvent, FeedScope, PreparedFeedPage
from koinon.integrations.content_sources.feed_repository import FeedRepository
from koinon.integrations.content_sources.mapping_entities import SourceMapping, SourceObject
from koinon.integrations.content_sources.read_repository import SourceReadRepository
from koinon.integrations.content_sources.sync_checkpoints import SourceCheckpoints
from koinon.integrations.content_sources.sync_controls import SyncAuthorityCapture
from koinon.integrations.content_sources.sync_entities import (
    SourceMappingPolicy,
    SourceSyncRun,
    SourceSyncWork,
)
from koinon.integrations.content_sources.sync_intake import SourceSyncIntake
from koinon.integrations.content_sources.sync_walk import WalkItem, WalkPage
from koinon.integrations.content_sources.worker_repository import SqlWorkerOperations
from koinon.knowledge.bulk.ports import SourceIntakeAdmission

pytestmark = pytest.mark.integration


async def test_folder_removal_blocks_existing_child_work_and_reads_across_epoch(
    folder_execution, source_database
):
    value, lease = folder_execution, folder_execution.lease
    target, role, _ = source_database
    with psycopg.connect(target.set(drivername="postgresql").render_as_string(hide_password=False)) as db:
        roles = load("deploy/provision_roles.py")
        for suffix in ("states", "pages", "resolutions", "expansions", "usage"):
            roles.grant_table(db, "koinon_content_feed_" + suffix, role)
        roles.grant_table(db, "koinon_content_folder_bindings", role)
        roles.grant_source_credential_presence(db, role)
    source = SourceScope(Account("google_drive", "provider-alice"), "drive")
    folder = RemoteItem(source, "finance", "Finance", "folder", "v1", None, "", ("mixed-root",))
    child = RemoteItem(source, "file", "Budget.xlsx", "file", "v1", 5, "", ("finance",), True)
    async with value.sessions.begin() as session:
        policy = await session.get(SourceMappingPolicy, lease.policy_id)
        capture = SyncAuthorityCapture(
            lease.connection_revision,
            policy.authority_sha256,
            policy.id,
            policy.policy_sha256,
            value.policy.processing_policy.processing_revision,
        )
        scope = FeedScope(
            lease.tenant_id,
            lease.owner,
            lease.mapping_id,
            "connection",
            source,
            "mixed-root",
            policy.id,
            policy.policy_sha256,
            policy.authority_sha256,
            True,
            (),
        )
        repo = FeedRepository(session)
        initial = await repo.snapshot(scope)
        seed = await repo.seed_baseline(initial, b"sealed-start")
        generation = await repo.generation_for(seed, lease.run_id)
        _, pin = await SourceCheckpoints(session=session).append(
            lease,
            0,
            WalkPage(
                (WalkItem(folder, ("mixed-root",)), WalkItem(child, ("mixed-root", "finance"))), None, True, 2
            ),
            cursor_ciphertext=None,
            processing_capabilities=value.capabilities,
            inventory_generation=generation,
            feed_page=True,
        )
        active = await repo.begin_catchup(seed)
        admission = SourceIntakeAdmission(
            lease.tenant_id,
            lease.owner,
            lease.mapping_id,
            lease.mapping_revision,
            lease.connection_revision,
            lease.run_id,
            ("workspace", "project", "folder"),
            (pin,),
        )
        await SourceSyncIntake(session=session)._fence(admission)
        mapping = await session.get(SourceMapping, lease.mapping_id)
        origin = await session.get(SourceObject, pin.object_id)
        await SourceReadRepository(session=session)._require_feed_read(lease.tenant_id, [(mapping, origin)])
        await repo.append(
            active,
            PreparedFeedPage(
                "1" * 64,
                "2" * 64,
                b"events",
                b"terminal",
                True,
                1,
                (FeedEvent(0, "finance", "removed"),),
                "3" * 64,
                capture,
            ),
            lease.run_id,
        )

    for recover in (False, True):
        async with value.sessions.begin() as session:
            repo = FeedRepository(session)
            if recover:
                await repo.recovery(await repo.snapshot(scope))
            mapping = await session.get(SourceMapping, lease.mapping_id)
            origin = await session.get(SourceObject, pin.object_id)
            assert origin.generation == pin.generation
            with pytest.raises(ConflictException):
                await SourceSyncIntake(session=session)._fence(admission)
            with pytest.raises(SourceError, match="unavailable"):
                await SourceReadRepository(session=session)._require_feed_read(
                    lease.tenant_id, [(mapping, origin)]
                )


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_google_folder_only_removal_reconciles_previously_observed_descendants(
    folder_process, source_database, review, provider_http
):
    with source_database[2].begin() as db:
        db.exec_driver_sql("SELECT canon_revision.enforce_writers(true)")
        db.exec_driver_sql("SELECT structured_revision.enforce_writers(true)")
    async with folder_process("worker"), folder_process("api") as api, public_client(api) as client:
        receipt = await review_folder(client, review.request, expected_items=set())
        mapping_id = receipt["mapping_id"]
        route = f"mappings/{mapping_id}"
        applied = await client.post(f"{route}/apply", json=activation_request(receipt))
        assert applied.status_code == 200, applied.text

        async def synchronize():
            mapping = await client.get(route)
            assert mapping.status_code == 200, mapping.text
            queued = await client.post(
                f"{route}/sync",
                json={"operation_id": str(uuid4()), "expected_revision": mapping.json()["control_revision"]},
            )
            assert queued.status_code == 200, queued.text
            async with asyncio.timeout(50):
                while True:
                    response = await client.get(f"runs/{queued.json()['run_id']}")
                    assert response.status_code == 200, response.text
                    run = response.json()
                    if run["finished_at"] is not None:
                        return run
                    await asyncio.sleep(0.2)

        assert (await synchronize())["status"] == "succeeded"
        provider_http.put(Entry("finance", "Finance", "selected"))
        provider_http.put(Entry("child", "Quarter.tsv", "finance", "text/plain", b"1"))
        await synchronize()
        with source_database[2].connect() as db:
            assert set(
                db.exec_driver_sql(
                    "SELECT item_id FROM koinon_content_objects WHERE mapping_id=%s", (mapping_id,)
                ).scalars()
            ) == {"finance", "child"}

        # The provider sends no descendant event when the enclosing folder vanishes.
        provider_http.remove("finance")
        await synchronize()
        with source_database[2].connect() as db:
            assert set(
                db.exec_driver_sql(
                    "SELECT item_id,state FROM koinon_content_objects WHERE mapping_id=%s", (mapping_id,)
                ).all()
            ) == {("finance", "removed"), ("child", "removed")}
            epoch, outstanding = db.exec_driver_sql(
                "SELECT epoch,outstanding FROM koinon_content_feed_states WHERE mapping_id=%s", (mapping_id,)
            ).one()
            assert epoch >= 2 and outstanding == 0


async def test_catchup_keeps_only_the_latest_unstarted_file_eligible_for_dispatch(folder_execution):
    value = folder_execution
    source = SourceScope(Account("google_drive", "provider-alice"), "drive")
    pins = []
    async with value.sessions.begin() as session:
        for sequence, version in enumerate(("v1", "v2")):
            child = RemoteItem(source, "budget", "Budget.xlsx", "file", version, 5, "", ("mixed-root",), True)
            (pin,) = await SourceCheckpoints(session=session).append(
                value.lease,
                sequence,
                WalkPage((WalkItem(child, ("mixed-root",)),), None, True, 1),
                cursor_ciphertext=None,
                processing_capabilities=value.capabilities,
                inventory_generation=1,
                feed_page=True,
            )
            pins.append(pin)
        run = await session.get(SourceSyncRun, value.lease.run_id)
        assert not await SqlWorkerOperations._retire_superseded(session, run)
    async with value.sessions() as session:
        first = await session.get(SourceSyncWork, pins[0].work_id)
        latest = await session.get(SourceSyncWork, pins[1].work_id)
        assert (first.status, first.error_code, first.attempt_id) == (
            "removed",
            "SOURCE_GENERATION_SUPERSEDED",
            None,
        )
        assert (latest.status, latest.remote_version, latest.attempt_id) == ("admitted", "v2", None)


async def test_previous_epoch_reconciliation_resumes_past_ineligible_objects_then_wraps(
    feed, source_database
):
    sessions, scope = feed
    target, role, _ = source_database
    with psycopg.connect(target.set(drivername="postgresql").render_as_string(hide_password=False)) as db:
        roles = load("deploy/provision_roles.py")
        for table in ("koinon_content_policies", "koinon_content_sync_states", "lattice_jobs"):
            roles.grant_table(db, table, role)
    async with sessions.begin() as session:
        repo = FeedRepository(session)
        start = await repo.snapshot(scope)
        ids = [f"waiting-{index}" for index in range(100)]
        session.add_all(
            SourceObject(
                id=item,
                tenant_id=scope.tenant_id,
                mapping_id=scope.mapping_id,
                item_id=item,
                generation=1,
                mapping_revision=1,
                remote_version="v1",
                state="pending",
            )
            for item in ids
        )
        await session.flush()
        old = await repo.append(
            start,
            receipt_page([(item, "upsert") for item in ids] + [("untracked", "upsert")], terminal=True),
            "first-run",
        )
        recovery = await repo.recovery(await repo.snapshot(scope))
        await repo.append(recovery, receipt_page([], terminal=True), "first-run")
        terminal = await repo.snapshot(scope)
        generation = await repo.generation_for(terminal, "first-run")

    for expected_more, expected_outstanding in [(True, 101), (False, 100)]:
        async with sessions.begin() as session:
            run = await session.get(SourceSyncRun, "first-run")
            repo = FeedRepository(session)
            more = await SqlWorkerOperations._reconcile_prior_page(repo, run, terminal, generation)
            assert more is expected_more
            assert (
                await session.get(SourceFeedState, (scope.tenant_id, scope.mapping_id))
            ).outstanding == expected_outstanding
    async with sessions.begin() as session:
        assert (await session.get(SourceFeedResolution, (old.id, 100))).state == "superseded"
        for item in ids:
            (await session.get(SourceObject, item)).last_complete_scan_generation = generation
    async with sessions.begin() as session:
        repo = FeedRepository(session)
        run = await session.get(SourceSyncRun, "first-run")
        assert not await SqlWorkerOperations._reconcile_prior_page(repo, run, terminal, generation)
        assert (await session.get(SourceFeedState, (scope.tenant_id, scope.mapping_id))).outstanding == 0
        await repo.close_cycle(terminal)
