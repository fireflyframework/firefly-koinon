# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL admission when tenants compete for a shared pool of workers."""

from datetime import timedelta

import pytest
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.transaction import infrastructure_unit
from sqlalchemy import insert, text
from test_bulk_native import bulk as bulk
from test_bulk_pinned_postgres import bulk_schema_migrated as bulk_schema_migrated
from test_bulk_pinned_postgres import bulk_url as bulk_url

from koinon.catalog.entities import CatalogEntry, Tenant
from koinon.jobs.entities import Job
from koinon.knowledge.bulk.dtos import FileBatchCreate
from koinon.knowledge.bulk.entities import BulkBatch, BulkItem, BulkQuota, now
from koinon.knowledge.bulk.repositories import BulkRepository
from koinon.knowledge.bulk_queries.entities import QueryBatch, QueryBatchItem
from koinon.knowledge.bulk_queries.repositories import QueryBatchRepository

pytestmark = pytest.mark.integration


async def enqueue(session, mode, counts, *, capped=0, delayed=0, query_policy=None):
    clock = now()
    tenants = [f"tenant-{i:03}" for i in range(len(counts))]
    await session.execute(insert(Tenant), [dict(id=t, name=t) for t in tenants])
    batches, items, jobs, entries = [], [], [], []
    for i, (t, count) in enumerate(zip(tenants, counts, strict=True)):
        entries.append(dict(id=t, tenant_id=t, kind="workspace", name=t, created_by="scheduler-test"))
        batch = dict(
            id=t,
            tenant_id=t,
            subject="editor",
            workspace_id=t,
            key_hash=t,
            request_hash=t,
            request_json={},
            expires_at=clock + timedelta(days=1),
        )
        if mode == "intake":
            batch.update(project_id=t, parent_id=t, total_bytes=count, submitted=True)
        batches.append(batch)
        manifest_items = []
        for ordinal in range(count):
            job = f"{t}-{ordinal:02}"
            common = dict(
                id=job,
                tenant_id=t,
                resource_id=t,
                kind="knowledge.bulk." + mode,
                idempotency_key=job,
                payload_hash=job,
                available_at=clock + timedelta(hours=1) if i < delayed else clock,
                created_at=clock,
            )
            jobs.append(common)
            item = dict(id=job, batch_id=t, ordinal=ordinal, client_item_id=job, job_id=job, status="queued")
            if mode == "intake":
                for suffix in ("source", "asset"):
                    entries.append(
                        dict(id=job + suffix, tenant_id=t, kind=suffix, name=job, created_by="scheduler-test")
                    )
                manifest_item = dict(
                    client_item_id=job,
                    filename="a.pdf",
                    mode="document",
                    size_bytes=1,
                    sha256="a" * 64,
                )
                manifest_items.append(manifest_item)
                item.update(source_id=job + "source", asset_id=job + "asset", **manifest_item)
            else:
                item.update(
                    dataset_id=t,
                    question="What changed?",
                    native_workspace_id=t,
                    native_dataset_id=t,
                    connection_json={},
                    policy_json=query_policy(t) if query_policy is not None else {},
                )
            items.append(item)
        if mode == "intake":
            batch["request_json"] = FileBatchCreate.model_validate(
                {"destination": {"workspace_id": t, "project_id": t, "parent_id": t}, "items": manifest_items}
            ).model_dump(mode="json")
        if i < capped:
            jobs.append(
                dict(
                    id=t + "-active",
                    tenant_id=t,
                    resource_id=t,
                    kind="knowledge.bulk." + ("query" if mode == "intake" else "intake"),
                    idempotency_key=t + "-active",
                    payload_hash=t,
                    status="running",
                    worker_id="existing",
                    lease_until=clock + timedelta(hours=1),
                )
            )
    await session.execute(insert(CatalogEntry), entries)
    if mode == "intake":
        await session.execute(
            insert(BulkQuota),
            [
                dict(id="tenant:" + batch["tenant_id"], reserved_bytes=batch["total_bytes"])
                for batch in batches
            ],
        )
    await session.execute(insert(BulkBatch if mode == "intake" else QueryBatch), batches)
    await session.execute(insert(Job), jobs)
    await session.execute(insert(BulkItem if mode == "intake" else QueryBatchItem), items)
    if mode == "intake":
        for batch in batches:
            await session.execute(
                text("SELECT intake_capacity.charge_batch(:tenant_id, :id)"),
                {"tenant_id": batch["tenant_id"], "id": batch["id"]},
            )


