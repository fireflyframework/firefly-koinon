# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
import os
from uuid import UUID, uuid4

import psycopg
import pyarrow as pa
import pyarrow.parquet as parquet
import pytest
from sqlalchemy.engine import make_url

from tests.web.http_fixtures import ISSUER, bearer
from tests.web.http_fixtures import client as client

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def structured_application(monkeypatch):
    import koinon.app

    original = koinon.app.create_application

    def create(config):
        config["koinon"]["knowledge"] = {"enabled": True}
        for name in ("structured", "structured_admin"):
            key = "KOINON_" + name.upper() + "_DATABASE_URL"
            config["pyfly"]["data"]["relational"]["datasources"][name]["url"] = (
                make_url(os.environ[key])
                .set(drivername="postgresql+asyncpg")
                .render_as_string(hide_password=False)
            )
        return original(config)

    monkeypatch.setattr(koinon.app, "create_application", create)


def owner():
    return psycopg.connect(
        make_url(os.environ["KOINON_MIGRATION_DATABASE_URL"])
        .set(drivername="postgresql")
        .render_as_string(hide_password=False)
    )


def seed_dataset(client, tmp_path):
    from pathlib import Path

    from flyquery.config import FlyquerySettings
    from flyquery.core.services.storage.object_store_factory import storage_base

    from koinon.knowledge.service import KnowledgeFacade

    workspace, dataset, table, snapshot = UUID(client.workspace_id), uuid4(), uuid4(), uuid4()
    key = "shipments.parquet"
    context = client.native_app.state.context
    settings = context.get_bean(FlyquerySettings)
    base = Path(storage_base(settings))
    assert base.is_relative_to(tmp_path)
    parquet.write_table(pa.table({"units": [43, 29]}), base / key)
    with owner() as db:
        db.execute(
            "INSERT INTO flyquery_workspaces(id,tenant_id,slug,name) VALUES(%s,'north',%s,'Research')",
            (workspace, str(workspace)),
        )
        db.execute(
            "INSERT INTO flyquery_datasets(id,tenant_id,workspace_id,name) VALUES(%s,'north',%s,'Sales')",
            (dataset, workspace),
        )
        db.execute(
            "INSERT INTO"
            " flyquery_tables(id,tenant_id,workspace_id,dataset_id,name,qualified_name,current_snapshot_id) "
            "VALUES(%s,'north',%s,%s,'shipments','sales.shipments',%s)",
            (table, workspace, dataset, snapshot),
        )
        db.execute(
            "INSERT INTO"
            " flyquery_schema_snapshots(id,tenant_id,workspace_id,dataset_id,table_id,snapshot_hash,"
            "n_columns,status,triggered_by,created_by,parquet_object_key) VALUES(%s,'north',%s,%s,%s,%s,1,"
            "'READY','USER','seed',%s)",
            (snapshot, workspace, dataset, table, "a" * 64, key),
        )

        for kind, name in [("TABLE", "shipments"), ("COLUMN", "shipments.units")]:
            db.execute(
                "INSERT INTO flyquery_schema_objects(tenant_id,workspace_id,table_id,snapshot_id,kind,"
                "qualified_name,source_hash) VALUES('north',%s,%s,%s,%s,%s,%s)",
                (workspace, table, snapshot, kind, name, "b" * 64),
            )

    async def catalog():
        facade = context.get_bean(KnowledgeFacade)
        actor = ISSUER + "|admin"
        parent = await facade.catalog.get(actor, "north", client.workspace_id)
        await facade._bind(actor, "north", parent, "structured", workspace, workspace)
        for kind in ("project", "collection", "source", "dataset"):
            parent = await facade.catalog.create(actor, "north", kind=kind, name=kind, parent_id=parent.id)
        await facade._bind(actor, "north", parent, "structured", dataset, workspace)
        return parent.id

    return client.portal.call(catalog), table, snapshot


