# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Publication evidence for source-owned Structured dataset membership on PostgreSQL."""

import os
import runpy
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from uuid import UUID, uuid4

import psycopg
import pytest
from alembic import command
from psycopg import sql
from psycopg.types.json import Jsonb
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[4]
PREVIOUS = "0026_live_table_names"
DIGEST = "a" * 64
HOLD = "SELECT structured_revision.hold_publication(%s,%s,%s,%s,%s,%s,%s,%s)"


@pytest.fixture(autouse=True)
def configure_env(monkeypatch):
    """This migration test owns its database and needs no app or auxiliary services."""
    monkeypatch.setenv("FLYQUERY_RUN_MIGRATIONS", "false")


@dataclass
class Publication:
    workspace: UUID
    dataset: UUID
    file: UUID
    table: UUID
    snapshot: UUID
    operation: UUID
    receipt: dict

    def holds(self, conn):
        args = (
            "tenant",
            self.workspace,
            self.dataset,
            self.operation,
            self.file,
            "attempt",
            DIGEST,
            Jsonb(self.receipt),
        )
        return conn.execute(HOLD, args).fetchone()[0]


def publish(conn, *, extra=False, workspace=None):
    workspace = workspace or uuid4()
    dataset, file, table, snapshot, operation = (uuid4() for _ in range(5))
    conn.execute(
        "INSERT INTO flyquery_workspaces(id,tenant_id,slug,name) VALUES(%s,'tenant',%s,'Test') ON CONFLICT DO NOTHING",
        (workspace, str(workspace)),
    )
    conn.execute(
        "INSERT INTO flyquery_datasets(id,tenant_id,workspace_id,name) VALUES(%s,'tenant',%s,%s)",
        (dataset, workspace, str(dataset)),
    )
    conn.execute(
        """INSERT INTO flyquery_files(id,tenant_id,workspace_id,dataset_id,original_filename,
        file_format,size_bytes,content_hash_sha256,object_store_key,uploaded_by)
        VALUES (%s,'tenant',%s,%s,'inventory.xlsx','xlsx',5,%s,'original','owner')""",
        (file, workspace, dataset, DIGEST),
    )
    conn.execute(
        """INSERT INTO flyquery_tables(id,tenant_id,workspace_id,dataset_id,source_file_id,
        name,qualified_name,current_snapshot_id) VALUES (%s,'tenant',%s,%s,%s,'inventory','inventory',%s)""",
        (table, workspace, dataset, file, snapshot),
    )
    conn.execute(
        """INSERT INTO flyquery_schema_snapshots(id,tenant_id,workspace_id,dataset_id,table_id,
        snapshot_hash,n_columns,n_rows_actual,parquet_object_key,parquet_byte_size,status,triggered_by,created_by)
        VALUES (%s,'tenant',%s,%s,%s,%s,2,3,'parquet',8,'READY','USER','owner')""",
        (snapshot, workspace, dataset, table, DIGEST),
    )
    conn.execute(
        """INSERT INTO flyquery_bulk_operations(id,tenant_id,workspace_id,dataset_id,file_id,
        actor,catalog_source_id,catalog_dataset_id,catalog_file_version_id,filename,sha256,size_bytes,
        status,created_at,source_attempt_id) VALUES (%s,'tenant',%s,%s,%s,'owner','source','dataset','file',
        'inventory.xlsx',%s,5,'admitted',now(),'attempt')""",
        (operation, workspace, dataset, file, DIGEST),
    )
    member = {
        "table_id": str(table),
        "snapshot_id": str(snapshot),
        "name": "inventory",
        "schema_sha256": DIGEST,
        "parquet_key": "parquet",
        "parquet_byte_size": 8,
        "n_rows_actual": 3,
        "n_columns": 2,
    }
    receipt = {
        "file_id": str(file),
        "dataset_id": str(dataset),
        "sha256": DIGEST,
        "size_bytes": 5,
        "object_key": "original",
        "tables": [member],
        "source_attempt_id": "attempt",
        "source_publication_sha256": DIGEST,
    }
    conn.execute("UPDATE flyquery_bulk_operations SET plan_json=%s WHERE id=%s", (Jsonb([member]), operation))
    conn.execute(
        "UPDATE flyquery_bulk_operations SET source_publication_sha256=%s WHERE id=%s", (DIGEST, operation)
    )
    conn.execute(
        "UPDATE flyquery_bulk_operations SET prepared_json=%s,status='prepared' WHERE id=%s",
        (Jsonb([member]), operation),
    )
    if extra:
        conn.execute(
            """INSERT INTO flyquery_tables(tenant_id,workspace_id,dataset_id,source_file_id,
            name,qualified_name) VALUES('tenant',%s,%s,%s,'extra','extra')""",
            (workspace, dataset, file),
        )
    conn.execute(
        "UPDATE flyquery_bulk_operations SET receipt_json=%s,status='committed' WHERE id=%s",
        (Jsonb(receipt), operation),
    )
    conn.execute("UPDATE flyquery_files SET status='PARSED' WHERE id=%s", (file,))
    return Publication(workspace, dataset, file, table, snapshot, operation, receipt)


