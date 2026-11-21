# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Upgrade a populated intake ledger on an explicitly owned PostgreSQL service."""

import runpy
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from psycopg import sql
from psycopg.types.json import Json
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.integration


def seed_tenant(db, tenant):
    db.execute("INSERT INTO lattice_tenants(id,name,created_at) VALUES (%s,%s,now())", (tenant, tenant))
    db.execute(
        "INSERT INTO koinon_bulk_quotas(id,reserved_bytes,active_uploads) VALUES (%s,17,0)",
        ("tenant:" + tenant,),
    )


def seed_catalog(db, tenant, batch, count):
    for n in range(count):
        for suffix in ("source", "asset"):
            identifier = f"{batch}-{n}-{suffix}"
            db.execute(
                "INSERT INTO lattice_catalog(id,tenant_id,kind,name,description,status,metadata_json,"
                "created_by,updated_by,created_at,updated_at) VALUES (%s,%s,'document',%s,'','ready','{}',"
                "'author','author',now(),now())",
                (identifier, tenant, identifier),
            )


def seed_batch(db, tenant, batch, count=1, *, catalog=True):
    if catalog:
        seed_catalog(db, tenant, batch, count)
    items = [
        {
            "client_item_id": str(n),
            "filename": "file.txt",
            "mode": "document",
            "size_bytes": 1,
            "sha256": "f" * 64,
        }
        for n in range(count)
    ]
    destination = f"{batch}-0-source"
    db.execute(
        "INSERT INTO koinon_bulk_batches(id,tenant_id,subject,workspace_id,project_id,parent_id,key_hash,"
        "request_hash,request_json,actions_json,revision,submitted,cancelled,total_bytes,"
        "created_at,expires_at) "
        "VALUES (%s,%s,'author',%s,%s,%s,%s,'digest',%s,'{}',1,false,false,%s,now(),now()+interval '1 day')",
        (batch, tenant, destination, destination, destination, batch, Json({"items": items}), count),
    )
    for n, item in enumerate(items):
        db.execute(
            "INSERT INTO koinon_bulk_items(id,batch_id,ordinal,client_item_id,filename,mode,size_bytes,"
            "sha256,"
            "source_id,asset_id,status,connection_json) VALUES (%s,%s,%s,%s,'file.txt','document',1,%s,%s,%s,"
            "'awaiting_upload','{}')",
            (f"{batch}-{n}", batch, n, str(n), item["sha256"], f"{batch}-{n}-source", f"{batch}-{n}-asset"),
        )


@contextmanager
def populated_predecessor(source):
    """Restore only data into independently migrated 0096, Canon and Structured histories."""
    deploy = runpy.run_path(str(ROOT / "deploy/migrate.py"))
    owned = runpy.run_path(str(ROOT / "backend/tests/private_postgres_socket.py"))["owned_bulk_database"]
    with ExitStack() as stack:
        # Both databases and their provisioned logins belong to this source fixture.
        env = stack.enter_context(pytest.MonkeyPatch.context())
        env.setenv("KOINON_TEST_BULK_POSTGRES_URL", source.render_as_string(hide_password=False))
        target = stack.enter_context(owned("source_history_restore_"))
        engine = create_engine(target.set(drivername="postgresql+psycopg"))
        stack.callback(engine.dispose)
        with engine.connect() as db:
            for name, versions in deploy["HISTORIES"]:
                config = deploy["history_config"](name, versions, db)
                command.upgrade(
                    config,
                    "koinon_0096_folder_generations" if name == "native" else "heads",
                )
                db.commit()
        source_uri = source.set(drivername="postgresql").render_as_string(hide_password=False)
        target_uri = target.set(drivername="postgresql").render_as_string(hide_password=False)
        with psycopg.connect(source_uri) as reader, psycopg.connect(target_uri) as restore:
            reader.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            # The restore owner copies existing data, including circular references.
            # Generated columns are recomputed. Migration revisions belong to the target.
            tables = restore.execute("""
                SELECT t.schemaname,t.tablename,array_agg(a.attname ORDER BY a.attnum)
                FROM pg_tables t JOIN pg_attribute a
                  ON a.attrelid=format('%I.%I',t.schemaname,t.tablename)::regclass
                WHERE t.schemaname NOT IN ('pg_catalog','information_schema')
                  AND NOT (t.schemaname='public' AND t.tablename IN
                    ('koinon_native_version','koinon_canon_version','koinon_structured_version'))
                  AND a.attnum>0 AND NOT a.attisdropped AND a.attgenerated=''
                GROUP BY t.schemaname,t.tablename ORDER BY t.schemaname,t.tablename
            """).fetchall()
            restore.execute("SET LOCAL session_replication_role=replica")
            names = [sql.Identifier(schema, table) for schema, table, _ in tables]
            restore.execute(sql.SQL("TRUNCATE {}").format(sql.SQL(",").join(names)))
            with reader.cursor() as src, restore.cursor() as dest:
                for schema, table, columns in tables:
                    copy_table = sql.SQL("COPY {} ({})").format(
                        sql.Identifier(schema, table), sql.SQL(",").join(map(sql.Identifier, columns))
                    )
                    with (
                        src.copy(copy_table + sql.SQL(" TO STDOUT")) as outgoing,
                        dest.copy(copy_table + sql.SQL(" FROM STDIN")) as incoming,
                    ):
                        for row in outgoing:
                            incoming.write(row)
        with engine.connect() as db:
            assert db.exec_driver_sql(
                "SELECT version_num,to_regnamespace('intake_capacity') FROM koinon_native_version"
            ).one() == ("koinon_0096_folder_generations", None)
        yield target, engine


