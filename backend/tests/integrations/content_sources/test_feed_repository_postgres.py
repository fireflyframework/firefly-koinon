# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Atomic provider change receipts and scoped resolution obligations on PostgreSQL."""

import pytest
from test_source_concurrency_postgres import source_sessions as source_sessions
from test_source_migration_postgres import source_database as source_database
from test_source_migration_postgres import upgrade_sources

pytestmark = pytest.mark.integration


def test_upgrade_preserves_existing_tenant_and_starts_without_an_unverified_cursor(source_database):
    import psycopg
    from test_sync_schema_postgres import job_and_run, seed_operational_mapping

    target, _, engine = source_database
    upgrade_sources(engine, "koinon_0097_intake_capacity")
    with psycopg.connect(target.render_as_string(hide_password=False)) as owner:
        seed_operational_mapping(owner)
        job_and_run(owner, "old-folder-run")
        owner.execute("UPDATE koinon_content_sync_runs SET status='succeeded', finished_at=now()")
    historical = """SELECT to_jsonb(s),to_jsonb(r),to_jsonb(p) FROM koinon_content_sync_states s
        JOIN koinon_content_sync_runs r USING(tenant_id,mapping_id)
        JOIN koinon_content_policies p ON p.id=s.accepted_policy_id"""
    with engine.begin() as db:
        before = db.exec_driver_sql(historical).one()
    upgrade_sources(engine)
    with engine.connect() as db:
        assert db.exec_driver_sql(historical).one() == before
        assert db.exec_driver_sql("SELECT count(*) FROM koinon_content_feed_states").scalar_one() == 0
        assert db.exec_driver_sql("SELECT count(*) FROM koinon_content_feed_pages").scalar_one() == 0


@pytest.fixture
async def feed(source_sessions, source_database):
    import psycopg
    from test_source_migration_postgres import load
    from test_sync_schema_postgres import job_and_run, policy, state

    from koinon.integrations.content_sources.dtos import Account, SourceScope
    from koinon.integrations.content_sources.feed_ports import FeedScope

    sessions, uri = source_sessions
    _, role, _ = source_database
    with psycopg.connect(uri) as db:
        policy(db)
        state(db)
        job_and_run(db, "first-run")
        roles = load("deploy/provision_roles.py")
        for suffix in ("usage", "states", "pages", "resolutions", "expansions"):
            roles.grant_table(db, "koinon_content_feed_" + suffix, role)
        roles.grant_table(db, "koinon_content_sync_runs", role)
        roles.grant_table(db, "koinon_content_folder_bindings", role)
        roles.check_provider_feed_grants(db, role)
    return sessions, FeedScope(
        "retained",
        "issuer|alice",
        "mapping",
        "connection",
        SourceScope(Account("sharepoint", "provider-alice"), "drive"),
        "root",
        "policy-mapping",
        "b" * 64,
        "a" * 64,
        True,
        (),
    )


def page(items, *, terminal=False, digest="a"):
    from koinon.integrations.content_sources.feed_ports import FeedEvent, PreparedFeedPage
    from koinon.integrations.content_sources.sync_controls import SyncAuthorityCapture

    changes = tuple(FeedEvent(i, item, kind) for i, (item, kind) in enumerate(items))
    capture = SyncAuthorityCapture(1, "a" * 64, "policy-mapping", "b" * 64)
    return PreparedFeedPage(
        "1" * 64,
        digest * 64,
        b"sealed-identities",
        b"sealed-cursor",
        terminal,
        len(changes),
        changes,
        "2" * 64,
        capture,
    )


