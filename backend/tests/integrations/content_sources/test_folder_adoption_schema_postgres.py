# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Database boundaries for admitting a retained publication under a new folder policy."""

from copy import deepcopy

import psycopg
import pytest
import test_source_publication_baselines_postgres as publication_fixture
from test_publication_adoption_postgres import retained_pdf as retained_pdf
from test_source_concurrency_postgres import source_sessions as source_sessions
from test_source_migration_postgres import source_database as source_database

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def seed_historical_folder_kind(monkeypatch):
    seed = publication_fixture.policy

    def folder_policy(connection, mapping="mapping", **values):
        values["policy_json"] = {**(values.get("policy_json") or {}), "root_kind": "folder"}
        return seed(connection, mapping, **values)

    monkeypatch.setattr(publication_fixture, "policy", folder_policy)


async def test_runtime_cannot_supply_its_own_verification_or_adoption(source_sessions, source_database):
    _, uri = source_sessions
    _, runtime, _ = source_database
    with psycopg.connect(uri) as db:
        for relation in ("koinon_adoption.verifications", "koinon_adoption.publications"):
            installed, writable = db.execute(
                "SELECT to_regclass(%s),has_table_privilege(%s,to_regclass(%s),'INSERT')",
                (relation, runtime, relation),
            ).fetchone()
            assert installed, "adoption needs a private durable authority boundary"
            assert writable is False


def verify(db, identity="witness", *, as_role=None, **changes):
    """Act as a verifier only in the isolated database to exercise the primary contract."""
    from psycopg import sql

    original = db.execute(
        "SELECT public.koinon_adoption_producer(tenant_id,mapping_id,id,published_local_revision) "
        "FROM koinon_content_objects WHERE id='origin'"
    ).fetchone()[0]
    storage = db.execute(
        "SELECT encode(sha256(convert_to(jsonb_build_array(1,r.route,"
        "v.endpoint,v.namespace,v.key,v.version_id)"
        "::text,'UTF8')),'hex') FROM koinon_content_original_versions v "
        "JOIN koinon_content_original_reservations r USING (attempt_id) WHERE v.attempt_id='attempt'"
    ).fetchone()[0]
    values = dict(
        id=identity,
        tenant_id="retained",
        mapping_id="mapping",
        object_id="origin",
        run_id="structure",
        worker_id="structure-worker",
        job_attempt=1,
        effective_revision=original["effective_revision"],
        attempt_id=original["attempt_id"],
        remote_version=original["remote_version"],
        sha256=original["sha256"],
        size_bytes=original["size_bytes"],
        native_domain=original["native_domain"],
        native_version_id=original["native_version_id"],
        storage_sha256=storage,
        completeness_id="test-native-attestation",
        completeness_sha256="9" * 64,
        authority_sha256="8" * 64,
    )
    values.update(changes)
    if as_role:
        db.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(as_role)))
    return db.execute(
        sql.SQL(
            "INSERT INTO koinon_adoption.verifications ({}) VALUES ({}) RETURNING verification_sha256"
        ).format(
            sql.SQL(",").join(map(sql.Identifier, values)),
            sql.SQL(",").join(sql.Placeholder() for _ in values),
        ),
        list(values.values()),
    ).fetchone()[0]


@pytest.mark.parametrize("retained_pdf", ["Report.pdf"], indirect=True)
async def test_verification_checks_retained_bytes_storage_native_identity_and_catalog(retained_pdf):
    _, uri, _, _ = retained_pdf
    with psycopg.connect(uri) as db:
        digest = verify(db)
        assert len(digest) == 64
        assert verify(db, "retry") == digest
        assert verify(db, "different-fence", completeness_sha256="7" * 64) != digest
        for change in (
            {"sha256": "1" * 64},
            {"size_bytes": 8},
            {"storage_sha256": "1" * 64},
            {"native_version_id": "unrelated"},
            {"object_id": "other"},
            {"authority_sha256": "bad"},
            {"verification_sha256": "2" * 64},
        ):
            with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                verify(db, "mismatch", **change)
        for statement in (
            "UPDATE koinon_adoption.verifications SET native_version_id='elsewhere' WHERE id='witness'",
            "DELETE FROM koinon_adoption.verifications WHERE id='witness'",
            "TRUNCATE koinon_adoption.verifications CASCADE",
        ):
            with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                db.execute(statement)
        db.execute("UPDATE lattice_catalog SET name='Changed by the owner' WHERE id='fresh-asset'")
        with pytest.raises(psycopg.errors.CheckViolation, match="catalog vector"), db.transaction():
            verify(db, "local-edit")


