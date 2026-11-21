# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Apply the same dataset decision to a batch of original occurrences without reading source bodies."""

from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from flyquery.models.entities.dataset import Dataset
from flyquery.models.entities.queries import Query
from flyquery.models.entities.schema import SchemaSnapshot
from flyquery.models.entities.table import Table
from flyquery.models.entities.workspace import Workspace
from psycopg import sql
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine

from koinon.answers.release_proof_dtos import MemoryIntegrityPin
from koinon.assistants.memory.mappers import digest
from koinon.catalog.errors import AccessDenied
from koinon.knowledge.source_integrity import capture_result_occurrences
from tests.integrations.content_sources.test_source_migration_postgres import load
from tests.integrations.content_sources.test_source_migration_postgres import (
    source_database as source_database,
)


async def test_native_dataset_batch_is_scoped_to_original_query_snapshot_and_no_consumer_body(
    source_database,
):
    from koinon.answers import recorded_source_structured

    target, role, engine = source_database
    load("deploy/migrate.py").migrate(target.render_as_string(hide_password=False))
    tenant = "retained"
    workspace, dataset, table, snap, query = (uuid4() for _ in range(5))
    scope = {"tenant_id": tenant, "workspace_id": workspace}
    with engine.begin() as db:
        db.execute(
            Workspace.__table__.insert().values(id=workspace, tenant_id=tenant, slug="e", name="Secret")
        )
        db.execute(Dataset.__table__.insert().values(**scope, id=dataset, name="Hidden"))
        scope["dataset_id"] = dataset
        db.execute(
            Table.__table__.insert().values(
                **scope, id=table, name="pii", qualified_name="pii", current_snapshot_id=snap
            )
        )
        db.execute(
            SchemaSnapshot.__table__.insert().values(
                **scope,
                id=snap,
                table_id=table,
                snapshot_hash="a" * 64,
                n_columns=1,
                status="READY",
                triggered_by="USER",
                created_by="owner",
            )
        )
        db.execute(
            Query.__table__.insert().values(**scope, id=query, question="Private text", execution_status="OK")
        )
    with psycopg.connect(target.render_as_string(hide_password=False)) as admin:
        for relation, columns in {
            "flyquery_queries": "id tenant_id workspace_id dataset_id execution_status consumer_context",
            "flyquery_tables": "id tenant_id workspace_id dataset_id is_active current_snapshot_id",
            "flyquery_schema_snapshots": "id tenant_id workspace_id dataset_id table_id status",
        }.items():
            admin.execute(
                sql.SQL("GRANT SELECT ({}) ON {} TO {}").format(
                    sql.SQL(",").join(map(sql.Identifier, columns.split())),
                    sql.Identifier(relation),
                    sql.Identifier(role),
                )
            )
    raw = dict(id="one", kind="dataset", asset_id="asset", title="Protected", query_id=str(query))
    pinned_raw = {**raw, "id": "two", "quote": "", "snapshot_id": str(snap)}
    payload = {"source_manifest": {"complete": True, "sources": [raw, pinned_raw]}}
    row = SimpleNamespace(id="pin", run_id="run", kind="search", payload=payload)
    pin = MemoryIntegrityPin(
        id=row.id,
        run_id=row.run_id,
        kind=row.kind,
        native_sha256="d" * 64,
        sha256=digest({"kind": row.kind, "payload": payload}),
    )
    plain, pinned = capture_result_occurrences(pin, row)
    native = create_async_engine(target.set(drivername="postgresql+asyncpg", username=role))
    try:
        async with native.begin() as conn:
            await conn.execute(
                text("SELECT set_config('app.tenant_id',:t,true),set_config('app.workspace_id',:w,true)"),
                {"t": tenant, "w": str(workspace)},
            )
            statements = []
            event.listen(
                native.sync_engine, "before_cursor_execute", lambda *args: statements.append(args[2])
            )

            async def observe(*values):
                return await recorded_source_structured.compare_dataset_occurrences(
                    conn, tenant, workspace, values
                )

            a, b = await observe((plain, dataset), (pinned, dataset))
            assert len(statements) == 1 and "Private text" not in repr((a, b))
            assert (a.availability, len(a.current_revision), b.availability, b.current_revision) == (
                "available",
                64,
                "available",
                str(snap),
            )
            with pytest.raises(AccessDenied):
                await observe((pinned, uuid4()))
            with engine.begin() as db:
                db.execute(Table.__table__.update().values(is_active=False))
            a, b = await observe((plain, dataset), (pinned, dataset))
            assert (a.availability, b.availability) == ("unverified", "changed")
            with engine.begin() as db:
                db.execute(Query.__table__.update().values(consumer_context={"kind": "koinon_generation"}))
            with pytest.raises(AccessDenied):
                await observe((plain, dataset))
    finally:
        await native.dispose()