async def test_replayed_pages_are_atomic_and_later_events_invalidate_known_origins(feed):
    from dataclasses import replace

    from pyfly.kernel import ConflictException
    from sqlalchemy import text

    from koinon.integrations.content_sources.feed_repository import FeedRepository

    sessions, scope = feed
    async with sessions.begin() as db:
        start = await FeedRepository(db).snapshot(scope)
    first_page = page([("remote-file", "deleted"), ("unrelated", "upsert"), ("remote-file", "upsert")])
    with pytest.raises(RuntimeError, match="interrupt commit"):
        async with sessions.begin() as db:
            await FeedRepository(db).append(start, first_page, "first-run")
            raise RuntimeError("interrupt commit")
    async with sessions.begin() as db:
        repo = FeedRepository(db)
        assert await repo.snapshot(scope) == start
        assert (await repo.pending(scope)).items == ()
        first = await repo.append(start, first_page, "first-run")
    async with sessions.begin() as db:
        repo = FeedRepository(db)
        replay = await repo.append(
            start, replace(first_page, identity_events_ciphertext=b"fresh-random-IV"), "first-run"
        )
        assert replay == first
        saved = await repo.snapshot(scope)
        assert saved.sequence == 1
        assert await repo.blocked(scope, "origin", (), reading=True)
        assert (await repo.pending(scope)).items == ()
        assert (
            await db.execute(text("SELECT count(*) FROM koinon_content_feed_resolutions"))
        ).scalar_one() == 3
    with pytest.raises(ConflictException):
        async with sessions.begin() as db:
            await FeedRepository(db).append(start, replace(first_page, response_digest="c" * 64), "first-run")
    async with sessions.begin() as db:
        repo = FeedRepository(db)
        await repo.append(saved, replace(page([], terminal=True), input_digest="2" * 64), "first-run")
        last = await repo.snapshot(scope)
        assert last.terminal and last.sequence == 2
        assert len((await repo.pending(scope)).items) == 2
        with pytest.raises(ConflictException):
            await repo.close_cycle(last)


async def test_expansion_blocks_descendants_until_its_last_durable_page(feed):
    from pyfly.kernel import ConflictException

    from koinon.integrations.content_sources.feed_ports import PreparedScopeResult
    from koinon.integrations.content_sources.feed_repository import FeedRepository

    sessions, scope = feed
    async with sessions.begin() as db:
        repo = FeedRepository(db)
        start = await repo.snapshot(scope)
        await repo.append(start, page([("remote-file", "deleted")], terminal=True), "first-run")
        current = await repo.snapshot(scope)
        (row,) = (await repo.pending(scope)).items
        assert row.known_object_id == "origin" and row.known_generation == 2
        result = PreparedScopeResult(
            row.receipt_id,
            row.ordinal,
            row.item_id,
            row.expected_watermark,
            "deleted",
            None,
            (),
            page([]).authority_capture,
            "provider_tombstone",
            "invalidate_descendants",
        )
        await repo.settle(scope, row, result)
        assert await repo.blocked(scope, "child", ("remote-file",), reading=True)
        (expansion,) = await repo.pending_expansions(scope)
        assert (expansion.folder_id, expansion.kind, expansion.position) == (
            "remote-file",
            "invalidate_descendants",
            0,
        )
    with pytest.raises(ConflictException):
        async with sessions.begin() as db:
            await FeedRepository(db).close_cycle(current)
    async with sessions.begin() as db:
        repo = FeedRepository(db)
        await repo.advance_expansion(scope, row.receipt_id, row.ordinal, 0, b"encrypted-next")
    with pytest.raises(ConflictException):
        async with sessions.begin() as db:
            await FeedRepository(db).advance_expansion(scope, row.receipt_id, row.ordinal, 0, None)
    async with sessions.begin() as db:
        repo = FeedRepository(db)
        await repo.advance_expansion(scope, row.receipt_id, row.ordinal, 1, None)
        assert not await repo.blocked(scope, "child", ("remote-file",), reading=True)
        await repo.close_cycle(current)
    async with sessions.begin() as db:
        next_cycle = await FeedRepository(db).snapshot(scope)
        assert (next_cycle.mode, next_cycle.cycle, next_cycle.sequence, next_cycle.committed_ciphertext) == (
            "incremental",
            2,
            0,
            b"sealed-cursor",
        )


