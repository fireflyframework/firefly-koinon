# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Check durable folder operations against the deployed PostgreSQL histories."""

import runpy
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def database():
    owned = runpy.run_path(str(ROOT / "backend/tests/private_postgres_socket.py"))[
        "owned_bulk_database"
    ]
    with owned("paused_store_") as url:
        uri = url.set(drivername="postgresql").render_as_string(hide_password=False)
        runpy.run_path(str(ROOT / "deploy/migrate.py"))["migrate"](uri)
        yield uri


def test_missing_operation_never_issues_a_claim(database):
    with psycopg.connect(database) as db:
        assert db.execute(
            "SELECT koinon_adoption.claim_operation(%s)", (uuid4(),)
        ).fetchone() == (None,)


def test_runtime_requires_a_verified_paused_mapping_to_start(database):
    with psycopg.connect(database) as db, pytest.raises(psycopg.errors.CheckViolation):
        db.execute(
            "SELECT koinon_adoption.start_operation('tenant','owner','missing',%s,%s,%s,'{}',10,3600)",
            (uuid4(), uuid4(), "a" * 64),
        )


@pytest.fixture
def pending_operation(database):
    # Only the migration owner may seed a sealed manifest. All claims below use the real role functions.
    mapping = str(uuid4())
    with psycopg.connect(database) as db:
        db.execute(
            "INSERT INTO koinon_adoption.operation_epochs VALUES('tenant',%s,12)",
            (mapping,),
        )
        opid = db.execute(
            "INSERT INTO koinon_adoption.operations(tenant_id,owner_id,mapping_id,client_key,session_hash,"
            "validation_id,initial_validation,validated_request,authority_sha256,manifest_sha256,baseline,request,population_epoch,scan_bound,"
            "state,expires_at,total,inspected,sealed) VALUES('tenant','owner',%s,%s,'browser',%s,%s,'request','auth','manifest',"
            "'{}','{}',12,20,'verifying',now()+interval '1 hour',3,3,true) RETURNING id",
            (mapping, uuid4(), uuid4(), uuid4()),
        ).fetchone()[0]
        db.execute(
            "INSERT INTO koinon_adoption.operation_items(operation_id,object_id) "
            "SELECT %s,id FROM unnest(ARRAY['a','b','c']) id",
            (opid,),
        )
    try:
        yield opid
    finally:
        with psycopg.connect(database) as db:
            db.execute(
                "UPDATE koinon_adoption.operation_slots SET expires_at='-infinity' WHERE operation_id=%s",
                (opid,),
            )


def claim(db, operation):
    return db.execute(
        "SELECT koinon_adoption.claim_operation(%s)", (operation,)
    ).fetchone()[0]


def test_concurrent_admission_serializes_the_same_tenant(database, pending_operation):
    admit = "SELECT koinon_adoption.check_operation_capacity(%s,%s,%s,%s)"
    with psycopg.connect(database) as first, psycopg.connect(database) as second:
        # A different owner must still share the tenant quota in the admission transaction.
        first.execute(admit, ("tenant", "other", 20, 20))
        second.execute("SET LOCAL statement_timeout='150ms'")
        with pytest.raises(psycopg.errors.QueryCanceled), second.transaction():
            second.execute(admit, ("tenant", "owner", 20, 20))
        second.execute(admit, ("separate-tenant", "owner", 1, 1))
        with pytest.raises(psycopg.errors.TooManyConnections), first.transaction():
            first.execute(admit, ("tenant", "owner", 20, 1))


def test_two_slots_and_monotonic_lease_fence(database, pending_operation):
    with psycopg.connect(database, autocommit=True) as db:
        first = claim(db, pending_operation)
        second = claim(db, pending_operation)
        assert first["object_id"] != second["object_id"]
        assert claim(db, pending_operation) is None
        # Simulate the previous worker's lease timeout on both persistent scheduling records.
        db.execute(
            "UPDATE koinon_adoption.operation_slots SET expires_at=now() WHERE operation_id=%s AND object_id=%s",
            (pending_operation, first["object_id"]),
        )
        db.execute(
            "UPDATE koinon_adoption.operation_items SET available_at='-infinity' WHERE operation_id=%s AND object_id=%s",
            (pending_operation, first["object_id"]),
        )
        with psycopg.connect(database) as replacement:
            again = claim(replacement, pending_operation)
            assert (again["object_id"], again["lease"]) == (
                first["object_id"],
                first["lease"] + 1,
            )
        assert db.execute(
            "SELECT koinon_adoption.fail_operation_item(%s,%s,%s,'changed')",
            (pending_operation, first["object_id"], first["lease"]),
        ).fetchone() == (None,)
        stopped = db.execute(
            "SELECT koinon_adoption.fail_operation_item(%s,%s,%s,'denied')",
            (pending_operation, again["object_id"], again["lease"]),
        ).fetchone()[0]
        assert (stopped["state"], stopped["object_id"], stopped["failed"]) == (
            "access_required",
            "a",
            1,
        )
        assert claim(db, pending_operation) is None