async def claim(mode, files, global_limit, tenant_limit):
    if mode == "intake":
        return await files.claim("worker", 60, global_limit, tenant_limit)
    return await QueryBatchRepository().claim("worker", 60, global_limit, tenant_limit, files)


async def test_admission_replay_keeps_one_retained_charge(bulk):
    from test_bulk_native import request

    manifest = request(bulk.target)
    batch = await bulk.service.create("issuer|editor", "north", manifest, "admit-once")
    replay = await bulk.service.create("issuer|editor", "north", manifest, "admit-once")
    assert replay.id == batch.id
    database = bulk.context.get_bean(DataSourceRegistry).primary
    async with infrastructure_unit(database) as session:
        usage = (
            await session.execute(
                text(
                    "SELECT charged_batches, retained_items, reserved_bytes "
                    "FROM intake_capacity.inspect_usage('north')"
                )
            )
        ).one()
    assert tuple(usage) == (1, 1, manifest.items[0].size_bytes)


@pytest.mark.parametrize("mode", ["intake", "query"])
async def test_claim_finds_eligible_tenant_after_one_hundred_at_their_limit(bulk, mode):
    records = bulk.context.get_bean(BulkRepository)
    database = bulk.context.get_bean(DataSourceRegistry).get("primary")
    async with infrastructure_unit(database):
        await enqueue(records._require_session(), mode, [1] * 101, capped=100)
    async with infrastructure_unit(database):
        chosen = await claim(mode, records, 101, 1)
        assert chosen is not None and chosen[0].tenant_id == "tenant-100"


@pytest.mark.parametrize("mode", ["intake", "query"])
async def test_claim_skips_future_only_tenants_in_bounded_database_calls(bulk, mode):
    from sqlalchemy import event

    records = bulk.context.get_bean(BulkRepository)
    database = bulk.context.get_bean(DataSourceRegistry).primary
    async with infrastructure_unit(database) as session:
        await enqueue(session, mode, [1] * 101, delayed=100)

    async with infrastructure_unit(database) as session:
        connection = (await session.connection()).sync_connection
        calls = 0

        def count(*_):
            nonlocal calls
            calls += 1

        event.listen(connection, "before_cursor_execute", count)
        try:
            chosen = await claim(mode, records, 8, 2)
            assert chosen is not None and chosen[0].tenant_id == "tenant-100"
            assert calls < 25
            calls = 0
            assert await claim(mode, records, 8, 2) is None
            assert calls < 25
        finally:
            event.remove(connection, "before_cursor_execute", count)


@pytest.mark.parametrize("mode", ["intake", "query"])
async def test_busy_tenant_yields_the_next_turn_to_a_small_tenant(bulk, mode):
    records = bulk.context.get_bean(BulkRepository)
    database = bulk.context.get_bean(DataSourceRegistry).get("primary")
    async with infrastructure_unit(database):
        await enqueue(records._require_session(), mode, [5, 1])
    seen = []
    for _ in range(3):
        async with infrastructure_unit(database):
            chosen = await claim(mode, records, 1, 1)
            assert chosen is not None
            job = chosen[0]
            seen.append(job.id)
            job.status = "succeeded"
            job.lease_until = None
    assert seen == ["tenant-000-00", "tenant-001-00", "tenant-000-01"]