async def test_google_start_precedes_walk_and_lost_epoch_never_advances_old_cursor(feed):
    from dataclasses import replace

    from pyfly.kernel import ConflictException

    from koinon.integrations.content_sources.dtos import Account
    from koinon.integrations.content_sources.feed_repository import FeedRepository

    sessions, original_scope = feed
    scope = replace(
        original_scope,
        source=replace(original_scope.source, account=Account("google_drive", "provider-alice")),
    )
    async with sessions.begin() as db:
        repo = FeedRepository(db)
        start = await repo.snapshot(scope)
        seeded = await repo.seed_baseline(start, b"cipher-before-walk")
    async with sessions.begin() as db:
        repo = FeedRepository(db)
        assert await repo.snapshot(scope) == seeded
        catchup = await repo.begin_catchup(seeded)
        await repo.append(catchup, page([("new-object", "upsert")]), "first-run")
        old_state = await repo.snapshot(scope)
        fresh = await repo.recovery(old_state)
        assert (
            fresh.mode,
            fresh.epoch,
            fresh.sequence,
            fresh.committed_ciphertext,
            fresh.resume_ciphertext,
        ) == ("recovery", 2, 0, None, None)
    with pytest.raises(ConflictException):
        async with sessions.begin() as db:
            await FeedRepository(db).append(catchup, page([("new-object", "upsert")]), "first-run")

    async with sessions.begin() as db:
        repo = FeedRepository(db)
        reseeded = await repo.seed_baseline(fresh, b"recovery-start")
        caught = await repo.begin_catchup(reseeded)
        with pytest.raises(ConflictException):
            await repo.reconcile_previous_epoch(caught, 1)
        await repo.append(caught, page([], terminal=True), "first-run")
        completed = await repo.snapshot(scope)
        with pytest.raises(ConflictException):
            await repo.close_cycle(completed)
        with pytest.raises(ConflictException):
            await repo.reconcile_previous_epoch(completed, 2)
        assert (await repo.reconcile_previous_epoch(completed, 1)).settled == 1
        await repo.close_cycle(completed)


async def test_root_invalidation_waits_for_reconciled_membership_in_its_accepted_scope(feed):
    from dataclasses import replace

    from pyfly.kernel import ConflictException
    from sqlalchemy import update

    from koinon.integrations.content_sources.feed_repository import FeedRepository
    from koinon.integrations.content_sources.mapping_entities import SourceObject
    from koinon.integrations.content_sources.sync_entities import SourceFolderBinding

    sessions, scope = feed
    async with sessions.begin() as db:
        repo = FeedRepository(db)
        db.add(
            SourceFolderBinding(
                tenant_id=scope.tenant_id,
                mapping_id=scope.mapping_id,
                remote_folder_id="subfolder",
                remote_parent_id=scope.root_id,
                local_folder_id="folder",
                local_parent_id="project",
                ancestry_json=[scope.root_id],
            )
        )
        initial = await repo.snapshot(scope)
        await repo.append(initial, page([(scope.root_id, "deleted"), ("subfolder", "deleted")]), "first-run")
        old = await repo.snapshot(scope)
        recovered = await repo.recovery(old)
        await repo.append(recovered, page([], terminal=True), "first-run")
        completed = await repo.snapshot(scope)
        with pytest.raises(ConflictException):
            await repo.reconcile_previous_epoch(
                replace(completed, scope=replace(scope, root_id="subfolder")), 1
            )
        assert (await repo.reconcile_previous_epoch(completed, 1)).settled == 0
        assert await repo.blocked(scope, "child", (scope.root_id,), reading=True)

        await db.execute(
            update(SourceObject).where(SourceObject.id == "origin").values(last_complete_scan_generation=1)
        )
        assert (await repo.reconcile_previous_epoch(completed, 1)).settled == 1
        assert not await repo.blocked(scope, "child", (scope.root_id,), reading=True)
        assert await repo.blocked(scope, "child", ("subfolder",), reading=True)
        with pytest.raises(ConflictException):
            await repo.close_cycle(completed)


async def test_competing_checkpoint_writers_cannot_both_advance(feed, source_database):
    from asyncio import create_task
    from dataclasses import replace

    from pyfly.kernel import ConflictException
    from sqlalchemy import text
    from test_source_concurrency_postgres import wait_for_blocked_connection

    from koinon.integrations.content_sources.feed_repository import FeedRepository

    sessions, scope = feed
    async with sessions.begin() as db:
        start = await FeedRepository(db).snapshot(scope)
    async with sessions() as owner, sessions() as other:
        await other.execute(text("SET LOCAL application_name='competing-feed-writer'"))
        committed_page = page([("first", "upsert")], terminal=True)
        await FeedRepository(owner).append(start, committed_page, "first-run")
        competitor = create_task(
            FeedRepository(other).append(
                start, replace(committed_page, response_digest="b" * 64), "first-run"
            )
        )
        try:
            await wait_for_blocked_connection(
                source_database[0].render_as_string(hide_password=False), "competing-feed-writer"
            )
        finally:
            await owner.commit()
        with pytest.raises(ConflictException):
            await competitor
        await other.rollback()
    async with sessions.begin() as db:
        repo = FeedRepository(db)
        (item,) = (await repo.pending(scope)).items
        assert item.item_id == "first"
        assert (await repo.snapshot(scope)).sequence == 1