@pytest.mark.parametrize("client", [{"database": "postgresql", "role": "api"}], indirect=True)
def test_primary_direct_query_requires_audited_workspace_opt_in(client, tmp_path):
    workspace = client.workspace_id
    access = f"/api/v1/tenants/north/workspaces/{workspace}/knowledge/query-access"
    dataset, table, snapshot = seed_dataset(client, tmp_path)
    query = "/api/v1/tenants/north/query"
    body = {"dataset_id": dataset, "sql": "SELECT sum(units) AS total FROM shipments"}
    analyst = bearer("analyst")
    assert "/api/v1/structured/workspaces" not in {
        getattr(route, "path", "") for route in client.native_app.routes
    }
    before = client.post(query, headers=analyst, json=body)
    assert before.status_code == 403 and before.json()["code"] == "direct_sql_forbidden", before.text
    rejected = client.put(access, headers=analyst, json={"expected_revision": 0, "allow_direct_sql": True})
    assert rejected.status_code == 403
    enabled = client.put(access, headers=bearer(), json={"expected_revision": 0, "allow_direct_sql": True})
    assert enabled.status_code == 200 and enabled.json()["revision"] == 1, enabled.text
    retry = client.put(access, headers=bearer(), json={"expected_revision": 0, "allow_direct_sql": True})
    assert retry.json() == enabled.json()
    write = client.post(
        query, headers=analyst, json={"dataset_id": dataset, "sql": "UPDATE shipments SET units=1"}
    )
    assert write.status_code == 400 and write.json()["code"] == "READ_ONLY_SQL_REQUIRED", write.text
    result = client.post(query, headers=analyst, json=body)
    assert result.status_code == 200, result.text
    assert result.json()["preview"] == [{"total": 72}]
    assert result.json()["snapshot_pins"] == {"shipments": str(snapshot)}
    disabled = client.put(access, headers=bearer(), json={"expected_revision": 1, "allow_direct_sql": False})
    assert disabled.status_code == 200 and disabled.json()["revision"] == 2, disabled.text
    stale = client.put(access, headers=bearer(), json={"expected_revision": 0, "allow_direct_sql": True})
    assert stale.status_code == 409 and stale.json()["code"] == "WORKSPACE_QUERY_ACCESS_CHANGED"
    denied = client.post(query, headers=analyst, json=body)
    assert denied.status_code == 403 and denied.json()["code"] == "direct_sql_forbidden"
    with owner() as db:
        assert db.execute(
            "SELECT table_id_snapshot_pins_json FROM flyquery_queries WHERE id=%s",
            (result.json()["query_id"],),
        ).fetchone() == ({str(table): str(snapshot)},)
        assert db.execute(
            "SELECT actor,payload_json->'allow_direct_sql',payload_json->'revision' "
            "FROM flyquery_audit_events WHERE workspace_id=%s AND"
            " event_type='workspace.query_access.updated' "
            "ORDER BY (payload_json->>'revision')::int",
            (workspace,),
        ).fetchall() == [(ISSUER + "|admin", True, 1), (ISSUER + "|admin", False, 2)]