@pytest.mark.parametrize("mode", ["intake", "query"])
async def test_claim_skips_locked_tenants_and_visits_them_after_unlock(bulk, bulk_url, mode):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import create_async_engine

    records = bulk.context.get_bean(BulkRepository)
    database = bulk.context.get_bean(DataSourceRegistry).get("primary")
    async with infrastructure_unit(database):
        await enqueue(records._require_session(), mode, [1] * 101)
    engine = create_async_engine(bulk_url)
    try:
        async with engine.begin() as other:
            await other.execute(select(Tenant.id).where(Tenant.id < "tenant-100").with_for_update())
            async with infrastructure_unit(database):
                chosen = await claim(mode, records, 8, 2)
                assert chosen is not None and chosen[0].tenant_id == "tenant-100"
        async with infrastructure_unit(database):
            chosen = await claim(mode, records, 8, 2)
            assert chosen is not None and chosen[0].tenant_id == "tenant-000"
    finally:
        await engine.dispose()


@pytest.mark.parametrize("bulk_url", ["koinon_0086_credential_presence"], indirect=True)
async def test_upgrade_recovers_interrupted_index_build_and_preserves_live_quotas(bulk, bulk_url):
    from pathlib import Path

    import psycopg
    from alembic import command
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url
    from test_bulk_pinned_postgres import load

    url = make_url(bulk_url)
    records = bulk.context.get_bean(BulkRepository)
    async with infrastructure_unit(bulk.context.get_bean(DataSourceRegistry).get("primary")):
        # Two queued jobs for one tenant make the interrupted unique index build fail.
        await enqueue(records._require_session(), "query", [2])

    with psycopg.connect(
        url.set(drivername="postgresql").render_as_string(hide_password=False), autocommit=True
    ) as database:
        database.execute(
            "INSERT INTO koinon_bulk_quotas(id,reserved_bytes,active_uploads) VALUES ('tenant:existing',17,2)"
        )
        with pytest.raises(psycopg.errors.UniqueViolation):
            database.execute(
                "CREATE UNIQUE INDEX CONCURRENTLY ix_jobs_queued_tenant_head ON lattice_jobs(tenant_id)"
            )
        assert database.execute(
            "SELECT indisvalid FROM pg_index WHERE indexrelid='ix_jobs_queued_tenant_head'::regclass"
        ).fetchone() == (False,)
        root = Path(__file__).resolve().parents[4]
        migrate = load(root / "deploy/migrate.py", "fair_bulk_migrate")
        engine = create_engine(url.set(drivername="postgresql+psycopg"))
        try:
            with engine.connect() as connection:
                config = migrate.history_config(
                    "native", root / "deploy/migrations/native_versions", connection
                )
                command.upgrade(config, "koinon_0087_worker_fairness")
                connection.commit()
        finally:
            engine.dispose()
        assert database.execute(
            "SELECT indisvalid,indisunique FROM pg_index "
            "WHERE indexrelid='ix_jobs_queued_tenant_head'::regclass"
        ).fetchone() == (True, False)
        assert database.execute(
            "SELECT reserved_bytes,active_uploads,last_intake_tenant,last_query_tenant "
            "FROM koinon_bulk_quotas WHERE id='tenant:existing'"
        ).fetchone() == (17, 2, None, None)
        with pytest.raises(psycopg.errors.RaiseException, match="Immutable bulk identity"):
            database.execute("UPDATE koinon_bulk_quotas SET reserved_bytes=0 WHERE id='tenant:existing'")
        with pytest.raises(psycopg.errors.RaiseException, match="Immutable bulk identity"):
            database.execute(
                "UPDATE koinon_bulk_quotas SET last_query_tenant='other' WHERE id='tenant:existing'"
            )


@pytest.mark.parametrize("mode", ["intake", "query"])
@pytest.mark.parametrize("locked", ["batch", "item"])
async def test_contended_manifest_does_not_block_another_tenants_claim(bulk, bulk_url, mode, locked):
    from sqlalchemy import select, text
    from sqlalchemy.ext.asyncio import create_async_engine

    records = bulk.context.get_bean(BulkRepository)
    database = bulk.context.get_bean(DataSourceRegistry).get("primary")
    async with infrastructure_unit(database):
        await enqueue(records._require_session(), mode, [1, 1])
    engine = create_async_engine(bulk_url)
    try:
        batch, item = (BulkBatch, BulkItem) if mode == "intake" else (QueryBatch, QueryBatchItem)
        table, identifier = (batch, "tenant-000") if locked == "batch" else (item, "tenant-000-00")
        async with engine.begin() as writer:
            await writer.execute(select(table.id).where(table.id == identifier).with_for_update())
            async with infrastructure_unit(database):
                await records._require_session().execute(text("SET LOCAL lock_timeout='300ms'"))
                chosen = await claim(mode, records, 8, 2)
                assert chosen is not None and chosen[0].tenant_id == "tenant-001"
        async with infrastructure_unit(database):
            chosen = await claim(mode, records, 8, 2)
            assert chosen is not None and chosen[0].tenant_id == "tenant-000"
    finally:
        await engine.dispose()