async def test_capacity_and_cursor_loops_preserve_last_committed_page(feed):
    from dataclasses import replace

    from pyfly.kernel import ConflictException, RateLimitException

    from koinon.integrations.content_sources.feed_repository import FeedRepository

    sessions, scope = feed
    async with sessions.begin() as db:
        repo = FeedRepository(db, max_items=1)
        start = await repo.snapshot(scope)
        await repo.append(start, page([("one", "upsert")]), "first-run")
        saved = await repo.snapshot(scope)
    with pytest.raises(RateLimitException):
        async with sessions.begin() as db:
            await FeedRepository(db, max_items=1).append(
                saved,
                replace(page([("two", "upsert")]), input_digest="2" * 64, result_digest="3" * 64),
                "first-run",
            )
    with pytest.raises(ConflictException):
        async with sessions.begin() as db:
            await FeedRepository(db, max_items=1).append(
                saved, replace(page([]), input_digest="2" * 64, result_digest="1" * 64), "first-run"
            )
    async with sessions.begin() as db:
        repo = FeedRepository(db, max_items=1)
        assert await repo.snapshot(scope) == saved
        await repo.append(saved, replace(page([], terminal=True), input_digest="2" * 64), "first-run")
        (row,) = (await repo.pending(scope)).items
        assert row.item_id == "one"


async def test_busy_mappings_share_tenant_capacity_until_a_cycle_closes(feed, source_database):
    from asyncio import create_task
    from dataclasses import replace

    import psycopg
    from pyfly.kernel import RateLimitException
    from sqlalchemy import text
    from test_source_concurrency_postgres import wait_for_blocked_connection
    from test_sync_schema_postgres import clone_mapping, policy, state

    from koinon.integrations.content_sources.feed_repository import FeedRepository

    sessions, scope = feed
    uri = source_database[0].render_as_string(hide_password=False)
    with psycopg.connect(uri) as db:
        clone_mapping(db, "sibling")
        policy(db, "sibling", ancestry=["child"])
        state(db, "sibling")
    sibling = replace(scope, mapping_id="sibling", policy_id="policy-sibling", root_id="child")

    def bounded(db):
        return FeedRepository(db, max_items=1, max_bytes=8388608 + 16384)

    async with sessions() as holder, sessions() as waiter:
        await waiter.execute(text("SET LOCAL application_name='feed-capacity-waiter'"))
        start = await bounded(holder).snapshot(scope)
        reservation = create_task(bounded(waiter).snapshot(sibling))
        try:
            await wait_for_blocked_connection(uri, "feed-capacity-waiter")
        finally:
            await holder.commit()
        with pytest.raises(RateLimitException) as blocked:
            await reservation
        assert blocked.value.code == "SOURCE_FEED_CAPACITY"
        await waiter.rollback()
    async with sessions.begin() as db:
        repo = bounded(db)
        await repo.append(start, page([], terminal=True), "first-run")
        await repo.close_cycle(await repo.snapshot(scope))
    async with sessions.begin() as db:
        admitted = await bounded(db).snapshot(sibling)
        assert admitted.scope == sibling and admitted.sequence == 0


