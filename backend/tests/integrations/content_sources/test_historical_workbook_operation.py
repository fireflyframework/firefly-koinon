# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""The production Structured publisher's legacy receipt remains verifiable after upgrade."""

import runpy
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from psycopg import sql
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from koinon.knowledge.bulk.structured_dtos import StructuredOperationIdentity
from koinon.knowledge.bulk.structured_repository import StructuredBulkUnit

ROOT = Path(__file__).resolve().parents[4]
pytestmark = pytest.mark.integration


async def test_historical_native_commit_and_verifier_boundaries():
    # Share the standalone migration's source-shaped prepared workbook, then commit it
    # with the production adapter so its serialized operation and receipt cross the upgrade.
    example = runpy.run_path(str(ROOT / "packages/structured/tests/integration/test_workbook_adoption.py"))
    owned = runpy.run_path(str(ROOT / "backend/tests/private_postgres_socket.py"))["owned_bulk_database"]
    migration = runpy.run_path(str(ROOT / "deploy/migrate.py"))
    grant_verifier = runpy.run_path(str(ROOT / "deploy/provision_roles.py"))["grant_folder_verifier"]
    with owned("historical_native_workbook_") as url:
        db = url.set(drivername="postgresql").render_as_string(hide_password=False)
        migration_engine = create_engine(url.set(drivername="postgresql+psycopg"))
        native = create_async_engine(url.set(drivername="postgresql+psycopg"))
        try:
            with migration_engine.connect() as conn:
                config = migration["history_config"](
                    "structured", ROOT / "packages/structured/migrations/versions", conn
                )
                command.upgrade(config, "0026_live_table_names")
                conn.commit()
            with psycopg.connect(db) as conn:
                operation, ack, expected = example["prepare_workbook"](conn)
            identity = StructuredOperationIdentity(
                operation_id=operation,
                tenant_id="tenant",
                workspace_id=ack["native_workspace_id"],
                dataset_id=expected["dataset_id"],
                file_id=expected["file_id"],
                actor="owner",
                catalog_source_id="source",
                catalog_dataset_id="asset",
                catalog_file_version_id="version",
                filename="items.xlsx",
                sha256=expected["sha256"],
                size_bytes=expected["size_bytes"],
            )
            async with async_sessionmaker(native, expire_on_commit=False).begin() as session:
                actual = await StructuredBulkUnit(session).commit(identity)
                assert actual.status == "committed"
                assert actual.receipt.model_dump(mode="json") == expected

            migration["migrate"](db)
            with psycopg.connect(db) as admin, admin.transaction(force_rollback=True):
                admin.execute("SELECT structured_revision.enforce_writers(true)")
                packet = example["manifest"](admin, operation, ack)
                assert packet["receipt"] == actual.receipt.model_dump(mode="json")
                assert packet["stamp"]["operation_id"] == str(identity.operation_id)
                assert [m["name"] for m in packet["receipt"]["tables"]] == ["items", "prices"]
                assert identity.catalog_file_version_id != str(identity.file_id)
                assert (
                    example["manifest"](admin, operation, dict(ack, file_version_id=str(identity.file_id)))
                    is None
                )
                role = "historical_reader_" + uuid4().hex
                admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOINHERIT").format(sql.Identifier(role)))
                grant_verifier(admin, role)
                grant_verifier(admin, role, check=True)
                with admin.transaction(force_rollback=True):
                    admin.execute(
                        sql.SQL("GRANT USAGE ON SCHEMA structured_revision TO {}").format(
                            sql.Identifier(role)
                        )
                    )
                    with pytest.raises(RuntimeError, match="private Structured revision schema"):
                        grant_verifier(admin, role, check=True)
                    admin.execute(
                        sql.SQL("GRANT UPDATE(revision) ON structured_revision.dataset_roots TO {}").format(
                            sql.Identifier(role)
                        )
                    )
                    with pytest.raises(RuntimeError, match="unexpected access to dataset_roots"):
                        grant_verifier(admin, role, check=True)
                admin.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
                check = "SELECT koinon_adoption.workbook_manifest('tenant','run','work','obs','worker',1)"
                assert admin.execute(check).fetchone() == (None,)
                with pytest.raises(psycopg.errors.InsufficientPrivilege), admin.transaction():
                    example["manifest"](admin, operation, ack)
                with pytest.raises(psycopg.errors.InsufficientPrivilege), admin.transaction():
                    admin.execute("SELECT koinon_adoption.current_workbook('{}'::jsonb)")
        finally:
            await native.dispose()
            migration_engine.dispose()
