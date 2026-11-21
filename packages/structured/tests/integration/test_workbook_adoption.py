# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Only complete current materializations may be reused when upgrading a folder."""

import json
import os
import runpy
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from psycopg import sql
from psycopg.types.json import Jsonb
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[4]
DIGEST = "a" * 64


MANIFEST = "SELECT structured_revision.adoption_manifest(%s,%s,%s,%s,%s,%s)"
SIGNATURE = "structured_revision.adoption_manifest(text,uuid,text,text,text,jsonb)"


@pytest.fixture(autouse=True)
def configure_env(monkeypatch):
    monkeypatch.setenv("FLYQUERY_RUN_MIGRATIONS", "false")


@pytest.fixture(scope="module")
def database(request):
    uri = os.environ.get("KOINON_CONTENT_SOURCES_TEST_PG_URL")
    if uri:
        url = make_url(uri)
        assert url.host == "127.0.0.1" and url.port not in (None, 18783)
    else:
        pg = request.getfixturevalue("postgres_container")
        url = make_url(pg.get_connection_url()).set(drivername="postgresql")
        uri = url.render_as_string(hide_password=False)
    name = "historical_workbook_" + uuid4().hex
    target = url.set(database=name)
    db = target.render_as_string(hide_password=False)
    engine = create_engine(target.set(drivername="postgresql+psycopg"))
    config = runpy.run_path(str(ROOT / "deploy/migrate.py"))["history_config"]
    versions = ROOT / "packages/structured/migrations/versions"
    with psycopg.connect(uri, autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(sql.Identifier(name))
        )
        try:
            with engine.connect() as conn:
                command.upgrade(config("structured", versions, conn), "0026_live_table_names")
                conn.commit()
            with psycopg.connect(db) as conn:
                op, ack, receipt = prepare_workbook(conn)
                conn.execute(
                    "UPDATE flyquery_bulk_operations SET receipt_json=%s,status='committed' WHERE id=%s",
                    (Jsonb(receipt), op),
                )
                conn.execute(
                    """INSERT INTO flyquery_tables(tenant_id,workspace_id,dataset_id,name,qualified_name)
                    SELECT 'tenant',%s,%s,'unrelated_'||i,'unrelated_'||i FROM generate_series(1,4000) i""",
                    (ack["native_workspace_id"], ack["native_asset_id"]),
                )
            with engine.connect() as conn:
                command.upgrade(config("structured", versions, conn), "head")
                conn.commit()
            yield db, op, ack, receipt
        finally:
            engine.dispose()
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