@pytest.mark.parametrize("retained_pdf", ["Report.pdf"], indirect=True)
async def test_legacy_work_and_a_previous_transaction_cannot_consume_the_witness(retained_pdf):
    _, uri, _, _ = retained_pdf
    with psycopg.connect(uri) as db:
        verify(db)
        admit = (
            "SELECT koinon_adoption.admit('witness','work',"
            "'structure-observation','structure','structure-worker',1)"
        )
        with pytest.raises(psycopg.errors.CheckViolation, match="admitted work"), db.transaction():
            db.execute(admit)
        db.commit()
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="current fenced verification"),
            db.transaction(),
        ):
            db.execute(admit)
        assert db.execute("SELECT count(*) FROM koinon_adoption.publications").fetchone() == (0,)


def pause_legacy_folder(db, *, selected=None):
    from test_folder_processing_schema_postgres import accepted_request

    request = accepted_request() if selected is None else deepcopy(selected)
    if selected is None:
        processor = "6" * 64
        request["processing_policy"]["processor_revisions"]["document"] = processor
        request["processing_policy"]["routes"][0]["processor_revision"] = processor
    db.execute("UPDATE koinon_content_sync_runs SET status='succeeded' WHERE id='structure'")
    root_id = db.execute(
        "UPDATE koinon_content_mappings SET status='paused' WHERE id='mapping' RETURNING root_id"
    ).fetchone()[0]
    request.update(
        connection_id="connection",
        drive_id="drive",
        root_id=root_id,
        destination=dict(workspace_id="workspace", project_id="project", parent_id="folder"),
        excluded_ids=[],
    )
    db.execute(
        "UPDATE koinon_content_sync_states SET revision=revision+1,"
        "enabled=false,next_run_at=NULL WHERE mapping_id='mapping'"
    )
    db.commit()
    return request