@pytest.mark.parametrize("client", [{"database": "postgresql", "role": "api"}], indirect=True)
def test_policy_revision_change_during_execution_withholds_the_prepared_result(client, tmp_path, monkeypatch):
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from flyquery.core.services.execution.duckdb_executor import DuckDBExecutor

    dataset, _, _ = seed_dataset(client, tmp_path)
    path = f"/api/v1/tenants/north/workspaces/{client.workspace_id}/knowledge/query-access"

    def set_policy(enabled, revision):
        response = client.put(
            path, headers=bearer(), json={"allow_direct_sql": enabled, "expected_revision": revision}
        )
        assert response.status_code == 200, response.text
        return response.json()["revision"]

    assert set_policy(True, 0) == 1
    executed, release = Event(), Event()
    original = DuckDBExecutor.execute

    async def pause_after_execution(self, *args, **kwargs):
        result = await original(self, *args, **kwargs)
        executed.set()
        assert await asyncio.to_thread(release.wait, 10)
        return result

    monkeypatch.setattr(DuckDBExecutor, "execute", pause_after_execution)
    with ThreadPoolExecutor(max_workers=1) as pool:
        query = pool.submit(
            client.post,
            "/api/v1/tenants/north/query",
            headers=bearer("analyst"),
            json={"dataset_id": dataset, "sql": "SELECT sum(units) AS total FROM shipments"},
        )
        try:
            assert executed.wait(10)
            assert set_policy(False, 1) == 2
            assert set_policy(True, 2) == 3
        finally:
            release.set()
        denied = query.result(timeout=15)
    assert denied.status_code == 403 and denied.json()["code"] == "direct_sql_forbidden", denied.text
    assert not list(tmp_path.rglob("results/*.parquet"))
    with owner() as db:
        assert db.execute(
            "SELECT count(*) FROM flyquery_queries WHERE workspace_id=%s", (client.workspace_id,)
        ).fetchone() == (0,)