@pytest.fixture(scope="module")
def database(request):
    uri = os.environ.get("KOINON_CONTENT_SOURCES_TEST_PG_URL")
    if uri:
        url = make_url(uri)
        assert url.host == "127.0.0.1" and url.port not in (None, 18783)
    else:
        container = request.getfixturevalue("postgres_container")
        url = make_url(container.get_connection_url()).set(drivername="postgresql")
        uri = url.render_as_string(hide_password=False)
    name = "structured_revision_" + uuid4().hex
    target = url.set(database=name)
    db = target.render_as_string(hide_password=False)
    engine = create_engine(target.set(drivername="postgresql+psycopg"))
    configure = runpy.run_path(str(ROOT / "deploy/migrate.py"))["history_config"]
    versions = ROOT / "packages/structured/migrations/versions"
    with psycopg.connect(uri, autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(sql.Identifier(name))
        )
        try:
            with engine.connect() as conn:
                command.upgrade(configure("structured", versions, conn), PREVIOUS)
                conn.commit()
            with psycopg.connect(db) as conn:
                historical = publish(conn)
            with engine.connect() as conn:
                command.upgrade(configure("structured", versions, conn), "head")
                conn.commit()
            yield db, historical
        finally:
            engine.dispose()
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


def test_only_exact_committed_members_receive_evidence(database):
    db, historical = database
    with psycopg.connect(db) as conn:
        correct = publish(conn)
        incomplete = publish(conn, extra=True)
        conn.commit()
        assert correct.holds(conn)
        assert not historical.holds(conn)
        assert not incomplete.holds(conn)
        correct.receipt["object_key"] = "other"
        assert not correct.holds(conn)


@pytest.mark.parametrize(
    ("relation", "field", "value", "restored", "id_attr"),
    [
        ("flyquery_datasets", "description", "changed", None, "dataset"),
        ("flyquery_files", "original_filename", "new.xlsx", "inventory.xlsx", "file"),
        ("flyquery_tables", "name", "renamed", "inventory", "table"),
        ("flyquery_schema_snapshots", "n_rows_actual", 4, 3, "snapshot"),
    ],
)
def test_restoring_a_member_does_not_restore_its_publication(
    database, relation, field, value, restored, id_attr
):
    db, _ = database
    with psycopg.connect(db) as conn:
        current = publish(conn)
        conn.commit()
        assert current.holds(conn)
        command = sql.SQL("UPDATE {} SET {}=%s WHERE id=%s").format(
            sql.Identifier(relation), sql.Identifier(field)
        )
        for change in (value, restored):
            conn.execute(command, (change, getattr(current, id_attr)))
        assert not current.holds(conn)


def test_holding_one_dataset_blocks_opposing_writes_until_commit(database):
    db, _ = database
    with psycopg.connect(db) as primary, psycopg.connect(db) as writer:
        current = publish(primary)
        other = publish(primary)
        primary.commit()
        assert current.holds(primary)
        statement = "UPDATE flyquery_tables SET name='changed' WHERE id=%s"
        writer.execute(statement, (other.table,))
        writer.commit()
        with pytest.raises(psycopg.errors.LockNotAvailable), writer.transaction():
            writer.execute("SET LOCAL lock_timeout='150ms'")
            writer.execute(statement, (current.table,))
        primary.commit()
        writer.execute(statement, (current.table,))
        writer.commit()
        assert not current.holds(primary)


