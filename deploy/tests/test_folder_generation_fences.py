# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise large-folder writer generations on the three deployed PostgreSQL histories."""

import runpy
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def database():
    owned = runpy.run_path(str(ROOT / "backend/tests/private_postgres_socket.py"))[
        "owned_bulk_database"
    ]
    with owned("folder_fences_") as url:
        uri = url.set(drivername="postgresql").render_as_string(hide_password=False)
        runpy.run_path(str(ROOT / "deploy/migrate.py"))["migrate"](uri)
        yield uri


def snapshot(db, tenant="one"):
    return db.execute(
        "SELECT koinon_adoption.folder_generation(%s)", (tenant,)
    ).fetchone()[0]


def test_document_write_rollback_and_cross_tenant_isolation(database):
    with psycopg.connect(database) as db:
        before = snapshot(db)
        other = snapshot(db, "two")
        with db.transaction(force_rollback=True):
            db.execute(
                "INSERT INTO canon_revision.document_content_epochs VALUES ('one','w','s',1)"
            )
            assert snapshot(db) != before
            assert snapshot(db, "two") == other
        assert snapshot(db) == before


def test_concurrent_native_change_contends_with_final_fence(database):
    with psycopg.connect(database) as reader, psycopg.connect(database) as writer:
        snapshot(reader)
        writer.execute("SET LOCAL lock_timeout='200ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable), writer.transaction():
            writer.execute(
                "INSERT INTO canon_revision.document_content_epochs VALUES ('one','w','another',1)"
            )


def test_structured_writer_and_writer_policy_truncation_change_generation(database):
    with psycopg.connect(database) as db:
        initial = snapshot(db)
        with db.transaction(force_rollback=True):
            db.execute(
                "UPDATE structured_revision.writer_policy SET epoch=gen_random_uuid() WHERE singleton"
            )
            assert snapshot(db) != initial
        assert snapshot(db) == initial
        with db.transaction(force_rollback=True):
            db.execute("TRUNCATE canon_revision.document_content_epochs")
            assert snapshot(db) != initial
        assert snapshot(db) == initial


def test_writer_coverage_and_private_evidence(database):
    # Check the deployed catalog independently of the installer. Coverage includes
    # insert/delete, cross-tenant updates, and statement-level TRUNCATE.
    tables = [
        "koinon_content_objects",
        "koinon_content_folder_bindings",
        "koinon_content_imported_assets",
        "koinon_content_imports",
        "koinon_content_imported_versions",
        "koinon_content_publication_baselines",
        "koinon_content_publication_targets",
        "koinon_content_structure_publications",
        "koinon_content_sync_observations",
        "koinon_content_sync_work",
        "koinon_content_sync_runs",
        "koinon_content_file_processing_resolutions",
        "lattice_catalog",
        "lattice_domain_bindings",
        "flyquery_bulk_operations",
        "flyquery_datasets",
        "flyquery_files",
        "flyquery_tables",
        "flyquery_schema_snapshots",
        "flyquery_lineage_artifacts",
        "flyquery_lineage_runs",
        "flyquery_snapshot_lineage",
        "canon_revision.document_content_epochs",
    ]
    with psycopg.connect(database) as db:
        for relation in tables:
            actual = db.execute(
                "SELECT tgname FROM pg_trigger WHERE tgrelid=to_regclass(%s) AND tgenabled='O' "
                "AND tgname LIKE 'folder_generation_%%' ORDER BY tgname",
                (relation,),
            ).fetchall()
            assert [t[0] for t in actual] == [
                "folder_generation_delete",
                "folder_generation_insert",
                "folder_generation_truncate",
                "folder_generation_update",
            ], relation
        assert db.execute(
            "SELECT domain FROM koinon_adoption.folder_writer_domains ORDER BY domain"
        ).fetchall() == [("canon",), ("koinon",), ("structured",)]
        assert db.execute(
            "SELECT has_function_privilege('public','koinon_adoption.install_canon_folder_writers()','execute'), "
            "has_table_privilege('public','koinon_adoption.folder_review_transactions','insert'), "
            "has_table_privilege('public','koinon_adoption.folder_writer_epochs','update')"
        ).fetchone() == (False, False, False)


def test_barrier_uses_primary_key_with_unrelated_writer_history(database):
    with psycopg.connect(database) as db:
        db.execute(
            "INSERT INTO koinon_adoption.folder_writer_epochs SELECT 'tenant:unrelated-'||n,n "
            "FROM generate_series(1,10000) n"
        )
        snapshot(db)
        db.execute("ANALYZE koinon_adoption.folder_writer_epochs")
        plan = db.execute(
            "EXPLAIN (ANALYZE,FORMAT JSON) SELECT scope,generation FROM koinon_adoption.folder_writer_epochs "
            "WHERE scope IN ('global','tenant:one') ORDER BY scope FOR SHARE"
        ).fetchone()[0][0]["Plan"]
        assert plan["Actual Rows"] == 2
        rendered = str(plan)
        assert "folder_writer_epochs_pkey" in rendered and "Seq Scan" not in rendered


def test_nested_writers_of_the_same_tenant_commit_without_waiting_for_each_other(
    database,
):
    with psycopg.connect(database) as first, psycopg.connect(database) as nested:
        initial = snapshot(first, "nested")
        first.commit()
        first.execute(
            "INSERT INTO canon_revision.document_content_epochs VALUES ('nested','w','first',1)"
        )
        nested.execute("SET LOCAL lock_timeout='200ms'")
        nested.execute(
            "INSERT INTO canon_revision.document_content_epochs VALUES ('nested','w','second',1)"
        )
        nested.commit()
        first.rollback()
        assert snapshot(first, "nested") != initial


def enumerate_restored_folder(db):
    db.execute("SELECT set_config('app.tenant_id','retained',true)")
    opid = db.execute("""
        INSERT INTO koinon_adoption.operations(tenant_id,owner_id,mapping_id,client_key,session_hash,
            validation_id,initial_validation,validated_request,authority_sha256,manifest_sha256,baseline,
            request,population_epoch,scan_bound,expires_at) VALUES('retained','actor','mapping',
            gen_random_uuid(),'browser',gen_random_uuid(),gen_random_uuid(),'request','authority',
            'manifest','{}','{}',0,2048,now()+interval '1 hour') RETURNING id
    """).fetchone()[0]
    for _ in range(5):
        outcome = db.execute(
            "SELECT koinon_adoption.enumerate_operation(%s,256)", (opid,)
        ).fetchone()[0]
    return opid, outcome


def test_upgrade_enumerates_all_1025_preexisting_publications_without_inventing_receipts():
    from alembic import command
    from sqlalchemy import create_engine

    owned = runpy.run_path(str(ROOT / "backend/tests/private_postgres_socket.py"))[
        "owned_bulk_database"
    ]
    deploy = runpy.run_path(str(ROOT / "deploy/migrate.py"))
    with owned("legacy_folder_") as url:
        uri = url.set(drivername="postgresql").render_as_string(hide_password=False)
        engine = create_engine(url.set(drivername="postgresql+psycopg"))
        try:
            with engine.connect() as db:
                native = deploy["history_config"](
                    "native", ROOT / "deploy/migrations/native_versions", db
                )
                command.upgrade(native, "koinon_0051_audit_provenance")
                db.exec_driver_sql("""
                    INSERT INTO lattice_tenants(id,name,created_at) VALUES('retained','Retained',now());
                    INSERT INTO koinon_content_connections(id,tenant_id,owner,provider,status,revision,
                        config_fingerprint,external_subject,issuer,scopes,created_at,updated_at)
                        VALUES('connection','retained','actor','google_drive','connected',1,repeat('1',64),
                            'subject','issuer','[]',now(),now());
                    INSERT INTO koinon_content_mappings(id,tenant_id,owner,connection_id,provider,external_subject,
                        issuer,config_fingerprint,drive_id,root_id,workspace_id,project_id,parent_id,request_json,
                        request_sha256,status,revision,reviewed_at,created_at,updated_at)
                        VALUES('mapping','retained','actor','connection','google_drive','subject','issuer',repeat('1',64),
                            'drive','root','workspace','project','parent','{}',repeat('2',64),'paused',1,now(),now(),now());
                    INSERT INTO koinon_content_objects(id,tenant_id,mapping_id,item_id,generation,mapping_revision,
                        state,remote_kind,published_local_revision,updated_at)
                        SELECT 'old-'||n,'retained','mapping','file-'||n,1,1,'imported','file','prior-'||n,now()
                        FROM generate_series(1,1025) n
                """)
                db.commit()
                command.upgrade(native, "koinon_0095_start_recovery")
                db.commit()
            with psycopg.connect(uri) as prior:
                prior.execute(
                    "INSERT INTO koinon_adoption.operation_epochs VALUES('retained','mapping',0)"
                )
                old_id, limited = enumerate_restored_folder(prior)
                assert (limited["state"], limited["issue"]) == (
                    "needs_review",
                    "population_limit",
                )
            # A non-quiescent rollout fails atomically with its old schema intact.
            from sqlalchemy.exc import OperationalError

            with psycopg.connect(uri) as busy:
                busy.execute("LOCK TABLE koinon_content_imports IN ROW EXCLUSIVE MODE")
                with pytest.raises(OperationalError, match="lock timeout"):
                    deploy["migrate"](uri)
                assert busy.execute(
                    "SELECT to_regclass('koinon_adoption.folder_writer_epochs')"
                ).fetchone() == (None,)
            deploy["migrate"](uri)
            with psycopg.connect(uri) as db:
                assert db.execute(
                    "SELECT writer_generation,state FROM koinon_adoption.operations WHERE id=%s",
                    (old_id,),
                ).fetchone() == (None, "needs_review")
                # Isolate enumeration of restored legacy data from browser admission.
                opid, result = enumerate_restored_folder(db)
                assert (
                    result["sealed"],
                    result["state"],
                    result["total"],
                    result["verified"],
                ) == (
                    True,
                    "verifying",
                    1025,
                    0,
                )
                ids = {
                    row[0]
                    for row in db.execute(
                        "SELECT object_id FROM koinon_adoption.operation_items WHERE operation_id=%s",
                        (opid,),
                    )
                }
                assert ids == {f"old-{n}" for n in range(1, 1026)}
                counts = db.execute(
                    "SELECT members,receipts FROM koinon_adoption.folder_manifest_progress WHERE operation_id=%s",
                    (opid,),
                ).fetchone()
                assert counts == (1025, 0)
        finally:
            engine.dispose()


def test_structured_root_recreated_with_identical_revision_invalidates_existing_proof(
    database,
):
    from uuid import uuid4

    workspace, dataset = uuid4(), uuid4()
    insert = (
        "INSERT INTO structured_revision.dataset_roots VALUES ('workbook',%s,%s,1,1)"
    )
    delete = "DELETE FROM structured_revision.dataset_roots WHERE (tenant_id,workspace_id,dataset_id)=('workbook',%s,%s)"
    with psycopg.connect(database) as db:
        db.execute(insert, (workspace, dataset))
        epoch = snapshot(db, "workbook")
        db.commit()
        with db.transaction(force_rollback=True):
            db.execute(delete, (workspace, dataset))
            db.execute(insert, (workspace, dataset))
            assert snapshot(db, "workbook") != epoch
        assert snapshot(db, "workbook") == epoch
        db.execute(delete, (workspace, dataset))
        db.execute(insert, (workspace, dataset))
        db.commit()
        assert snapshot(db, "workbook") != epoch


def test_writer_with_older_repeatable_read_snapshot_cannot_miss_new_review(database):
    with psycopg.connect(database) as writer, psycopg.connect(database) as reader:
        writer.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        writer.execute("SELECT count(*) FROM koinon_adoption.folder_writer_domains")
        epoch = snapshot(reader, "late-review")
        reader.commit()
        writer.execute(
            "INSERT INTO canon_revision.document_content_epochs VALUES ('late-review','w','s',1)"
        )
        writer.commit()
        assert snapshot(reader, "late-review") != epoch


def test_long_idle_writer_history_is_folded_in_bounded_batches(database):
    with psycopg.connect(database) as db:
        before = snapshot(db, "busy")
        db.execute(
            "INSERT INTO koinon_adoption.folder_writer_changes(scope,writer) "
            "SELECT 'tenant:busy',n FROM generate_series(1,10000) n"
        )
        db.execute("ANALYZE koinon_adoption.folder_writer_changes")
        plan = db.execute(
            "EXPLAIN (ANALYZE,FORMAT JSON) SELECT stamp FROM koinon_adoption.folder_writer_changes "
            "WHERE scope='tenant:busy' ORDER BY stamp DESC LIMIT 1"
        ).fetchone()[0][0]["Plan"]
        assert plan["Actual Rows"] == 1 and "folder_change_by_stamp" in str(plan)
        current = snapshot(db, "busy")
        assert current != before
        assert db.execute(
            "SELECT count(*) FROM koinon_adoption.folder_writer_changes WHERE scope='tenant:busy'"
        ).fetchone() == (9968,)
        assert snapshot(db, "busy") == current