def upgrade_and_resume(db, *, selected=None):
    """Complete a genuine review and atomic acceptance before an explicit resume."""
    from uuid import uuid4

    from psycopg.types.json import Jsonb
    from test_folder_processing_schema_postgres import resolution

    request = pause_legacy_folder(db, selected=selected)
    processor = request["processing_policy"]["processor_revisions"]["document"]
    paused = dict(run_id=None, worker_id=None, job_attempt=None)
    verify(db, "review-witness", **paused)
    population = "SELECT koinon_adoption.population('retained','issuer|alice','mapping',%s,100)"
    review = db.execute(population, (Jsonb(request),)).fetchone()[0]
    assert review["retained_count"] == 1
    for changes in (
        {"root_id": "other"},
        {"excluded_ids": ["remote-file"]},
        {"excluded_ids": [request["root_id"]]},
    ):
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute(population, (Jsonb({**request, **changes}),))
    db.execute(
        "INSERT INTO koinon_content_policies SELECT (jsonb_populate_record(NULL::koinon_content_policies,"
        "to_jsonb(p)||%s::jsonb)).* FROM koinon_content_policies p WHERE id='policy-mapping'",
        (
            Jsonb(
                dict(
                    id="updated-policy",
                    revision=2,
                    mapping_revision=2,
                    schema_version=2,
                    api_version=2,
                    review_id="updated-review",
                    accepted_by=None,
                    accepted_session_hash=None,
                    accepted_operation_id=None,
                    accepted_at=None,
                    policy_json={
                        "api_version": 2,
                        "request": request,
                        "root_kind": "folder",
                        "preview_complete": True,
                        "preview_collisions": 0,
                        "adoption_review": review,
                        "processing_revision": request["processing_policy"]["processing_revision"],
                    },
                )
            ),
        ),
    )
    db.commit()
    authorize = (
        "SELECT koinon_adoption.authorize_upgrade('retained','issuer|alice','mapping','updated-policy',100)"
    )
    with pytest.raises(psycopg.errors.CheckViolation, match="retained population"), db.transaction():
        db.execute(authorize)
    with pytest.raises(psycopg.errors.CheckViolation, match="review changed"), db.transaction():
        verify(db, "changed-native-seal", completeness_sha256="e" * 64, **paused)
        db.execute(authorize)
    with pytest.raises(psycopg.errors.CheckViolation, match="atomically accept"), db.transaction():
        verify(db, "abandoned", **paused)
        db.execute(authorize)
        db.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert db.execute(
        "SELECT schema_version,status FROM koinon_content_mappings WHERE id='mapping'"
    ).fetchone() == (1, "paused")
    verify(db, "apply-witness", **paused)
    db.execute(authorize)
    with pytest.raises(psycopg.errors.ForeignKeyViolation, match="identity is immutable"), db.transaction():
        db.execute(
            "UPDATE koinon_content_mappings SET schema_version=2,revision=2,"
            "request_json=%s,issuer='elsewhere' WHERE id='mapping'",
            (Jsonb(request),),
        )
    db.execute(
        "UPDATE koinon_content_mappings SET revision=2,schema_version=2,request_json=%s WHERE id='mapping'",
        (Jsonb(request),),
    )
    operation, receipt = str(uuid4()), str(uuid4())
    db.execute(
        "UPDATE koinon_content_policies SET accepted_by=owner,"
        "accepted_session_hash=%s,accepted_operation_id=%s,"
        "accepted_at=now() WHERE id='updated-policy'",
        ("4" * 64, operation),
    )
    db.execute(
        "INSERT INTO koinon_content_policy_operations SELECT (jsonb_populate_record("
        "NULL::koinon_content_policy_operations,to_jsonb(op)||%s::jsonb||jsonb_build_object('result_json',"
        "op.result_json::jsonb||%s::jsonb))).* FROM "
        "koinon_content_policy_operations op WHERE policy_id='policy-mapping'",
        (
            Jsonb(
                dict(
                    id=receipt,
                    operation_id=operation,
                    policy_id="updated-policy",
                    api_version=2,
                    expected_policy_revision=2,
                    result_policy_revision=2,
                )
            ),
            Jsonb(
                dict(
                    schema="koinon.source-policy-operation.v2",
                    receipt_id=receipt,
                    operation_id=operation,
                    policy_id="updated-policy",
                    expected_policy_revision=2,
                    result_policy_revision=2,
                )
            ),
        ),
    )
    db.execute(
        "UPDATE koinon_content_sync_states SET revision=revision+1,accepted_policy_id='updated-policy' "
        "WHERE mapping_id='mapping'"
    )
    db.execute("SET CONSTRAINTS ALL IMMEDIATE")
    with pytest.raises(psycopg.errors.CheckViolation, match="separate transaction"), db.transaction():
        db.execute("UPDATE koinon_content_mappings SET status='active' WHERE id='mapping'")
    with pytest.raises(psycopg.errors.CheckViolation, match="separate transaction"), db.transaction():
        db.execute(
            "UPDATE koinon_content_sync_states SET revision=revision+1,enabled=true "
            "WHERE mapping_id='mapping'"
        )
    db.commit()
    db.execute("UPDATE koinon_content_mappings SET status='active' WHERE id='mapping'")
    db.execute(
        "UPDATE koinon_content_sync_states SET revision=revision+1,"
        "enabled=true,next_run_at=now() WHERE mapping_id='mapping'"
    )
    db.execute("UPDATE koinon_content_objects SET generation=2,mapping_revision=2 WHERE id='origin'")
    resolution(
        db,
        mapping_id="mapping",
        object_id="origin",
        generation=2,
        policy_id="updated-policy",
        policy_revision=2,
        routing_revision=request["processing_policy"]["routing_revision"],
        processing_revision=processor,
    )
    db.execute(
        "INSERT INTO lattice_jobs SELECT (jsonb_populate_record(NULL::lattice_jobs,to_jsonb(j)||"
        "%s::jsonb)).* FROM lattice_jobs j WHERE id='job-structure'",
        (Jsonb(dict(id="updated-job", idempotency_key="updated-job")),),
    )
    db.execute(
        "INSERT INTO koinon_content_sync_runs SELECT (jsonb_populate_record(NULL::koinon_content_sync_runs,"
        "to_jsonb(r)||%s::jsonb)).* FROM koinon_content_sync_runs r WHERE id='structure'",
        (
            Jsonb(
                dict(
                    id="updated-run",
                    job_id="updated-job",
                    policy_id="updated-policy",
                    mapping_revision=2,
                    operation_id="updated-run",
                    status="queued",
                    page_sequence=0,
                    telemetry_revision=0,
                    source_checked_at=None,
                    source_check_kind=None,
                    completion_outcome=None,
                    completion_evidence_version=None,
                    finished_at=None,
                    processing_revision=request["processing_policy"]["processing_revision"],
                )
            ),
        ),
    )
    db.execute(
        "INSERT INTO koinon_content_sync_work SELECT (jsonb_populate_record(NULL::koinon_content_sync_work,"
        "to_jsonb(w)||%s::jsonb)).* FROM koinon_content_sync_work w WHERE id='work'",
        (
            Jsonb(
                dict(
                    id="updated-work",
                    generation=2,
                    attempt_id=None,
                    processing_resolution_id="resolution",
                    status="admitted",
                    error_code=None,
                )
            ),
        ),
    )
    db.execute(
        "INSERT INTO koinon_content_sync_observations SELECT "
        "(jsonb_populate_record(NULL::koinon_content_sync_observations,"
        "to_jsonb(o)||%s::jsonb)).* FROM koinon_content_sync_observations o WHERE id='structure-observation'",
        (Jsonb(dict(id="updated-observation", run_id="updated-run", work_id="updated-work", generation=2)),),
    )
    db.execute("UPDATE koinon_content_sync_runs SET status='running',page_sequence=1 WHERE id='updated-run'")
    db.commit()


