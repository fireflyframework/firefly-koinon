# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Run Structured retention through the deployed PostgreSQL writer policy."""

import asyncio
from pathlib import Path
from runpy import run_path
from uuid import uuid4

import psycopg
import pytest
from flyquery.config import FlyquerySettings
from flyquery.core.eda.ingest_publisher import IngestPublisher
from flyquery.core.services.datasets.dataset_repository import DatasetRepository
from flyquery.core.services.ingest_jobs.ingest_job_repository import IngestJobRepository
from flyquery.core.services.ops.audit_event_repository import AuditEventRepository
from flyquery.core.services.ops.cost_event_repository import CostEventRepository
from flyquery.core.services.retention.retention_worker import RetentionWorker
from flyquery.core.services.workspaces.workspace_repository import WorkspaceAdminRepository
from flyquery.data import TenantGucCustomizer
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.relational.sqlalchemy import SqlAlchemyTransactionManager
from pyfly.data.transaction.registry import TransactionManagerRegistry, bind_registry

ROOT = Path(__file__).resolve().parents[3]


async def restore_while_worker_waits(worker, accounts, db, owner):
    dataset, workspace = db.execute(
        "SELECT id,workspace_id FROM flyquery_datasets WHERE tenant_id='one' AND name='recent'"
    ).fetchone()
    runtime = accounts["KOINON_STRUCTURED_DATABASE_URL"].set(drivername="postgresql")
    with psycopg.connect(runtime.render_as_string(hide_password=False), autocommit=True) as writer:

        def claim_for_change():
            writer.execute(
                "SELECT set_config('app.tenant_id','one',true), set_config('app.workspace_id',%s,true)",
                (str(workspace),),
            )
            writer.execute("SELECT public.flyquery_claim_dataset_writes('one',%s,%s)", (workspace, [dataset]))

        with writer.transaction():
            claim_for_change()
            writer.execute(
                "UPDATE flyquery_datasets SET updated_at=now()-interval '10 days' WHERE id=%s", (dataset,)
            )
        async with (
            await psycopg.AsyncConnection.connect(
                owner.render_as_string(hide_password=False), autocommit=True
            ) as observer,
            asyncio.TaskGroup() as tasks,
        ):
            with writer.transaction():
                claim_for_change()
                writer.execute("UPDATE flyquery_datasets SET status='ACTIVE' WHERE id=%s", (dataset,))
                sweeping = tasks.create_task(worker.run_once())
                async with asyncio.timeout(5):
                    while True:
                        blocked = await observer.execute(
                            "SELECT EXISTS(SELECT FROM pg_stat_activity WHERE datname=current_database() "
                            "AND %s=ANY(pg_blocking_pids(pid)))",
                            (writer.info.backend_pid,),
                        )
                        if (await blocked.fetchone())[0]:
                            break
            assert (await sweeping)["datasets_purged"] == 0
    assert db.execute("SELECT status FROM flyquery_datasets WHERE id=%s", (dataset,)).fetchone() == (
        "ACTIVE",
    )


@pytest.mark.integration
async def test_sweep_claims_only_eligible_tombstones_in_each_workspace(tmp_path, monkeypatch, caplog):
    monkeypatch.syspath_prepend(str(ROOT / "backend/tests/integrations/content_sources"))
    from test_source_migration_postgres import process_role_urls

    owned = run_path(str(ROOT / "backend/tests/private_postgres_socket.py"))["owned_bulk_database"]
    with owned("structured_retention_") as target:
        owner = target.set(drivername="postgresql")
        with (
            process_role_urls(owner, tmp_path, monkeypatch) as accounts,
            psycopg.connect(owner.render_as_string(hide_password=False), autocommit=True) as db,
        ):
            for tenant, count in (("one", 201), ("two", 1), ("empty", 0)):
                workspace = uuid4()
                db.execute(
                    "INSERT INTO flyquery_workspaces(id,tenant_id,slug,name) VALUES(%s,%s,'main','Main')",
                    (workspace, tenant),
                )
                db.execute(
                    """INSERT INTO flyquery_datasets(id,tenant_id,workspace_id,name,status,updated_at)
                    SELECT gen_random_uuid(),%s,%s,'expired-'||i,'PURGING',now()-interval '10 days'
                    FROM generate_series(1,%s) i""",
                    (tenant, workspace, count),
                )
                db.execute(
                    """INSERT INTO flyquery_datasets(id,tenant_id,workspace_id,name,status,updated_at)
                    VALUES(gen_random_uuid(),%s,%s,'active','ACTIVE',now()-interval '10 days'),
                          (gen_random_uuid(),%s,%s,'recent','PURGING',now())""",
                    (tenant, workspace, tenant, workspace),
                )
            db.execute("""INSERT INTO flyquery_tables
                (id,tenant_id,workspace_id,dataset_id,name,qualified_name)
                SELECT gen_random_uuid(),tenant_id,workspace_id,id,'Sheet','Sheet' FROM flyquery_datasets
                WHERE name='expired-1'""")
            db.execute("SELECT structured_revision.enforce_writers(true)")
            sources = DataSourceRegistry()
            sessions = TransactionManagerRegistry()
            try:
                runtime = sources.register("structured", accounts["KOINON_STRUCTURED_DATABASE_URL"])
                audit = sources.register("structured-admin", accounts["KOINON_STRUCTURED_ADMIN_DATABASE_URL"])
                sources.add_customizer(TenantGucCustomizer(runtime.name), datasource=runtime.name)
                for source in (runtime, audit):
                    sessions.register(SqlAlchemyTransactionManager(source))
                factory = runtime.sessionmaker
                worker = RetentionWorker(
                    IngestJobRepository(factory),
                    AuditEventRepository(factory),
                    CostEventRepository(factory),
                    DatasetRepository(factory),
                    IngestPublisher(None),
                    FlyquerySettings(
                        dataset_purge_tombstone_days=3,
                        processing_lease_s=0,
                        orphan_queued_grace_s=0,
                        retention_ingest_events_days=0,
                        retention_audit_events_days=0,
                        retention_cost_events_days=0,
                    ),
                    WorkspaceAdminRepository(audit.sessionmaker),
                )
                with bind_registry(sessions):
                    counts = [(await worker.run_once())["datasets_purged"] for _ in range(3)]
                    await restore_while_worker_waits(worker, accounts, db, owner)
                assert counts == [201, 1, 0]
                assert "retention_sweep_step_failed" not in caplog.text
                assert db.execute("SELECT count(*) FROM flyquery_tables").fetchone() == (0,)
                assert db.execute(
                    """SELECT tenant_id,name FROM flyquery_datasets ORDER BY tenant_id,name"""
                ).fetchall() == [
                    (tenant, name) for tenant in ("empty", "one", "two") for name in ("active", "recent")
                ]
            finally:
                await sources.close()