@pytest.fixture(scope="module")
def database():
    owned = runpy.run_path(str(ROOT / "backend/tests/private_postgres_socket.py"))["owned_bulk_database"]
    deploy = runpy.run_path(str(ROOT / "deploy/migrate.py"))
    with owned("source_history_") as url:
        uri = url.set(drivername="postgresql").render_as_string(hide_password=False)
        engine = create_engine(url.set(drivername="postgresql+psycopg"))
        try:
            with engine.connect() as db:
                config = deploy["history_config"]("native", ROOT / "deploy/migrations/native_versions", db)
                command.upgrade(config, "koinon_0096_folder_generations")
                db.commit()
            with psycopg.connect(uri) as db:
                seed_tenant(db, "historical")
                seed_batch(db, "historical", "original", 2)
            # An old writer can finish or roll back before the retry. No partial
            # private state or revision marker may survive a lock timeout.
            with psycopg.connect(uri) as writer:
                writer.execute("LOCK TABLE koinon_bulk_items IN ROW EXCLUSIVE MODE")
                with pytest.raises(OperationalError, match="lock timeout"):
                    deploy["migrate"](uri)
                assert writer.execute(
                    "SELECT version_num,to_regnamespace('intake_capacity') FROM koinon_native_version"
                ).fetchone() == ("koinon_0096_folder_generations", None)
            deploy["migrate"](uri)
            yield uri
        finally:
            engine.dispose()


def test_backfill_counts_manifest_items_and_preserves_quota(database):
    with psycopg.connect(database) as db:
        assert db.execute("SELECT * FROM intake_capacity.inspect_usage('historical')").fetchone() == (
            1,
            2,
            100000,
            17,
        )
        assert db.execute("SELECT * FROM intake_capacity.usage('historical','other')").fetchone() == (
            1,
            1,
            0,
            2,
            100000,
        )
        assert db.execute("SELECT intake_capacity.charge_batch('historical','original')").fetchone() == (
            False,
        )


def test_new_batch_requires_exact_charge_at_commit(database):
    tenant = uuid4().hex
    with psycopg.connect(database) as db:
        seed_tenant(db, tenant)
        db.commit()
        seed_batch(db, tenant, tenant + "b")
        with pytest.raises(psycopg.errors.CheckViolation):
            db.commit()
        assert db.execute("SELECT * FROM intake_capacity.inspect_usage(%s)", (tenant,)).fetchone() == (
            0,
            0,
            100000,
            17,
        )


def test_installed_item_policy_counts_once_and_distinguishes_exhaustion(database):
    tenant = uuid4().hex
    with psycopg.connect(database) as db, db.transaction(force_rollback=True):
        seed_tenant(db, tenant)
        assert db.execute(
            "SELECT intake_capacity.configure_retained_item_limit(2,'test budget')"
        ).fetchone() == (100000,)
        assert db.execute("SELECT intake_capacity.configure_retained_item_limit(2,'repeat')").fetchone() == (
            2,
        )
        assert db.execute(
            "SELECT previous_limit,new_limit,reason,principal=session_user FROM intake_capacity.policy_audit"
        ).fetchall() == [(100000, 2, "test budget", True)]
        seed_batch(db, tenant, "two-items", 2)
        assert db.execute("SELECT intake_capacity.charge_batch(%s,'two-items')", (tenant,)).fetchone() == (
            True,
        )
        assert db.execute("SELECT intake_capacity.charge_batch(%s,'two-items')", (tenant,)).fetchone() == (
            False,
        )
        db.execute("SELECT intake_capacity.configure_retained_item_limit(1,'lower while full')")
        with pytest.raises(psycopg.errors.CheckViolation) as exhausted, db.transaction():
            seed_batch(db, tenant, "third")
            db.execute("SELECT intake_capacity.charge_batch(%s,'third')", (tenant,))
        assert exhausted.value.diag.constraint_name == "intake_retained_item_limit"
        assert exhausted.value.diag.message_detail == "BULK_RETAINED_ITEM_LIMIT"
        assert db.execute("SELECT * FROM intake_capacity.inspect_usage(%s)", (tenant,)).fetchone() == (
            1,
            2,
            1,
            17,
        )
        db.execute("SELECT intake_capacity.configure_retained_item_limit(3,'expand')")
        seed_batch(db, tenant, "third")
        assert db.execute("SELECT intake_capacity.charge_batch(%s,'third')", (tenant,)).fetchone() == (True,)
        db.execute("SET CONSTRAINTS ALL IMMEDIATE")
        assert db.execute("SELECT * FROM intake_capacity.inspect_usage(%s)", (tenant,)).fetchone() == (
            2,
            3,
            3,
            17,
        )