@pytest.mark.parametrize("retained_pdf", ["Report.pdf"], indirect=True)
async def test_adoption_preserves_original_producer_and_excludes_a_second_producer(retained_pdf):
    _, uri, _, _ = retained_pdf
    with psycopg.connect(uri) as db:
        upgrade_and_resume(db)
        admit = (
            "SELECT koinon_adoption.admit(%s,'updated-work',"
            "'updated-observation','updated-run','structure-worker',1)"
        )
        verification = verify(db, run_id="updated-run")
        digest = db.execute(admit, ("witness",)).fetchone()[0]
        with psycopg.connect(uri) as competing:
            with pytest.raises(psycopg.errors.LockNotAvailable), competing.transaction():
                competing.execute("SET LOCAL lock_timeout='100ms'")
                verify(competing, "parallel-adoption", run_id="updated-run")
            assert competing.execute("SELECT count(*) FROM koinon_adoption.publications").fetchone() == (0,)
        db.rollback()
        assert db.execute("SELECT count(*) FROM koinon_adoption.publications").fetchone() == (0,)
        assert verify(db, run_id="updated-run") == verification
        assert db.execute(admit, ("witness",)).fetchone() == (digest,)
        db.commit()
        assert verify(db, "retry", run_id="updated-run") == verification
        assert db.execute(admit, ("retry",)).fetchone() == (digest,)
        assert db.execute(
            "SELECT work_id,generation,admission->>'verification_sha256' FROM koinon_adoption.publications"
        ).fetchall() == [("updated-work", 2, verification)]
        assert db.execute(
            "SELECT attempt_id FROM koinon_content_sync_work WHERE id='updated-work'"
        ).fetchone() == (None,)
        assert db.execute("SELECT count(*),min(generation) FROM koinon_content_imports").fetchone() == (1, 1)
        assert db.execute("SELECT count(*) FROM koinon_content_imported_versions").fetchone() == (1,)
        from psycopg.types.json import Jsonb

        db.execute(
            "INSERT INTO koinon_content_sync_observations SELECT (jsonb_populate_record("
            "NULL::koinon_content_sync_observations,to_jsonb(o)||%s::jsonb)).* "
            "FROM koinon_content_sync_observations o WHERE id='updated-observation'",
            (Jsonb(dict(id="later-observation", page_sequence=2)),),
        )
        db.execute("UPDATE koinon_content_sync_runs SET page_sequence=2 WHERE id='updated-run'")
        with pytest.raises(psycopg.errors.CheckViolation, match="admitted work"), db.transaction():
            db.execute(admit, ("retry",))
        admit = admit.replace("updated-observation", "later-observation")
        assert db.execute(admit, ("retry",)).fetchone() == (digest,)
        assert db.execute("SELECT observation_id FROM koinon_adoption.publications").fetchone() == (
            "updated-observation",
        )
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute("UPDATE koinon_content_sync_work SET attempt_id='attempt' WHERE id='updated-work'")
        verify(db, "changed", run_id="updated-run", completeness_sha256="e" * 64)
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="different retained evidence"),
            db.transaction(),
        ):
            db.execute(admit, ("changed",))