async def test_pending_and_invalidation_plans_stay_indexed_with_settled_history(feed, source_database):
    from koinon.integrations.content_sources.feed_repository import FeedRepository

    sessions, scope = feed
    async with sessions.begin() as db:
        repo = FeedRepository(db)
        await repo.append(
            await repo.snapshot(scope), page([("remote-file", "deleted")], terminal=True), "first-run"
        )
    engine = source_database[2]
    with engine.begin() as db:
        db.exec_driver_sql("""
            INSERT INTO koinon_content_feed_pages
            (id,tenant_id,mapping_id,policy_id,run_id,epoch,cycle,sequence,revision,input_digest,response_digest,
             result_digest,events_ciphertext,raw_count,terminal)
            SELECT 'history-'||s,'retained','mapping','policy-mapping','first-run',1,1,s,s,repeat('a',64),
                repeat('b',64),repeat('c',64),'events',200,false FROM generate_series(2,51) AS s
        """)
        db.exec_driver_sql("""
            INSERT INTO koinon_content_feed_resolutions
            (page_id,ordinal,tenant_id,mapping_id,epoch,cycle,sequence,item_id,event_kind,state,blocks_read,
             blocks_publication,affects_descendants)
            SELECT 'history-'||s,i,'retained','mapping',1,1,s,'old-'||s||'-'||i,'upsert','unrelated',
                false,false,false FROM generate_series(2,51) AS s CROSS JOIN generate_series(0,199) AS i
        """)
        db.exec_driver_sql("ANALYZE koinon_content_feed_resolutions")

        def plan(where):
            return "\n".join(
                db.exec_driver_sql(
                    "EXPLAIN (ANALYZE, BUFFERS) SELECT page_id "
                    "FROM koinon_content_feed_resolutions WHERE tenant_id='retained' "
                    "AND mapping_id='mapping' AND " + where
                ).scalars()
            )

        pending = plan("state='pending' AND epoch=1 AND cycle=1 ORDER BY sequence,ordinal LIMIT 100")
        blocked = plan(
            "state IN ('pending','expansion_required') AND blocks_publication "
            "AND affects_descendants AND item_id='remote-file' LIMIT 1"
        )
        assert "Index" in pending and "Seq Scan" not in pending, pending
        assert "Index" in blocked and "Seq Scan" not in blocked, blocked


async def test_failed_checkpoint_update_rolls_back_page_work_and_tenant_reservation(feed, source_database):
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    from koinon.integrations.content_sources.feed_repository import FeedRepository

    sessions, scope = feed
    async with sessions.begin() as db:
        saved = await FeedRepository(db).snapshot(scope)
    engine = source_database[2]
    with engine.begin() as db:
        db.exec_driver_sql("""CREATE FUNCTION reject_checkpoint() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN IF NEW.sequence>OLD.sequence THEN
                RAISE EXCEPTION 'checkpoint write interrupted' USING ERRCODE='23514';
            END IF; RETURN NEW; END $$""")
        db.exec_driver_sql("""CREATE TRIGGER interrupt_checkpoint BEFORE UPDATE ON koinon_content_feed_states
            FOR EACH ROW EXECUTE FUNCTION reject_checkpoint()""")
    with pytest.raises(IntegrityError, match="checkpoint write interrupted"):
        async with sessions.begin() as db:
            await FeedRepository(db).append(
                saved, page([("remote-file", "deleted")], terminal=True), "first-run"
            )
    async with sessions.begin() as db:
        assert (await FeedRepository(db).snapshot(scope)) == saved
        unchanged = (
            await db.execute(
                text("""
            SELECT (SELECT count(*) FROM koinon_content_feed_pages),
                   (SELECT count(*) FROM koinon_content_feed_resolutions),
                   (SELECT unresolved FROM koinon_content_feed_usage WHERE tenant_id='retained'),
                   (SELECT generation FROM koinon_content_objects WHERE id='origin')
        """)
            )
        ).one()
        assert unchanged == (0, 0, 0, 1)


async def test_receipt_identity_binds_run_mapping_and_remains_immutable(feed, source_database):
    import psycopg
    from psycopg.errors import CheckViolation
    from pyfly.kernel import ConflictException
    from test_sync_schema_postgres import clone_mapping, job_and_run, policy

    from koinon.integrations.content_sources.feed_repository import FeedRepository

    sessions, scope = feed
    uri = source_database[0].render_as_string(hide_password=False)
    with psycopg.connect(uri) as admin:
        clone_mapping(admin, "other-mapping")
        policy(admin, "other-mapping", ancestry=["child"])
        job_and_run(admin, "unrelated-run", mapping="other-mapping")
    async with sessions.begin() as db:
        start = await FeedRepository(db).snapshot(scope)
    with pytest.raises(ConflictException):
        async with sessions.begin() as db:
            await FeedRepository(db).append(start, page([], terminal=True), "unrelated-run")
    async with sessions.begin() as db:
        receipt = await FeedRepository(db).append(start, page([], terminal=True), "first-run")
    with psycopg.connect(uri) as admin:
        with pytest.raises(CheckViolation), admin.transaction():
            admin.execute("UPDATE koinon_content_feed_pages SET raw_count=0 WHERE id=%s", (receipt.id,))
        assert admin.execute("SELECT id,raw_count FROM koinon_content_feed_pages").fetchall() == [
            (receipt.id, 0)
        ]