def test_competing_admissions_cannot_reserve_the_same_remaining_item(database):
    tenant = uuid4().hex
    with psycopg.connect(database) as first, psycopg.connect(database) as second:
        seed_tenant(first, tenant)
        first.execute("SELECT intake_capacity.configure_retained_item_limit(1,'competing admissions')")
        for batch in ("first-writer", "second-writer"):
            seed_catalog(first, tenant, batch, 1)
        first.commit()
        try:
            seed_batch(first, tenant, "first-writer", catalog=False)
            assert first.execute(
                "SELECT intake_capacity.charge_batch(%s,'first-writer')", (tenant,)
            ).fetchone() == (True,)
            seed_batch(second, tenant, "second-writer", catalog=False)
            with pytest.raises(psycopg.errors.LockNotAvailable), second.transaction():
                second.execute("SET LOCAL lock_timeout='100ms'")
                second.execute("SELECT intake_capacity.charge_batch(%s,'second-writer')", (tenant,))
            first.commit()
            with pytest.raises(psycopg.errors.CheckViolation) as exhausted, second.transaction():
                second.execute("SELECT intake_capacity.charge_batch(%s,'second-writer')", (tenant,))
            assert exhausted.value.diag.constraint_name == "intake_retained_item_limit"
            second.rollback()
            assert second.execute(
                "SELECT * FROM intake_capacity.inspect_usage(%s)", (tenant,)
            ).fetchone() == (1, 1, 1, 17)
        finally:
            first.rollback()
            second.rollback()
            first.execute(
                "SELECT intake_capacity.configure_retained_item_limit(100000,'restore test installation')"
            )