def test_local_invalidation_and_expiry_fence_active_work(database, pending_operation):
    with psycopg.connect(database) as db:
        offered = claim(db, pending_operation)
        for mutation in (
            (
                "UPDATE koinon_adoption.operation_epochs SET generation=generation+1 WHERE mapping_id="
                "(SELECT mapping_id FROM koinon_adoption.operations WHERE id=%s)"
            ),
            "UPDATE koinon_adoption.operations SET expires_at=now() WHERE id=%s",
        ):
            with db.transaction(force_rollback=True):
                db.execute(mutation, (pending_operation,))
                assert claim(db, pending_operation) is None
                assert db.execute(
                    "SELECT koinon_adoption.operation_live_lease(%s,%s,%s)",
                    (pending_operation, offered["object_id"], offered["lease"]),
                ).fetchone() == (False,)


def test_retry_has_a_due_time_and_keeps_other_members_available(
    database, pending_operation
):
    with psycopg.connect(database) as db:
        first = claim(db, pending_operation)
        response = db.execute(
            "SELECT koinon_adoption.fail_operation_item(%s,%s,%s,'retryable')",
            (pending_operation, first["object_id"], first["lease"]),
        ).fetchone()[0]
        assert (response["state"], response["failed"]) == ("verifying", 0)
        assert claim(db, pending_operation)["object_id"] != first["object_id"]
        assert db.execute(
            "SELECT available_at>clock_timestamp() FROM koinon_adoption.operation_items "
            "WHERE (operation_id,object_id)=(%s,%s)",
            (pending_operation, first["object_id"]),
        ).fetchone() == (True,)


def test_unprivileged_role_cannot_attest_or_read_private_records(database):
    from psycopg import sql

    role = "paused_acl_" + uuid4().hex[:12]
    privileged_functions = (
        "replay_operation(text,text,text,uuid,text,uuid,integer,jsonb)",
        "operation_observation(uuid,text,bigint)",
        "operation_candidate(uuid,text,bigint)",
        "current_operation_candidate(uuid,text)",
        "finish_operation_item(uuid,text,bigint,jsonb,jsonb,text,text,text,bigint,timestamptz)",
        "consume_operation(uuid,text,text,text,uuid,text,jsonb,text)",
    )
    with psycopg.connect(database) as db, db.transaction(force_rollback=True):
        db.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
        for signature in privileged_functions:
            assert db.execute(
                "SELECT has_function_privilege(%s,%s,'EXECUTE')",
                (role, "koinon_adoption." + signature),
            ).fetchone() == (False,)
        rows = db.execute(
            "SELECT has_table_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE') "
            "FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='koinon_adoption' AND c.relkind='r' AND c.relname LIKE 'operation%%'",
            (role,),
        ).fetchall()
        assert rows and all(row == (False,) for row in rows)
        # Direct role grants cannot overwrite immutable evidence.
        db.execute(
            sql.SQL("GRANT USAGE ON SCHEMA koinon_adoption TO {}").format(
                sql.Identifier(role)
            )
        )
        db.execute(
            sql.SQL("GRANT DELETE ON koinon_adoption.operation_receipts TO {}").format(
                sql.Identifier(role)
            )
        )
        db.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute("DELETE FROM koinon_adoption.operation_receipts")


def test_scheduling_indices_find_work_among_completed_items(
    database, pending_operation
):
    with psycopg.connect(database) as db, db.transaction(force_rollback=True):
        db.execute(
            "INSERT INTO koinon_adoption.operation_items(operation_id,object_id,verified) "
            "SELECT %s,'history-'||n,true FROM generate_series(1,20000) n",
            (pending_operation,),
        )
        db.execute("ANALYZE koinon_adoption.operation_items")
        plan = db.execute(
            "EXPLAIN(ANALYZE,BUFFERS,FORMAT JSON) SELECT object_id FROM koinon_adoption.operation_items "
            "WHERE operation_id=%s AND NOT verified AND available_at<=clock_timestamp() "
            "ORDER BY available_at,object_id LIMIT 1 FOR UPDATE",
            (pending_operation,),
        ).fetchone()[0][0]["Plan"]
        nodes = [plan]
        for node in nodes:
            nodes.extend(node.get("Plans", []))
        scan = next(
            node for node in nodes if node.get("Index Name") == "operation_pending"
        )
        assert scan["Actual Rows"] == 1
        assert scan["Shared Hit Blocks"] < 20