async def test_resolver_rechecks_live_object_generation_before_admission(feed, source_database):
    from pyfly.kernel import ConflictException

    from koinon.integrations.content_sources.feed_repository import FeedRepository

    sessions, scope = feed
    async with sessions.begin() as db:
        repo = FeedRepository(db)
        await repo.append(
            await repo.snapshot(scope), page([("remote-file", "upsert")], terminal=True), "first-run"
        )
        (row,) = (await repo.pending(scope)).items
    async with sessions.begin() as db:
        await FeedRepository(db).lock_resolution(scope, row)
    with source_database[2].begin() as db:
        db.exec_driver_sql("UPDATE koinon_content_objects SET generation=generation+1 WHERE id='origin'")
    with pytest.raises(ConflictException):
        async with sessions.begin() as db:
            await FeedRepository(db).lock_resolution(scope, row)


async def test_folder_binding_fences_descendant_reads_without_an_object_row(feed, source_database):
    from koinon.integrations.content_sources.feed_repository import FeedRepository

    sessions, scope = feed
    with source_database[2].begin() as admin:
        admin.exec_driver_sql("""INSERT INTO koinon_content_folder_bindings VALUES(
            'retained','mapping','remote-folder','folder','remote-root','project','["remote-root"]',1,now())""")
    async with sessions.begin() as db:
        repo = FeedRepository(db)
        await repo.append(
            await repo.snapshot(scope), page([("remote-folder", "deleted")], terminal=True), "first-run"
        )
        (folder,) = (await repo.pending(scope)).items
        assert folder.known_object_id is None and folder.known_folder
        assert await repo.blocked(scope, "child-origin", ("remote-folder",), reading=True)
        assert not await repo.blocked(scope, "unrelated-origin", ("unrelated-folder",), reading=True)


async def test_resumed_inventory_keeps_generation_of_first_run(feed, source_database):
    from koinon.integrations.content_sources.feed_repository import FeedRepository

    sessions, scope = feed
    async with sessions.begin() as db:
        repo = FeedRepository(db)
        start = await repo.snapshot(scope)
        assert await repo.generation_for(start, "first-run") == 1
    with source_database[2].begin() as admin:
        admin.exec_driver_sql(
            "UPDATE koinon_content_sync_runs SET status='succeeded',finished_at=now() WHERE id='first-run'"
        )
        admin.exec_driver_sql("""
            INSERT INTO lattice_jobs SELECT (jsonb_populate_record(j,
              '{"id":"job-successor","idempotency_key":"successor"}')).*
              FROM lattice_jobs j WHERE j.id='job-first-run'
        """)
        admin.exec_driver_sql("""
            INSERT INTO koinon_content_sync_runs SELECT (jsonb_populate_record(r,
                '{"id":"successor","operation_id":"successor","scan_generation":2,
                  "job_id":"job-successor","status":"queued","telemetry_revision":0,"finished_at":null}')).*
              FROM koinon_content_sync_runs r WHERE r.id='first-run'
        """)
    async with sessions.begin() as db:
        repo = FeedRepository(db)
        resumed = await repo.snapshot(scope)
        assert await repo.generation_for(resumed, "successor") == 1
        await repo.append(resumed, page([], terminal=True), "successor")
        await repo.close_cycle(await repo.snapshot(scope))