def prepare_workbook(conn):
    ws, ds, file, op = (uuid4() for _ in range(4))
    scoped = ("tenant", ws, ds)
    conn.execute(
        "INSERT INTO flyquery_workspaces(id,tenant_id,slug,name) VALUES(%s,'tenant',%s,'Scope')",
        (ws, str(ws)),
    )
    conn.execute(
        """INSERT INTO flyquery_datasets(tenant_id,workspace_id,id,name,metadata_json)
        VALUES(%s,%s,%s,'Sheets',%s)""",
        (*scoped, Jsonb(dict(catalog_source_id="source", bulk_operation_id=str(op)))),
    )
    conn.execute(
        """INSERT INTO flyquery_files(tenant_id,workspace_id,dataset_id,id,original_filename,
        file_format,size_bytes,content_hash_sha256,object_store_key,uploaded_by,status)
        VALUES(%s,%s,%s,%s,'items.xlsx','xlsx',17,%s,'original','owner','PARSED')""",
        (*scoped, file, DIGEST),
    )
    conn.execute(
        """INSERT INTO flyquery_lineage_artifacts(tenant_id,workspace_id,dataset_id,id,actor,
        original_filename,sha256,byte_size,file_format,compression)
        VALUES(%s,%s,%s,%s,'owner','items.xlsx',%s,17,'xlsx','none')""",
        (*scoped, file, DIGEST),
    )
    members = []
    for i, name in enumerate(("items", "prices")):
        table, snapshot, run = (uuid4() for _ in range(3))
        conn.execute(
            """INSERT INTO flyquery_tables(tenant_id,workspace_id,dataset_id,id,source_file_id,
            current_snapshot_id,name,qualified_name,sheet_or_json_path)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (*scoped, table, file, snapshot, name, name, name),
        )
        conn.execute(
            """INSERT INTO flyquery_schema_snapshots(tenant_id,workspace_id,dataset_id,id,table_id,
            snapshot_hash,n_columns,n_rows_actual,parquet_object_key,parquet_byte_size,status,triggered_by,created_by)
            VALUES(%s,%s,%s,%s,%s,%s,2,3,%s,8,'READY','USER','owner')""",
            (*scoped, snapshot, table, DIGEST, name),
        )
        conn.execute(
            """INSERT INTO flyquery_lineage_runs(tenant_id,workspace_id,dataset_id,id,artifact_id,
            actor,operation,table_label,sheet_or_json_path,implementation,implementation_sha256,parameters)
            VALUES(%s,%s,%s,%s,%s,'owner','upload',%s,%s,'excel',%s,%s)""",
            (
                *scoped,
                run,
                file,
                name,
                name,
                DIGEST,
                Jsonb(
                    dict(
                        workspace_locale="en-US",
                        max_title_rows=8,
                        type_infer_sample_rows=1000,
                        compression="none",
                    )
                ),
            ),
        )
        conn.execute(
            """INSERT INTO flyquery_snapshot_lineage(tenant_id,workspace_id,dataset_id,snapshot_id,
            table_id,run_id,actor,parquet_sha256,parquet_byte_size,schema_sha256,row_count)
            VALUES(%s,%s,%s,%s,%s,%s,'owner',%s,8,%s,3)""",
            (*scoped, snapshot, table, run, DIGEST, DIGEST),
        )
        members.append(
            dict(
                name=name,
                ordinal=i,
                qualified_name=name,
                sheet_or_json_path=name,
                catalog_table_id=name,
                table_id=str(table),
                snapshot_id=str(snapshot),
                lineage_run_id=str(run),
                member_key=None,
                parser_fingerprint=None,
                reconcile_changes=None,
                parquet_sha256=DIGEST,
                schema_sha256=DIGEST,
                parquet_key=name,
                n_columns=2,
                n_rows_actual=3,
                parquet_byte_size=8,
            )
        )
    receipt = dict(
        dataset_id=str(ds),
        file_id=str(file),
        sha256=DIGEST,
        size_bytes=17,
        object_key="original",
        source_attempt_id="attempt",
        source_publication_sha256=DIGEST,
        tables=members,
    )
    conn.execute(
        """INSERT INTO flyquery_bulk_operations(tenant_id,workspace_id,dataset_id,id,file_id,
        actor,catalog_source_id,catalog_dataset_id,catalog_file_version_id,filename,sha256,size_bytes,status,
        created_at,source_attempt_id) VALUES(%s,%s,%s,%s,%s,'owner','source','asset','version','items.xlsx',
        %s,17,'admitted',now(),'attempt')""",
        (*scoped, op, file, DIGEST),
    )
    plan = [
        {
            k: m[k]
            for k in (
                "ordinal",
                "table_id",
                "snapshot_id",
                "name",
                "catalog_table_id",
                "member_key",
                "parser_fingerprint",
            )
        }
        for m in members
    ]
    conn.execute("UPDATE flyquery_bulk_operations SET plan_json=%s WHERE id=%s", (Jsonb(plan), op))
    conn.execute("UPDATE flyquery_bulk_operations SET source_publication_sha256=%s WHERE id=%s", (DIGEST, op))
    conn.execute(
        "UPDATE flyquery_bulk_operations SET prepared_json=%s,status='prepared' WHERE id=%s",
        (Jsonb(members), op),
    )
    fields = ("catalog_table_id", "table_id", "snapshot_id", "n_columns", "n_rows_actual")
    ack = {
        key: receipt[key]
        for key in ("size_bytes", "sha256", "object_key", "source_attempt_id", "source_publication_sha256")
    }
    ack.update(
        domain="structured",
        native_workspace_id=str(ws),
        native_asset_id=str(ds),
        native_source_id=str(ds),
        native_file_id=str(file),
        file_version_id="version",
        n_chunks=0,
        tables=[{key: m[key] for key in fields} for m in members],
    )
    return op, ack, receipt


def manifest(conn, op, ack, *, tenant="tenant", actor="owner"):
    return conn.execute(MANIFEST, (tenant, op, actor, "source", "asset", Jsonb(ack))).fetchone()[0]


def test_legacy_workbook_requalified_under_exact_root(database):
    db, op, ack, receipt = database
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM structured_revision.dataset_roots").fetchone() == (0,)
        assert manifest(conn, op, ack) is None  # all writers must participate
        conn.execute("SELECT structured_revision.enforce_writers(true)")
        result = manifest(conn, op, ack)
        assert result["receipt"] == receipt
        assert result["extraction"]["original_filename"] == "items.xlsx"
        assert result["extraction"]["file_format"] == "xlsx"
        assert [s["table_label"] for s in result["extraction"]["sections"]] == ["items", "prices"]
        assert result["stamp"]["operation_id"] == str(op)
        assert len(result["stamp"]["manifest_sha256"]) == 64
        assert manifest(conn, op, ack, tenant="foreign") is None
        assert manifest(conn, op, ack, actor="revoked") is None
        assert manifest(conn, op, dict(ack, native_workspace_id="unknown")) is None
        tampered = deepcopy(ack)
        tampered["tables"].pop()
        assert manifest(conn, op, tampered) is None
        conn.commit()
        assert manifest(conn, op, ack) == result
        with psycopg.connect(db) as writer:
            writer.execute("SET LOCAL lock_timeout='100ms'")
            writer.execute(
                "SELECT set_config('app.tenant_id','tenant',true),set_config('app.workspace_id',%s,true)",
                (ack["native_workspace_id"],),
            )
            claim = "SELECT public.flyquery_claim_dataset_writes('tenant',%s,ARRAY[%s]::uuid[])"
            with pytest.raises(psycopg.errors.LockNotAvailable):
                writer.execute(claim, (ack["native_workspace_id"], ack["native_asset_id"]))
            writer.rollback()
        conn.rollback()
        conn.execute(
            "SELECT set_config('app.tenant_id','tenant',true),set_config('app.workspace_id',%s,true)",
            (ack["native_workspace_id"],),
        )
        conn.execute(claim, (ack["native_workspace_id"], ack["native_asset_id"]))
        conn.execute(
            "UPDATE flyquery_schema_snapshots SET n_rows_actual=4 WHERE id=%s",
            (ack["tables"][0]["snapshot_id"],),
        )
        assert manifest(conn, op, ack) is None
        conn.rollback()
        assert manifest(conn, op, ack) == result
        conn.commit()
        conn.execute(
            "SELECT set_config('app.tenant_id','tenant',true),set_config('app.workspace_id',%s,true)",
            (ack["native_workspace_id"],),
        )
        conn.execute(claim, (ack["native_workspace_id"], ack["native_asset_id"]))
        conn.execute("UPDATE flyquery_tables SET name=name WHERE id=%s", (ack["tables"][0]["table_id"],))
        conn.commit()
        changed = manifest(conn, op, ack)
        assert changed["receipt"] == receipt
        assert changed["stamp"]["revision"] > result["stamp"]["revision"]
        assert not conn.execute(
            "SELECT has_function_privilege('public',%s,'execute')", (SIGNATURE,)
        ).fetchone()[0]
        role = sql.Identifier("reader_" + uuid4().hex)
        conn.execute(sql.SQL("CREATE ROLE {}").format(role))
        conn.execute(sql.SQL("SET LOCAL ROLE {}").format(role))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            manifest(conn, op, ack)
        conn.rollback()


def test_complete_membership_uses_bounded_file_index(database):
    db, op, ack, _ = database
    with psycopg.connect(db) as conn:
        conn.execute("ANALYZE flyquery_tables")
        conn.execute("SELECT structured_revision.enforce_writers(true)")
        conn.execute("LOAD 'auto_explain'")
        conn.execute("SET LOCAL auto_explain.log_nested_statements=on")
        conn.execute("SET LOCAL auto_explain.log_analyze=on")
        conn.execute("SET LOCAL auto_explain.log_format=json")
        conn.execute("SET LOCAL auto_explain.log_level=notice")
        conn.execute("SET LOCAL auto_explain.log_min_duration=0")
        messages = []
        conn.add_notice_handler(lambda notice: messages.append(notice.message_primary))
        assert manifest(conn, op, ack)["receipt"]["file_id"] == ack["native_file_id"]
        plan = next(
            json.loads(message.split("plan:", 1)[1])
            for message in messages
            if "plan:" in message and "WITH live AS MATERIALIZED" in message
        )
        pending = [plan["Plan"]]
        file_scans = []
        while pending:
            node = pending.pop()
            if (
                node.get("Relation Name") == "flyquery_tables"
                or node.get("Index Name") == "ix_flyquery_live_file_members"
            ):
                file_scans.append(node)
            pending.extend(node.get("Plans", []))
        assert any(n.get("Index Name") == "ix_flyquery_live_file_members" for n in file_scans)
        assert all(n["Node Type"] != "Seq Scan" and n["Actual Rows"] <= 2 for n in file_scans)