def test_moving_table_membership_invalidates_both_datasets(database):
    db, _ = database
    with psycopg.connect(db) as conn:
        source = publish(conn)
        destination = publish(conn, workspace=source.workspace)
        conn.commit()
        assert source.holds(conn) and destination.holds(conn)
        conn.execute(
            "UPDATE flyquery_tables SET dataset_id=%s,source_file_id=%s,name='moved' WHERE id=%s",
            (destination.dataset, destination.file, source.table),
        )
        conn.execute(
            "UPDATE flyquery_tables SET dataset_id=%s,source_file_id=%s,name='inventory' WHERE id=%s",
            (source.dataset, source.file, source.table),
        )
        assert not source.holds(conn) and not destination.holds(conn)


def test_dataset_incarnation_survives_delete_and_recreation(database):
    db, _ = database
    with psycopg.connect(db) as conn:
        ws, dataset = uuid4(), uuid4()
        conn.execute(
            "INSERT INTO flyquery_workspaces(id,tenant_id,slug,name) VALUES(%s,'tenant',%s,'test')",
            (ws, str(ws)),
        )
        insert = "INSERT INTO flyquery_datasets(id,tenant_id,workspace_id,name) VALUES(%s,'tenant',%s,'test')"
        incarnation = (
            "SELECT incarnation FROM structured_revision.dataset_roots "
            "WHERE tenant_id='tenant' AND workspace_id=%s AND dataset_id=%s"
        )
        conn.execute(insert, (dataset, ws))
        first = conn.execute(incarnation, (ws, dataset)).fetchone()[0]
        conn.execute("DELETE FROM flyquery_datasets WHERE id=%s", (dataset,))
        conn.execute(insert, (dataset, ws))
        assert conn.execute(incarnation, (ws, dataset)).fetchone()[0] > first


def test_runtime_reprovision_keeps_evidence_private(database):
    db, _ = database
    grant = runpy.run_path(str(ROOT / "deploy/provision_roles.py"))["grant_table"]
    with psycopg.connect(db) as conn:
        workspace = uuid4()
        for relation in (
            "flyquery_workspaces",
            "flyquery_datasets",
            "flyquery_files",
            "flyquery_tables",
            "flyquery_schema_snapshots",
            "flyquery_bulk_operations",
        ):
            grant(conn, relation, "flyquery_app")
        conn.execute("SET LOCAL ROLE flyquery_app")
        conn.execute(
            "SELECT set_config('app.tenant_id','tenant',true),set_config('app.workspace_id',%s,true)",
            (str(workspace),),
        )
        current = publish(conn, workspace=workspace)
        conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
        assert conn.execute(
            "SELECT has_schema_privilege(current_user,'structured_revision','USAGE')"
        ).fetchone() == (False,)
        conn.execute("RESET ROLE")
        assert current.holds(conn)


def test_file_membership_lookup_uses_the_scoped_index(database):
    db, _ = database
    with psycopg.connect(db) as conn:
        current = publish(conn)
        other = uuid4()
        conn.execute(
            """INSERT INTO flyquery_files(id,tenant_id,workspace_id,dataset_id,original_filename,
            file_format,size_bytes,content_hash_sha256,object_store_key,uploaded_by)
            VALUES (%s,'tenant',%s,%s,'archive.xlsx','xlsx',5,%s,'archive','owner')""",
            (other, current.workspace, current.dataset, DIGEST),
        )
        conn.execute(
            """INSERT INTO flyquery_tables(tenant_id,workspace_id,dataset_id,source_file_id,name,qualified_name)
            SELECT 'tenant',%s,%s,%s,'sheet_' || i,'sheet_' || i FROM generate_series(1,10000) i""",
            (current.workspace, current.dataset, other),
        )
        conn.execute("ANALYZE flyquery_tables")
        result = conn.execute(
            """EXPLAIN (ANALYZE, FORMAT JSON) SELECT id,current_snapshot_id FROM flyquery_tables
            WHERE tenant_id='tenant' AND workspace_id=%s AND dataset_id=%s AND source_file_id=%s
            AND is_active LIMIT 17""",
            (current.workspace, current.dataset, current.file),
        ).fetchone()[0][0]["Plan"]
        assert result["Actual Rows"] == 1
        nodes = [result]
        index_names = set()
        while nodes:
            node = nodes.pop()
            index_names.add(node.get("Index Name"))
            assert node["Node Type"] != "Seq Scan"
            nodes.extend(node.get("Plans", ()))
        assert "ix_flyquery_live_file_members" in index_names
        conn.rollback()


