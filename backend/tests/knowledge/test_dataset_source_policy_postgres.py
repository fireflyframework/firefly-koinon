# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Dataset evidence under a role allowed to read policy fields only."""

from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from flyquery.core.services.query.query_repository import QueryRepository
from flyquery.data import TenantGucCustomizer
from flyquery.models.entities.dataset import Dataset
from flyquery.models.entities.queries import Query
from flyquery.models.entities.schema import SchemaSnapshot
from flyquery.models.entities.table import Table
from flyquery.models.entities.workspace import Workspace
from psycopg import sql
from pyfly.core import Config
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.kernel import ServiceUnavailableException

from koinon.catalog.errors import AccessDenied
from koinon.evidence.dtos import SourceReference
from koinon.knowledge.evidence_sources import NativeSourceResolver
from tests.integrations.content_sources.test_source_migration_postgres import (
    load,
)
from tests.integrations.content_sources.test_source_migration_postgres import (
    source_database as source_database,
)


async def test_dataset_evidence_needs_only_policy_columns_and_rechecks_query_consumers(source_database):
    target, role, engine = source_database
    load("deploy/migrate.py").migrate(target.render_as_string(hide_password=False))
    tenant = "retained"
    workspace, dataset, table, snapshot, query = (uuid4() for _ in range(5))
    scope = {"tenant_id": tenant, "workspace_id": workspace}
    with engine.begin() as connection:
        connection.execute(
            Workspace.__table__.insert().values(id=workspace, tenant_id=tenant, slug="test", name="Test")
        )
        connection.execute(Dataset.__table__.insert().values(**scope, id=dataset, name="Sales"))
        scope["dataset_id"] = dataset
        connection.execute(
            Table.__table__.insert().values(
                **scope,
                id=table,
                name="sales",
                qualified_name="sales",
                current_snapshot_id=snapshot,
            )
        )
        connection.execute(
            SchemaSnapshot.__table__.insert().values(
                **scope,
                id=snapshot,
                table_id=table,
                snapshot_hash="a" * 64,
                n_columns=1,
                status="READY",
                triggered_by="USER",
                created_by="owner",
            )
        )
        connection.execute(
            Query.__table__.insert().values(
                **scope,
                id=query,
                question="Private question",
                execution_status="OK",
            )
        )
    with psycopg.connect(target.render_as_string(hide_password=False)) as admin:
        for relation, columns in {
            "flyquery_queries": "id tenant_id workspace_id dataset_id execution_status consumer_context",
            "flyquery_tables": "id tenant_id workspace_id dataset_id is_active current_snapshot_id",
            "flyquery_schema_snapshots": "id tenant_id workspace_id dataset_id table_id status",
        }.items():
            admin.execute(
                sql.SQL("GRANT SELECT ({}) ON {} TO {}").format(
                    sql.SQL(", ").join(map(sql.Identifier, columns.split())),
                    sql.Identifier(relation),
                    sql.Identifier(role),
                )
            )
    url = target.set(drivername="postgresql+asyncpg", username=role).render_as_string(hide_password=False)
    registry = DataSourceRegistry.for_config(
        Config(
            {
                "pyfly": {
                    "data": {
                        "relational": {
                            "url": url,
                            "datasources": {"structured": {"url": url}},
                        }
                    }
                }
            }
        )
    )
    registry.add_customizer(TenantGucCustomizer("structured"), datasource="structured")
    repository = QueryRepository(registry.get("structured").sessionmaker)
    resolver = NativeSourceResolver(None, SimpleNamespace(_resolve=lambda _: repository), registry)
    binding = SimpleNamespace(native_id=str(dataset), native_workspace_id=str(workspace))
    reference = SourceReference(
        id="sales", asset_id="asset", title="Sales", kind="dataset", query_id=str(query)
    )

    async def resolve(**fields):
        return await resolver.dataset("owner", tenant, reference.model_copy(update=fields), binding)

    try:
        current = await resolve()
        assert current["availability"] == "available" and len(current["current_revision"]) == 64
        assert (await resolve(used_revision=current["current_revision"]))["availability"] == "available"
        assert (await resolve(quote=""))["availability"] == "unverified"
        assert (await resolve(quote="", used_revision="old"))["availability"] == "changed"
        pinned = await resolve(snapshot_id=str(snapshot), quote="")
        assert (pinned["availability"], pinned["current_revision"]) == ("available", str(snapshot))
        with pytest.raises(AccessDenied):
            await resolve(snapshot_id=str(uuid4()))
        with pytest.raises(AccessDenied):
            await resolve(query_id=str(uuid4()))
        with engine.begin() as connection:
            connection.execute(SchemaSnapshot.__table__.update().values(status="PARTIAL"))
        assert (await resolve(snapshot_id=str(snapshot)))["availability"] == "changed"
        with engine.begin() as connection:
            connection.execute(Table.__table__.update().values(is_active=False))
        assert (await resolve(snapshot_id=str(snapshot)))["availability"] == "changed"
        empty = await resolve(used_revision="old")
        assert (empty["availability"], empty["current_revision"]) == ("unverified", None)
        with engine.begin() as connection:
            connection.execute(
                Query.__table__.update().values(consumer_context={"kind": "koinon_generation"})
            )
        with pytest.raises(ServiceUnavailableException, match="consumer authority"):
            await resolve()
    finally:
        await registry.close()