@pytest.mark.parametrize("client", [{"database": "postgresql", "role": "api"}], indirect=True)
def test_concurrent_opt_in_provisions_one_workspace_and_failed_audit_rolls_back(client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    workspace = client.workspace_id
    path = f"/api/v1/tenants/north/workspaces/{workspace}/knowledge/query-access"
    join = Barrier(2)

    def enable():
        join.wait(timeout=10)
        return client.put(path, headers=bearer(), json={"allow_direct_sql": True, "expected_revision": 0})

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(enable), pool.submit(enable)
        results = [future.result(timeout=20) for future in (first, second)]
    assert [(row.status_code, row.json().get("revision")) for row in results] == [(200, 1), (200, 1)], [
        r.text for r in results
    ]
    with owner() as db:
        assert db.execute(
            "SELECT count(*) FROM flyquery_audit_events WHERE workspace_id=%s AND "
            "event_type='workspace.query_access.updated'",
            (workspace,),
        ).fetchone() == (1,)
        db.execute(
            "ALTER TABLE flyquery_audit_events ADD CONSTRAINT reject_disable_for_test "
            "CHECK (event_type <> 'workspace.query_access.updated' OR"
            " (payload_json->>'allow_direct_sql')::bool)"
        )
    response = client.put(path, headers=bearer(), json={"allow_direct_sql": False, "expected_revision": 1})
    assert response.status_code == 503 and response.json()["code"] == "WORKSPACE_QUERY_ACCESS_UNAVAILABLE", (
        response.text
    )
    with owner() as db:
        assert db.execute(
            "SELECT allow_direct_sql,direct_sql_revision FROM flyquery_workspaces WHERE id=%s", (workspace,)
        ).fetchone() == (True, 1)


@pytest.mark.parametrize("client", [{"database": "postgresql", "role": "api"}], indirect=True)
def test_workspace_administrator_cannot_change_another_or_shared_native_workspace(client):
    from koinon.catalog.entities import Membership
    from koinon.catalog.repositories import MembershipRepository
    from koinon.knowledge.service import KnowledgeFacade

    first = client.workspace_id
    admin = ISSUER + "|admin"

    async def prepare():
        context = client.native_app.state.context
        knowledge = context.get_bean(KnowledgeFacade)
        second = await knowledge.catalog.create(admin, "north", kind="workspace", name="Second")
        await context.get_bean(MembershipRepository).save(
            Membership(
                id=str(uuid4()),
                tenant_id="north",
                subject=ISSUER + "|local-admin",
                workspace_id=first,
                role="admin",
            )
        )
        return second.id

    second = client.portal.call(prepare)

    def path(workspace):
        return f"/api/v1/tenants/north/workspaces/{workspace}/knowledge/query-access"

    actor = bearer("local-admin")
    body = {"allow_direct_sql": True, "expected_revision": 0}
    denied = client.put(path(second), headers=actor, json=body)
    assert denied.status_code == 403, denied.text
    allowed = client.put(path(first), headers=actor, json=body)
    assert allowed.status_code == 200 and allowed.json()["allow_direct_sql"], allowed.text

    async def share_native_binding():
        knowledge = client.native_app.state.context.get_bean(KnowledgeFacade)
        entry = await knowledge.catalog.get(admin, "north", second)
        await knowledge._bind(admin, "north", entry, "structured", first, first)

    client.portal.call(share_native_binding)
    changed = client.put(path(first), headers=actor, json={"allow_direct_sql": False, "expected_revision": 1})
    assert changed.status_code == 403 and changed.json()["code"] == "BINDING_SCOPE_MISMATCH", changed.text
    with owner() as db:
        assert db.execute(
            "SELECT allow_direct_sql,direct_sql_revision FROM flyquery_workspaces WHERE id=%s", (first,)
        ).fetchone() == (True, 1)


@pytest.mark.parametrize("client", [{"database": "postgresql", "role": "api"}], indirect=True)
def test_natural_language_query_executes_with_direct_sql_disabled(client, tmp_path, monkeypatch):
    from contextlib import asynccontextmanager

    from flyquery.config import FlyquerySettings
    from flyquery.core.agents.model_bindings import EmbeddingBinding, ModelBinding
    from flyquery.core.services.retrieval.embedder import deployment_embedding_space
    from pydantic_ai.models.test import TestModel
    from pyfly.agentic.embeddings import BaseEmbedder

    from koinon.knowledge.connections.resolver import PersistedKnowledgeConnectionResolver
    from koinon.knowledge.model_bindings import DomainConnections

    dataset, _, snapshot = seed_dataset(client, tmp_path)
    context = client.native_app.state.context
    settings = context.get_bean(FlyquerySettings)

    class FixedEmbeddings(BaseEmbedder):
        async def _embed_batch(self, texts, **kwargs):
            return [[1.0] + [0.0] * (settings.embedding_native_dim - 1) for _ in texts]

    embedding = EmbeddingBinding(
        FixedEmbeddings(model=settings.embedding_model, dimensions=settings.embedding_native_dim),
        f"{settings.embedding_provider}:{settings.embedding_model}",
        settings.embedding_native_dim,
        settings.embedding_dimensions,
        deployment_embedding_space(settings),
    )
    outputs = {
        "structured.grounding": {
            "path": "SYNTHESIS",
            "tables": [{"table_qualified_name": "shipments", "relevance": 1}],
            "columns": [],
            "confidence": 1,
        },
        "structured.generation": {
            "candidates": [
                {
                    "sql": "SELECT sum(units) AS total FROM shipments",
                    "reasoning": "Sum shipped units",
                    "confidence": 1,
                }
            ]
        },
        "structured.critic": {},
        "structured.explainer": {"summary": "The shipment total is 72.", "chart_hint": "table"},
    }

    @asynccontextmanager
    async def connections(*, roles, **scope):
        assert scope["tenant_id"] == "north" and scope["workspace_id"] == client.workspace_id
        assert scope["subject"] == ISSUER + "|analyst"
        models = {
            role: ModelBinding(TestModel(custom_output_args=outputs[role]), {}, "test", "chat")
            for role in roles
            if role in outputs
        }
        yield DomainConnections(models, {"structured.embedding": embedding})

    monkeypatch.setattr(context.get_bean(PersistedKnowledgeConnectionResolver), "resolve", connections)
    path = f"/api/v1/tenants/north/workspaces/{client.workspace_id}/knowledge/query-access"
    assert client.get(path, headers=bearer()).json()["allow_direct_sql"] is False
    result = client.post(
        "/api/v1/tenants/north/query",
        headers=bearer("analyst"),
        json={"dataset_id": dataset, "question": "What is the sum of shipment units?"},
    )
    assert result.status_code == 200, result.text
    assert result.json()["execution_status"] == "OK" and result.json()["preview"] == [{"total": 72}]
    assert result.json()["snapshot_pins"] == {"shipments": str(snapshot)}