def test_holding_after_an_uncommitted_bulk_write_observes_its_outcome(database):
    db, _ = database
    with psycopg.connect(db) as writer, psycopg.connect(db) as reader:
        first = publish(writer)
        second = publish(writer, workspace=first.workspace)
        writer.commit()
        statement = "UPDATE flyquery_tables SET name='bulk-edited' WHERE id IN (%s,%s)"
        for commit in (False, True):
            assert writer.execute(statement, (first.table, second.table)).rowcount == 2
            for item in (first, second):
                with pytest.raises(psycopg.errors.LockNotAvailable), reader.transaction():
                    reader.execute("SET LOCAL lock_timeout='150ms'")
                    item.holds(reader)
            if commit:
                writer.commit()
            else:
                writer.rollback()
            assert (first.holds(reader), second.holds(reader)) == (not commit, not commit)
            reader.commit()


def test_workspace_cascade_retires_the_dataset_and_truncate_preserves_its_root(database):
    db, _ = database
    with psycopg.connect(db) as conn:
        ws, dataset = uuid4(), uuid4()
        conn.execute(
            "INSERT INTO flyquery_workspaces(id,tenant_id,slug,name) VALUES(%s,'tenant',%s,'Test')",
            (ws, str(ws)),
        )
        conn.execute(
            "INSERT INTO flyquery_datasets(id,tenant_id,workspace_id,name) VALUES(%s,'tenant',%s,'test')",
            (dataset, ws),
        )
        lookup = (
            "SELECT revision FROM structured_revision.dataset_roots "
            "WHERE tenant_id='tenant' AND workspace_id=%s AND dataset_id=%s"
        )
        before = conn.execute(lookup, (ws, dataset)).fetchone()[0]
        conn.execute("DELETE FROM flyquery_workspaces WHERE id=%s", (ws,))
        assert conn.execute("SELECT 1 FROM flyquery_datasets WHERE id=%s", (dataset,)).fetchone() is None
        after = conn.execute(lookup, (ws, dataset)).fetchone()[0]
        assert after > before
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState), conn.transaction():
            conn.execute("TRUNCATE flyquery_datasets CASCADE")
        assert conn.execute(lookup, (ws, dataset)).fetchone()[0] == after


def test_waiting_reader_rechecks_revision_after_the_writer_commits(database):
    db, _ = database
    with psycopg.connect(db) as writer, psycopg.connect(db) as reader, ThreadPoolExecutor(1) as pool:
        item = publish(writer)
        writer.commit()
        writer.execute("UPDATE flyquery_files SET original_filename='changed.xlsx' WHERE id=%s", (item.file,))
        reader.execute("SET LOCAL statement_timeout='5s'")
        result = pool.submit(item.holds, reader)
        deadline = monotonic() + 4
        while monotonic() < deadline:
            blocked = writer.execute(
                "SELECT pg_backend_pid()=ANY(pg_blocking_pids(%s))", (reader.info.backend_pid,)
            ).fetchone()[0]
            if blocked:
                break
        else:
            pytest.fail("The reader did not reach the opposing dataset lock")
        writer.commit()
        assert result.result(timeout=5) is False


def test_guarded_dataset_writer_must_predeclare_the_complete_move(database):
    db, _ = database
    with psycopg.connect(db) as conn:
        first = publish(conn)
        second = publish(conn, workspace=first.workspace)
        conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
        if conn.execute("SELECT to_regprocedure('structured_revision.enforce_writers(boolean)')").fetchone()[
            0
        ]:
            conn.execute("SELECT structured_revision.enforce_writers(true)")
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState), conn.transaction():
            conn.execute("UPDATE flyquery_tables SET name='unguarded' WHERE id=%s", (first.table,))
        assert not first.holds(conn)
        conn.execute(
            "SELECT set_config('app.tenant_id','tenant',true),set_config('app.workspace_id',%s,true)",
            (str(first.workspace),),
        )
        conn.execute(
            "SELECT public.flyquery_claim_dataset_writes('tenant',%s,%s)", (first.workspace, [first.dataset])
        )
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState), conn.transaction():
            conn.execute(
                "UPDATE flyquery_tables SET dataset_id=%s WHERE id=%s", (second.dataset, first.table)
            )
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState), conn.transaction():
            conn.execute(
                "SELECT public.flyquery_claim_dataset_writes('tenant',%s,%s)",
                (first.workspace, [second.dataset]),
            )
        conn.execute("UPDATE flyquery_tables SET name='guarded' WHERE id=%s", (first.table,))
        conn.rollback()