async def test_claim_plan_seeks_past_idle_organizations_and_a_large_backlog(bulk):
    from sqlalchemy import event, text

    records = bulk.context.get_bean(BulkRepository)
    database = bulk.context.get_bean(DataSourceRegistry).get("primary")
    async with infrastructure_unit(database):
        session = records._require_session()
        await enqueue(session, "intake", [1])
        # Copy the installed table definitions and indexes. The other cases exercise
        # the original tables and constraints; this isolates the selector's work.
        for table in ("lattice_tenants", "lattice_jobs", "koinon_bulk_batches", "koinon_bulk_items"):
            await session.execute(
                text(f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING ALL) ON COMMIT DROP")
            )
        await session.execute(
            text("INSERT INTO pg_temp.lattice_tenants SELECT * FROM public.lattice_tenants")
        )
        await session.execute(
            text("""
            INSERT INTO pg_temp.lattice_tenants(id,name,created_at)
            SELECT 'idle-'||n, 'idle', now() FROM generate_series(1,100000) n
        """)
        )
        templates = (
            ("koinon_bulk_batches", 1000, "'id','batch-'||n,'key_hash','batch-'||n"),
            ("lattice_jobs", 100000, "'id',lpad(n::text,32,'0'),'idempotency_key',n::text"),
            (
                "koinon_bulk_items",
                100000,
                "'id',lpad(n::text,32,'0'),'job_id',lpad(n::text,32,'0'),'batch_id','batch-'||((n-1)/100+1),"
                "'ordinal',(n-1)%100,'client_item_id',n::text,'source_id','s'||n,'asset_id','a'||n",
            ),
        )
        for table, count, fields in templates:
            await session.execute(
                text(f"""
                INSERT INTO pg_temp.{table}
                SELECT generated.*
                FROM (SELECT to_jsonb(original) AS document FROM public.{table} original LIMIT 1) seed
                CROSS JOIN generate_series(1,:count) n
                CROSS JOIN LATERAL jsonb_populate_record(
                    NULL::pg_temp.{table}, seed.document || jsonb_build_object({fields})
                ) generated
            """),
                {"count": count},
            )
        for table in ("lattice_tenants", "lattice_jobs", "koinon_bulk_batches", "koinon_bulk_items"):
            await session.execute(text(f"ANALYZE pg_temp.{table}"))

        statements = []

        def capture(_conn, _cursor, sql, params, _context, _many):
            if sql.startswith("SELECT") and all(
                table in sql for table in ("lattice_jobs", "koinon_bulk_batches", "koinon_bulk_items")
            ):
                statements.append((sql, params))

        connection = await session.connection()
        event.listen(connection.sync_connection, "before_cursor_execute", capture)
        try:
            selected = await records.claim("worker", 60, 8, 2)
        finally:
            event.remove(connection.sync_connection, "before_cursor_execute", capture)
        assert selected is not None and selected[0].tenant_id == "tenant-000"
        assert statements
        driver = (await connection.get_raw_connection()).driver_connection
        for sql, params in statements:
            (plan,) = await driver.fetchval("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, *params)
            root = plan["Plan"]
            assert root["Temp Written Blocks"] == 0, plan
            pending = [root]
            while pending:
                node = pending.pop()
                rows = node["Actual Rows"] + node.get("Rows Removed by Filter", 0)
                assert rows * node["Actual Loops"] < 1000, plan
                pending.extend(node.get("Plans", []))
