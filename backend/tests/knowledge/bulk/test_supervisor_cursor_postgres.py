# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Claim through the installed publishing supervisor and inspect both durable cursors."""

import runpy
import secrets
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_bulk_tenant_fairness import enqueue

from koinon.app import create_application
from koinon.knowledge.bulk.queue import BulkQueue
from koinon.knowledge.bulk.worker import claimed_child_configuration
from koinon.knowledge.bulk_queries.queue import QueryBatchQueue
from koinon.organization_knowledge.dtos import snapshot_digest
from tests.knowledge.bulk_queries.test_query_native_repository import policy
from tests.operations.test_role_composition import config
from tests.private_postgres_socket import owned_bulk_database

ROOT = Path(__file__).resolve().parents[4]
pytestmark = pytest.mark.integration


@pytest.fixture
def installed(monkeypatch):
    provisioner = runpy.run_path(str(ROOT / "deploy/provision_roles.py"))
    with owned_bulk_database("supervisor_cursor_", require_socket=True) as owner:
        uri = owner.set(drivername="postgresql").render_as_string(hide_password=False)
        runpy.run_path(str(ROOT / "deploy/migrate.py"))["migrate"](uri)
        monkeypatch.setenv("KOINON_MIGRATION_DATABASE_URL", uri)
        keys = [key for key, _, _ in provisioner["ROLES"]] + [
            "KOINON_ANSWER_PUBLISHER_DATABASE_URL",
            "KOINON_ANSWER_MAINTENANCE_DATABASE_URL",
        ]
        logins = {}
        for key in keys:
            role = owner.set(username="cursor_" + uuid4().hex[:16], password=secrets.token_urlsafe())
            logins[key] = role
            monkeypatch.setenv(key, role.render_as_string(hide_password=False))
        with psycopg.connect(uri, autocommit=True) as admin:
            try:
                provisioner["provision"]()
                provisioner["provision"](grants=True)
                provisioner["provision"](check=True)
                yield owner, logins, admin
            finally:
                for login in logins.values():
                    if admin.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (login.username,)).fetchone():
                        name = sql.Identifier(login.username)
                        admin.execute(sql.SQL("DROP OWNED BY {}").format(name))
                        admin.execute(sql.SQL("DROP ROLE {}").format(name))


def effective_policy(tenant):
    data = policy().model_dump(mode="json", exclude={"digest"})
    data["tenant_id"] = tenant
    return {**data, "digest": snapshot_digest(data)}


@pytest.mark.parametrize("kind", ["intake", "query"])
async def test_supervisor_claim_rotates_only_its_own_cursor(installed, tmp_path, kind):
    owner, logins, admin = installed
    seed = create_async_engine(owner)
    try:
        async with async_sessionmaker(seed).begin() as session:
            await enqueue(session, kind, [2, 1], query_policy=effective_policy)
    finally:
        await seed.dispose()

    other_cursor = "tenant-previous"
    initial = (None, other_cursor) if kind == "intake" else (other_cursor, None)
    admin.execute(
        "INSERT INTO koinon_bulk_quotas(id,reserved_bytes,active_uploads,"
        "last_intake_tenant,last_query_tenant) "
        "VALUES ('global:workers',0,0,%s,%s)",
        initial,
    )
    publisher = logins["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]
    values = config()
    values["koinon"]["answers"] = {
        "release_proofs": {
            "enabled": True,
            "api_role": logins["KOINON_DATABASE_URL"].username,
            "publisher_role": publisher.username,
        }
    }
    values["koinon"]["storage"] = {
        name: {"root": str(tmp_path / name)} for name in ("documents", "structured")
    }
    stage = tmp_path / "stage"
    stage.mkdir(mode=0o700)
    values["koinon"]["knowledge"]["bulk"] = {"storage_root": str(stage)}
    values["pyfly"] = {
        "data": {
            "relational": {
                "url": publisher.render_as_string(hide_password=False),
                "enabled": True,
                "ddl-auto": "none",
                "datasources": {
                    name: {
                        "url": logins[f"KOINON_{name.upper()}_DATABASE_URL"].render_as_string(
                            hide_password=False
                        )
                    }
                    for name in ("canon", "canon_admin", "structured", "structured_admin")
                },
            }
        }
    }
    context = create_application(
        claimed_child_configuration(values, role="supervisor"), role="supervisor"
    ).state.context
    await context.start()
    try:
        primary = context.get_bean(DataSourceRegistry).get("primary")
        async with primary.engine.connect() as connection:
            identity = (
                await connection.execute(
                    text(
                        "SELECT current_user,session_user,rolsuper,rolbypassrls "
                        "FROM pg_roles WHERE rolname=current_user"
                    )
                )
            ).one()
            assert tuple(identity) == (publisher.username, publisher.username, False, False)
        queue = context.get_bean(BulkQueue if kind == "intake" else QueryBatchQueue)
        for tenant in ("tenant-000", "tenant-001"):
            lease = await queue.claim("deployed-supervisor")
            assert lease is not None and lease.tenant_id == tenant
            cursors = admin.execute(
                "SELECT last_intake_tenant,last_query_tenant FROM koinon_bulk_quotas "
                "WHERE id='global:workers'"
            ).fetchone()
            assert cursors == ((tenant, other_cursor) if kind == "intake" else (other_cursor, tenant))
            assert admin.execute(
                "SELECT worker_id,status,attempts FROM lattice_jobs WHERE id=%s", (lease.job_id,)
            ).fetchone() == ("deployed-supervisor", "running", 1)
    finally:
        await context.stop()