def test_recovery_indexes_resume_online_and_bound_sparse_membership_lookups(source_database):
    import psycopg
    from psycopg import sql
    from sqlalchemy import event
    from sqlalchemy.dialects.postgresql.asyncpg import dialect
    from test_source_migration_postgres import load
    from test_sync_schema_postgres import seed_operational_mapping

    from koinon.integrations.content_sources import feed_repository

    target, role, engine = source_database
    uri = target.render_as_string(hide_password=False)
    upgrade_sources(engine, "koinon_0099_folder_heartbeat")
    with psycopg.connect(uri) as db:
        seed_operational_mapping(db)
        db.execute("""INSERT INTO koinon_content_objects
            (id,tenant_id,mapping_id,item_id,generation,mapping_revision,state,updated_at,
             remote_ancestry_json,last_complete_scan_generation)
            SELECT 'scale-'||lpad(i::text,6,'0'),'retained','mapping','scale-'||i,1,1,'imported',now(),
                 CASE WHEN i=9999 THEN '["needle"]' ELSE '["root"]' END::json,1
            FROM generate_series(1,10000) i""")
        load("deploy/provision_roles.py").grant_table(db, "koinon_content_objects", role)
        db.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(role)))
        db.execute("ANALYZE koinon_content_objects")
        acl_before = db.execute(
            "SELECT relacl::text FROM pg_class WHERE oid='koinon_content_objects'::regclass"
        ).fetchone()

    def interrupt(connection, cursor, statement, *args):
        if statement.startswith("CREATE INDEX CONCURRENTLY") and "ix_content_object_ancestry" in statement:
            raise RuntimeError("interrupt before building ancestry index")

    event.listen(engine, "before_cursor_execute", interrupt)
    try:
        with pytest.raises(RuntimeError, match="interrupt before building ancestry index"):
            upgrade_sources(engine)
    finally:
        event.remove(engine, "before_cursor_execute", interrupt)
    with psycopg.connect(uri, autocommit=True) as db:
        membership = db.execute("SELECT 'ix_content_object_scan_generation'::regclass::oid").fetchone()
        # A canceled concurrent build leaves an invalid catalog entry. A failed unique
        # build creates that PostgreSQL state without race-sensitive cancellation timing.
        with pytest.raises(psycopg.errors.UniqueViolation):
            db.execute(
                "CREATE UNIQUE INDEX CONCURRENTLY ix_content_object_ancestry ON koinon_content_objects(state)"
            )
        assert db.execute(
            "SELECT indisvalid FROM pg_index WHERE indexrelid='ix_content_object_ancestry'::regclass"
        ).fetchone() == (False,)
    upgrade_sources(engine)
    with psycopg.connect(uri) as db:
        assert (
            db.execute("SELECT 'ix_content_object_scan_generation'::regclass::oid").fetchone() == membership
        )
        assert db.execute(
            "SELECT count(*) FROM pg_index WHERE indisvalid AND indisready AND indexrelid IN "
            "('ix_content_object_scan_generation'::regclass, 'ix_content_object_ancestry'::regclass)"
        ).fetchone() == (2,)
        assert (
            db.execute(
                "SELECT relacl::text FROM pg_class WHERE oid='koinon_content_objects'::regclass"
            ).fetchone()
            == acl_before
        )
        assert db.execute("SELECT count(*) FROM koinon_content_objects").fetchone() == (10000,)
        db.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
        db.execute("SET LOCAL plan_cache_mode = force_generic_plan")
        bounds = feed_repository._STALE_MEMBERSHIP.compile(dialect=dialect())
        assert bounds.positiontup == ["tenant", "mapping", "generation"]
        db.execute("PREPARE stale_member(text,text,int) AS " + str(bounds))
        db.execute("""PREPARE descendants(text,text,text,jsonb) AS SELECT id FROM koinon_content_objects
            WHERE tenant_id=$1 AND mapping_id=$2 AND id > $3
            AND remote_ancestry_json::jsonb @> $4 ORDER BY id LIMIT 101""")
        for statement, index in (
            ("EXECUTE stale_member('retained','mapping',1)", "ix_content_object_scan_generation"),
            (
                """EXECUTE descendants('retained','mapping','scale-000000','["needle"]')""",
                "ix_content_object_ancestry",
            ),
        ):
            plan = "\n".join(row[0] for row in db.execute("EXPLAIN (ANALYZE, BUFFERS) " + statement))
            assert index in plan and "Seq Scan" not in plan, plan
        db.execute(
            "UPDATE koinon_content_objects SET last_complete_scan_generation=2 WHERE id='scale-009999'"
        )
        assert db.execute("EXECUTE stale_member('retained','mapping',1)").fetchone() == (True,)
        assert db.execute(
            """EXECUTE descendants('retained','mapping','scale-000000','["needle"]')"""
        ).fetchall() == [("scale-009999",)]