def test_dataset_cascade_requires_every_root_and_rotation_rejects_previous_receipts(database):
    db, _ = database
    with psycopg.connect(db) as conn:
        previous = publish(conn)
        workspace, first, second = uuid4(), uuid4(), uuid4()
        conn.execute(
            "INSERT INTO flyquery_workspaces(id,tenant_id,slug,name) VALUES (%s,'tenant',%s,'Test')",
            (workspace, str(workspace)),
        )
        for dataset in (first, second):
            conn.execute(
                "INSERT INTO flyquery_datasets(id,tenant_id,workspace_id,name) VALUES(%s,'tenant',%s,%s)",
                (dataset, workspace, str(dataset)),
            )
        conn.commit()
        conn.execute("SELECT structured_revision.enforce_writers(true)")
        conn.commit()
        try:

            def claim(roots):
                conn.execute(
                    "SELECT set_config('app.tenant_id','tenant',true),set_config('app.workspace_id',%s,true)",
                    (str(workspace),),
                )
                conn.execute(
                    "SELECT public.flyquery_claim_dataset_writes('tenant',%s,%s)", (workspace, roots)
                )

            claim([first])
            with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState), conn.transaction():
                conn.execute("DELETE FROM flyquery_workspaces WHERE id=%s", (workspace,))
            conn.rollback()
            claim([second, first])
            conn.execute("DELETE FROM flyquery_workspaces WHERE id=%s", (workspace,))
            assert conn.execute(
                "SELECT count(*) FROM flyquery_datasets WHERE workspace_id=%s", (workspace,)
            ).fetchone() == (0,)
            conn.rollback()
            assert not previous.holds(conn)
        finally:
            conn.rollback()
            conn.execute("SELECT structured_revision.enforce_writers(false)")
            conn.commit()


def test_writer_epoch_cutover_waits_for_accepted_publication(database):
    db, _ = database
    with psycopg.connect(db) as holder, psycopg.connect(db) as operator:
        publication = publish(holder)
        holder.commit()
        assert publication.holds(holder)
        with pytest.raises(psycopg.errors.LockNotAvailable), operator.transaction(force_rollback=True):
            operator.execute("SET LOCAL statement_timeout='2s'")
            operator.execute("SELECT structured_revision.enforce_writers(true)")
        holder.commit()
        with operator.transaction(force_rollback=True):
            operator.execute("SELECT structured_revision.enforce_writers(true)")
            assert not publication.holds(operator)


@pytest.mark.parametrize("commit", [False, True])
def test_receipt_check_waiting_for_cutover_observes_its_outcome(database, commit):
    db, _ = database
    with psycopg.connect(db) as operator, psycopg.connect(db) as reader, ThreadPoolExecutor(1) as pool:
        receipt = publish(operator)
        operator.commit()
        operator.execute("SELECT structured_revision.enforce_writers(true)")
        try:
            reader.execute("SET LOCAL statement_timeout='5s'")
            result = pool.submit(receipt.holds, reader)
            deadline = monotonic() + 4
            while monotonic() < deadline:
                if operator.execute(
                    "SELECT pg_backend_pid()=ANY(pg_blocking_pids(%s))", (reader.info.backend_pid,)
                ).fetchone()[0]:
                    break
            else:
                pytest.fail("The publication check did not reach the policy cutover lock")
            if commit:
                operator.commit()
            else:
                operator.rollback()
            assert result.result(timeout=5) is (not commit)
        finally:
            operator.rollback()
            reader.rollback()
            operator.execute("SELECT structured_revision.enforce_writers(false)")