def test_restricted_writer_cannot_release_an_ordinary_batch_or_edit_private_state(database, request):
    from psycopg import sql

    tools = runpy.run_path(str(ROOT / "backend/tests/private_postgres_socket.py"))
    role = sql.Identifier(tools["owned_bulk_role"](request, database, "capacity_writer_"))
    with psycopg.connect(database) as db:
        db.execute(sql.SQL("GRANT USAGE ON SCHEMA intake_capacity TO {}").format(role))
        db.execute(
            sql.SQL(
                "GRANT EXECUTE ON FUNCTION intake_capacity.settle_source_batch(text,text,text,text) TO {}"
            ).format(role)
        )
        db.execute(sql.SQL("SET LOCAL ROLE {}").format(role))
        for tenant, batch in (("another", "original"), ("historical", "absent"), ("historical", "original")):
            with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                db.execute(
                    "SELECT intake_capacity.settle_source_batch(%s,%s,'attempt',repeat('f',64))",
                    (tenant, batch),
                )
        for statement in (
            "SELECT intake_capacity.configure_retained_item_limit(1,'changed')",
            "SELECT intake_capacity.charge_batch('historical','original')",
            "SELECT * FROM intake_capacity.inspect_usage('historical')",
            "SELECT * FROM intake_capacity.usage('historical','other')",
            "UPDATE intake_capacity.charges SET released_attempt_id=NULL",
            "DELETE FROM intake_capacity.tenant_usage",
            "TRUNCATE intake_capacity.policy_audit",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute(statement)


def test_charge_identity_cannot_be_moved_to_another_tenant(database):
    with psycopg.connect(database) as db, db.transaction(force_rollback=True):
        seed_tenant(db, "second-tenant")
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute(
                "UPDATE intake_capacity.charges SET tenant_id='second-tenant' WHERE batch_id='original'"
            )


def test_admission_plan_reads_only_outstanding_charges(database):
    # Model the sparse ledger distribution without manufacturing public receipts.
    # Copy PostgreSQL's installed indexes and plan the installed function body.
    with psycopg.connect(database) as db, db.transaction(force_rollback=True):
        db.execute("CREATE TEMP TABLE charges (LIKE intake_capacity.charges INCLUDING ALL)")
        db.execute(
            "INSERT INTO pg_temp.charges SELECT 'finished-'||n,'historical',1,'attempt-'||n,repeat('a',64) "
            "FROM generate_series(1,20000) n"
        )
        db.execute(
            "INSERT INTO pg_temp.charges SELECT * FROM intake_capacity.charges WHERE batch_id='original'"
        )
        db.execute("CREATE TEMP TABLE batches (LIKE public.koinon_bulk_batches INCLUDING ALL)")
        db.execute("CREATE TEMP TABLE items (LIKE public.koinon_bulk_items INCLUDING ALL)")
        db.execute("""
            INSERT INTO pg_temp.batches SELECT shaped.* FROM public.koinon_bulk_batches b
            CROSS JOIN generate_series(0,20000) n CROSS JOIN LATERAL
                jsonb_populate_record(NULL::pg_temp.batches,to_jsonb(b)||jsonb_build_object(
                'id',CASE WHEN n=0 THEN 'original' ELSE 'finished-'||n END,
                'key_hash',n::text,'submitted',true)) shaped WHERE b.id='original'
        """)
        db.execute("""
            INSERT INTO pg_temp.items SELECT shaped.* FROM public.koinon_bulk_items i
            CROSS JOIN generate_series(0,20000) n CROSS JOIN LATERAL
                jsonb_populate_record(NULL::pg_temp.items,to_jsonb(i)||jsonb_build_object(
                'batch_id',CASE WHEN n=0 THEN 'original' ELSE 'finished-'||n END,'id','item-'||n,
                'source_id','source-'||n,'asset_id','asset-'||n,
                'status',CASE WHEN n=0 THEN 'queued' ELSE 'failed' END)) shaped WHERE i.id='original-0'
        """)
        db.execute("ANALYZE pg_temp.charges, pg_temp.batches, pg_temp.items")
        body = db.execute(
            "SELECT prosrc FROM pg_proc WHERE oid='intake_capacity.usage(text,text)'::regprocedure"
        ).fetchone()[0]
        body = body.replace("intake_capacity.charges", "pg_temp.charges")
        body = body.replace("public.koinon_bulk_batches", "pg_temp.batches")
        body = body.replace("public.koinon_bulk_items", "pg_temp.items")
        db.execute(
            "PREPARE capacity_probe(text,text) AS "
            + body.replace("p_tenant", "$1").replace("p_subject", "$2")
        )
        db.execute("SET LOCAL plan_cache_mode=force_generic_plan")
        assert db.execute("EXECUTE capacity_probe('historical','author')").fetchone()[:3] == (1, 1, 1)
        plan = db.execute(
            "EXPLAIN (ANALYZE,FORMAT JSON) EXECUTE capacity_probe('historical','author')"
        ).fetchone()[0][0]["Plan"]
        pending = [plan]
        scanned = {}
        while pending:
            node = pending.pop()
            relation = node.get("Relation Name")
            if relation in {"charges", "batches", "items"}:
                assert node["Node Type"] in {"Index Scan", "Index Only Scan"} and node["Actual Rows"] == 1
                scanned[relation] = node["Index Name"]
            pending.extend(node.get("Plans", ()))
        assert scanned.keys() == {"charges", "batches", "items"}
        predicate = db.execute(
            "SELECT pg_get_expr(indpred,indrelid) FROM pg_index WHERE indexrelid=to_regclass('pg_temp.'||%s)",
            (scanned["charges"],),
        ).fetchone()[0]
        assert predicate == "(released_attempt_id IS NULL)"


def test_pending_recovery_belongs_to_its_upload_batch(database):
    with psycopg.connect(database) as db, db.transaction(force_rollback=True):
        seed_tenant(db, "other-upload")
        seed_batch(db, "other-upload", "unrelated")
        db.execute("SELECT intake_capacity.charge_batch('other-upload','unrelated')")
        db.execute(
            "INSERT INTO koinon_bulk_uploads(id,item_id,key_hash,object_key,status,permit_held,created_at) "
            "VALUES ('writer','original-0','upload-key','staging/file','uploading',true,now())"
        )
        statement = (
            "INSERT INTO koinon_bulk_recoveries(id,batch_id,upload_id,key_hash,request_hash,fenced_revision,"
            "generation,owner_hash,lease_until,permit_held,completed) "
            "VALUES ('recovery',%s,'writer','key','hash',1,1,'owner',now(),true,false)"
        )
        with pytest.raises(psycopg.errors.CheckViolation, match="another batch"), db.transaction():
            db.execute(statement, ("unrelated",))
        db.execute(statement, ("original",))
        assert db.execute("SELECT batch_id FROM koinon_bulk_recoveries WHERE id='recovery'").fetchone() == (
            "original",
        )