def test_scheduler_rotates_between_tenants_before_returning_to_the_same_tenant(
    database,
):
    tenants = ["fair-" + str(uuid4()), "fair-" + str(uuid4())]
    with psycopg.connect(database) as db, db.transaction(force_rollback=True):
        # Isolate this scheduler from earlier, privately seeded tasks.
        db.execute(
            "UPDATE koinon_adoption.operations SET state='canceled' WHERE state IN ('enumerating','verifying')"
        )
        for tenant, count in zip(tenants, [3, 1], strict=True):
            for ordinal in range(count):
                mapping = str(ordinal)
                db.execute(
                    "INSERT INTO koinon_adoption.operation_epochs VALUES(%s,%s,0)",
                    (tenant, mapping),
                )
                db.execute(
                    "INSERT INTO koinon_adoption.operations(tenant_id,owner_id,mapping_id,client_key,session_hash,"
                    "validation_id,initial_validation,validated_request,authority_sha256,manifest_sha256,baseline,request,"
                    "population_epoch,scan_bound,expires_at) VALUES(%s,'owner',%s,%s,'browser',%s,%s,'request','auth','manifest',"
                    "'{}','{}',0,1024,now()+interval '1 hour')",
                    (tenant, mapping, uuid4(), uuid4(), uuid4()),
                )

        def next_tenant():
            opid = db.execute("SELECT koinon_adoption.next_operation()").fetchone()[0]
            return db.execute(
                "SELECT tenant_id FROM koinon_adoption.operations WHERE id=%s", (opid,)
            ).fetchone()[0]

        assert {next_tenant(), next_tenant()} == set(tenants)


def test_expired_runner_work_is_removed_from_the_dispatch_queue(
    database, pending_operation
):
    with psycopg.connect(database) as db, db.transaction(force_rollback=True):
        db.execute(
            "UPDATE koinon_adoption.operations SET state='canceled' WHERE id<>%s",
            (pending_operation,),
        )
        db.execute(
            "UPDATE koinon_adoption.operations SET expires_at=now() WHERE id=%s",
            (pending_operation,),
        )
        assert (
            db.execute("SELECT koinon_adoption.next_operation()").fetchone()[0]
            == pending_operation
        )
        assert db.execute("SELECT koinon_adoption.next_operation()").fetchone() == (
            None,
        )
        assert db.execute(
            "SELECT state FROM koinon_adoption.operations WHERE id=%s",
            (pending_operation,),
        ).fetchone() == ("expired",)