@pytest.mark.parametrize("retained_pdf", ["Report.pdf"], indirect=True)
async def test_verification_serializes_native_catalog_edits_and_policy_transition(retained_pdf):
    _, uri, _, _ = retained_pdf
    with psycopg.connect(uri) as checker, psycopg.connect(uri) as editor:
        verify(checker)
        for change in (
            "UPDATE lattice_catalog SET name='Changed during verification' WHERE id='fresh-asset'",
            "UPDATE koinon_content_mappings SET status='paused' WHERE id='mapping'",
        ):
            with pytest.raises(psycopg.errors.LockNotAvailable), editor.transaction():
                editor.execute("SET LOCAL lock_timeout='100ms'")
                editor.execute(change)
        checker.rollback()
        editor.execute("UPDATE lattice_catalog SET name='Changed after release' WHERE id='fresh-asset'")
        editor.commit()
        with pytest.raises(psycopg.errors.CheckViolation, match="catalog vector"), checker.transaction():
            verify(checker, "changed-catalog")


@pytest.mark.parametrize("retained_pdf", ["Report.pdf"], indirect=True)
async def test_population_reads_only_the_selected_mapping_index_range(retained_pdf):
    from psycopg.types.json import Jsonb

    _, uri, _, _ = retained_pdf
    with psycopg.connect(uri) as db:
        db.execute("""
            INSERT INTO koinon_content_mappings
            SELECT (jsonb_populate_record(NULL::koinon_content_mappings,
                to_jsonb(m)||'{"id":"other-mapping","status":"paused"}'::jsonb)).*
            FROM koinon_content_mappings m WHERE id='mapping'
        """)
        db.execute("""
            INSERT INTO koinon_content_objects(id,tenant_id,mapping_id,
                item_id,generation,mapping_revision,state,updated_at)
            SELECT 'bulk-'||i,'retained','other-mapping','bulk-'||i,1,1,'pending',now()
            FROM generate_series(1,12000) i
        """)
        db.execute("ANALYZE koinon_content_objects")
        plan = db.execute("""
            EXPLAIN (ANALYZE, FORMAT JSON) SELECT * FROM koinon_content_objects
            WHERE (tenant_id,mapping_id)=('retained','mapping') ORDER BY id LIMIT 101 FOR UPDATE
        """).fetchone()[0][0]["Plan"]
        nodes = [plan]
        for node in nodes:
            nodes.extend(node.get("Plans", []))
        assert any("Index" in node["Node Type"] for node in nodes), plan
        assert all(node["Node Type"] != "Seq Scan" for node in nodes), plan
        assert plan["Actual Rows"] == 1
        request = pause_legacy_folder(db)
        verify(db, "population", run_id=None, worker_id=None, job_attempt=None)
        review = db.execute(
            "SELECT koinon_adoption.population('retained','issuer|alice','mapping',%s,1)",
            (Jsonb(request),),
        ).fetchone()[0]
        assert review["retained_count"] == 1
        db.execute(
            "INSERT INTO koinon_content_objects"
            "(id,tenant_id,mapping_id,item_id,generation,mapping_revision,state,updated_at) "
            "VALUES('second','retained','mapping','uninspected',1,1,'pending',now())"
        )
        with pytest.raises(psycopg.errors.CheckViolation, match="exceeds review limit"), db.transaction():
            db.execute(
                "SELECT koinon_adoption.population('retained','issuer|alice','mapping',%s,1)",
                (Jsonb(request),),
            )


@pytest.mark.parametrize("retained_pdf", ["Report.pdf"], indirect=True)
async def test_dedicated_verifier_can_issue_a_witness_without_direct_publication_or_catalog_write(
    retained_pdf, source_database
):
    from psycopg import sql

    _, uri, _, _ = retained_pdf
    _, runtime, _ = source_database
    role = runtime + "_verifier"
    with psycopg.connect(uri) as db:
        db.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
        for grant in (
            "GRANT USAGE ON SCHEMA koinon_adoption TO {}",
            "GRANT INSERT, SELECT(verification_sha256) ON koinon_adoption.verifications TO {}",
        ):
            db.execute(sql.SQL(grant).format(sql.Identifier(role)))
        assert len(verify(db, as_role=role)) == 64
        for relation in (
            "koinon_adoption.publications",
            "koinon_adoption.upgrades",
            "public.lattice_catalog",
        ):
            assert not db.execute(
                "SELECT has_table_privilege(current_user,%s,'INSERT')", (relation,)
            ).fetchone()[0]
        db.rollback()