def test_replay_recovers_the_original_scoped_command_without_a_live_validation(
    database, pending_operation
):
    from psycopg.types.json import Jsonb

    replay = "SELECT koinon_adoption.replay_operation(%s,%s,%s,%s,%s,%s,%s,%s)"
    processing = {
        "kind": "by_file_type",
        "routing_revision": "a" * 64,
        "included_formats": [".pdf"],
    }
    selection = {"root_id": "folder", "processing_policy": processing}
    accepted = {
        **selection,
        "processing_policy": {**processing, "available_formats": [".pdf", ".xlsx"]},
    }
    with psycopg.connect(database) as db, db.transaction(force_rollback=True):
        mapping, client, initial = db.execute(
            "UPDATE koinon_adoption.operations SET baseline='{\"mapping_revision\":7}',"
            "request=%s WHERE id=%s RETURNING mapping_id,client_key,initial_validation",
            (Jsonb(accepted), pending_operation),
        ).fetchone()
        db.execute(
            "INSERT INTO lattice_tenants(id,name,created_at) VALUES('tenant','Replay',now())"
        )
        db.execute(
            "INSERT INTO koinon_content_connections(id,tenant_id,owner,provider,status,revision,config_fingerprint,"
            "scopes,created_at,updated_at) VALUES('source','tenant','owner','google_drive','pending',1,'f','[]',now(),now())"
        )
        db.execute(
            "INSERT INTO koinon_content_mappings(id,tenant_id,owner,connection_id,provider,external_subject,issuer,"
            "config_fingerprint,drive_id,root_id,workspace_id,project_id,parent_id,request_json,request_sha256,"
            "status,revision,reviewed_at,created_at,updated_at) VALUES(%s,'tenant','owner','source','google_drive',"
            "'subject','issuer','f','drive','folder','space','project','parent','{}','f','paused',7,now(),now(),now())",
            (mapping,),
        )
        db.execute(
            "INSERT INTO lattice_memberships(id,subject,tenant_id,role,active,created_at) "
            "VALUES('membership','owner','tenant','editor',true,now())"
        )
        args = (
            "tenant",
            "owner",
            mapping,
            client,
            "browser",
            initial,
            7,
            Jsonb(selection),
        )
        status = db.execute(replay, args).fetchone()[0]
        assert (status["operation_id"], status["state"]) == (
            str(pending_operation),
            "verifying",
        )

        for index, other in [
            (0, "another-tenant"),
            (1, "other-owner"),
            (2, "other-mapping"),
            (3, uuid4()),
        ]:
            assert db.execute(
                replay, (*args[:index], other, *args[index + 1 :])
            ).fetchone() == (None,)
        for index, other in [
            (5, uuid4()),
            (6, 8),
            (7, Jsonb({**selection, "root_id": "changed"})),
            (
                7,
                Jsonb(
                    {
                        **selection,
                        "processing_policy": {
                            **processing,
                            "included_formats": [".xlsx"],
                        },
                    }
                ),
            ),
        ]:
            with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                db.execute(replay, (*args[:index], other, *args[index + 1 :]))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute(replay, (*args[:4], "other-session", *args[5:]))
        db.execute(
            "UPDATE koinon_adoption.operations SET expires_at=now() WHERE id=%s",
            (pending_operation,),
        )
        assert db.execute(replay, args).fetchone()[0]["state"] == "expired"
        db.execute("UPDATE lattice_memberships SET active=false WHERE id='membership'")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute(replay, args)


def test_recovery_migrates_an_existing_operation_history_in_place():
    from alembic import command
    from sqlalchemy import create_engine

    owned = runpy.run_path(str(ROOT / "backend/tests/private_postgres_socket.py"))[
        "owned_bulk_database"
    ]
    config = runpy.run_path(str(ROOT / "deploy/migrate.py"))["history_config"]
    with owned("replay_history_") as url:
        engine = create_engine(url.set(drivername="postgresql+psycopg"))
        try:
            with engine.connect() as db:
                native = config(
                    "native", ROOT / "deploy/migrations/native_versions", db
                )
                command.upgrade(native, "koinon_0094_paused_operation")
                db.exec_driver_sql(
                    "INSERT INTO koinon_adoption.operation_epochs VALUES('tenant','folder',0)"
                )
                db.exec_driver_sql("""
                    INSERT INTO koinon_adoption.operations
                        (tenant_id,owner_id,mapping_id,client_key,session_hash,validation_id,initial_validation,
                         validated_request,authority_sha256,manifest_sha256,baseline,request,population_epoch,
                         scan_bound,state,expires_at)
                    SELECT 'tenant','owner','folder',gen_random_uuid(),'browser',gen_random_uuid(),gen_random_uuid(),
                        'request','auth','manifest','{"mapping_revision":1}','{}',0,1024,'canceled',now()
                    FROM generate_series(1,12000)
                """)
                db.exec_driver_sql("ANALYZE koinon_adoption.operations")
                db.commit()
                heap = db.exec_driver_sql(
                    "SELECT pg_relation_filenode('koinon_adoption.operations')"
                ).scalar_one()
                key = db.exec_driver_sql(
                    "SELECT client_key FROM koinon_adoption.operations LIMIT 1"
                ).scalar_one()
                command.upgrade(native, "koinon_0095_start_recovery")
                assert (
                    db.exec_driver_sql(
                        "SELECT pg_relation_filenode('koinon_adoption.operations')"
                    ).scalar_one()
                    == heap
                )
                assert (
                    db.exec_driver_sql(
                        "SELECT count(*) FROM koinon_adoption.operations"
                    ).scalar_one()
                    == 12000
                )
                plan = db.exec_driver_sql(
                    """
                    EXPLAIN (ANALYZE, FORMAT JSON) SELECT * FROM koinon_adoption.operations
                    WHERE (tenant_id,owner_id,mapping_id,client_key)=('tenant','owner','folder',%s)
                """,
                    (key,),
                ).scalar_one()[0]["Plan"]
                assert plan["Node Type"] == "Index Scan" and plan["Actual Rows"] == 1
                assert all(
                    column in plan["Index Cond"]
                    for column in ("tenant_id", "owner_id", "mapping_id", "client_key")
                )
        finally:
            engine.dispose()
