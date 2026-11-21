# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""End-to-end primary database guards for an adopted native publication."""

import psycopg
import pytest
from psycopg import sql
from psycopg.types.json import Jsonb
from test_folder_adoption_schema_postgres import (
    retained_pdf as retained_pdf,
)
from test_folder_adoption_schema_postgres import (
    seed_historical_folder_kind as seed_historical_folder_kind,
)
from test_folder_adoption_schema_postgres import (
    source_database as source_database,
)
from test_folder_adoption_schema_postgres import (
    source_sessions as source_sessions,
)
from test_folder_adoption_schema_postgres import (
    upgrade_and_resume,
    verify,
)
from test_structure_publication_postgres import finalize

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def published_folder_placement(monkeypatch, request):
    from functools import partial

    import test_folder_processing_schema_postgres as schemas
    import test_publication_adoption_postgres as sources

    dataset = request.node.callspec.params["retained_pdf"] == "Workbook.xlsx"
    original_request = schemas.accepted_request

    def accepted_folder():
        policy = original_request()
        if dataset:
            policy["processing_policy"]["processor_revisions"]["dataset"] = "6" * 64
            policy["processing_policy"]["routes"][1]["processor_revision"] = "6" * 64
        return {**policy, "hierarchy": "flatten"}

    monkeypatch.setattr(schemas, "accepted_request", accepted_folder)
    if not dataset:
        monkeypatch.setattr(sources, "prepare", partial(sources.prepare, catalog_name="Report.pdf"))
        return
    seed = sources.prepare

    def published_workbook(connection, *, initial, current):
        for event in (initial, current):
            event["item"] = {
                **event["item"],
                "name": "Workbook.xlsx",
                "mime_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            }
        return seed(
            connection, dataset_count=2, initial=initial, current=current, catalog_name="Workbook.xlsx"
        )

    monkeypatch.setattr(sources, "prepare", published_workbook)
    monkeypatch.setattr(
        schemas, "resolution", partial(schemas.resolution, resolved_mode="dataset", resolved_format=".xlsx")
    )


def admit(db, key, observation="updated-observation", run="updated-run"):
    verify(db, key, run_id=run)
    return db.execute(
        "SELECT koinon_adoption.admit(%s,'updated-work',%s,%s,'structure-worker',1)",
        (key, observation, run),
    ).fetchone()[0]


def complete(db, digest, *, changed=False, outcome="searchable_file", run="updated-run"):
    return db.execute(
        """INSERT INTO koinon_content_sync_completion_evidence
           (tenant_id,mapping_id,run_id,work_id,object_id,generation,attempt_id,
            published_native_version_id,published_local_revision,published_sha256,outcome,changed,
            evidence_version,processing_resolution_id,resolution_sha256,publication_adoption_id,adoption_sha256)
           SELECT o.tenant_id,o.mapping_id,%s,'updated-work',o.id,o.generation,'attempt',
                  o.published_native_version_id,o.published_local_revision,o.published_sha256,%s,%s,
                  2,r.id,r.resolution_sha256,'updated-work',%s
             FROM koinon_content_objects o JOIN koinon_content_file_processing_resolutions r
               ON (r.object_id,r.generation)=(o.id,o.generation) WHERE o.id='origin'
           RETURNING attempt_id,published_native_version_id,changed""",
        (run, outcome, changed, digest),
    ).fetchone()


@pytest.mark.parametrize("retained_pdf", ["Report.pdf", "Workbook.xlsx"], indirect=True)
async def test_reuse_requires_fresh_qualified_admission_and_preserves_native_identity(retained_pdf):
    _, uri, _, _ = retained_pdf
    with psycopg.connect(uri) as db:
        upgrade_and_resume(db)
        digest = admit(db, "first-witness")
        db.commit()
        native = db.execute("SELECT native_version_id FROM koinon_content_imported_versions").fetchone()[0]
        with pytest.raises(psycopg.errors.CheckViolation, match="adopt"), db.transaction():
            complete(db, digest)
        assert admit(db, "fresh-witness") == digest
        for options in ({"changed": True}, {"outcome": "unchanged"}):
            with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                complete(db, digest, **options)
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            complete(db, "0" * 64)
        assert complete(db, digest) == ("attempt", native, False)
        # A separate run must earn its own fresh verification for a retained work ID.
        db.commit()
        another_run(db, "recheck", "updated-run")
        with pytest.raises(psycopg.errors.CheckViolation, match="adopt"), db.transaction():
            complete(db, digest, run="recheck")
        assert admit(db, "recheck-witness", "obs-recheck", "recheck") == digest
        assert complete(db, digest, run="recheck") == ("attempt", native, False)
        db.commit()
        assert db.execute("SELECT count(*) FROM koinon_content_imports").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM koinon_content_original_versions").fetchone() == (1,)

    from koinon.integrations.content_sources.mapping_repository import SourceMappingRepository

    sessions = retained_pdf[0]
    async with sessions.begin() as session:
        history = SourceMappingRepository(session=session)
        for run in ("updated-run", "recheck", "unrelated-run"):
            (item,) = await history.run_item_states("retained", "mapping", run, ("updated-work",))
            assert item.producer_attempt_id == (None if run == "unrelated-run" else "attempt")


def rename_adopted(db):
    db.execute(
        "UPDATE koinon_content_sync_work SET error_code='SOURCE_METADATA_PENDING' WHERE id='updated-work'"
    )
    operation = [
        dict(catalog_id=entry, action="rename", fields=dict(name="Renamed.pdf"))
        for entry in ("fresh-source", "fresh-asset")
    ]
    proof = db.execute(
        "SELECT koinon_begin_source_structure('updated-run','updated-work','updated-observation',"
        "'structure-worker',1,%s::json)",
        (Jsonb(operation),),
    ).fetchone()[0]
    db.execute(
        "UPDATE lattice_catalog SET name='Renamed.pdf',updated_by='issuer|alice',"
        "updated_at=clock_timestamp() WHERE id IN ('fresh-source','fresh-asset')"
    )
    assert finalize(db, proof) == proof
    return proof


@pytest.mark.parametrize("retained_pdf", ["Renamed.pdf"], indirect=True)
async def test_adopted_rename_and_subsequent_scan_bind_the_same_admission(retained_pdf):
    _, uri, _, _ = retained_pdf
    with psycopg.connect(uri) as db:
        upgrade_and_resume(db)
        digest = admit(db, "initial")
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            complete(db, digest)
        proof = rename_adopted(db)
        assert complete(db, digest, changed=True)[2] is True
        db.commit()
        binding = db.execute(
            "SELECT payload_json->'adoption' FROM koinon_content_structure_publications WHERE id=%s",
            (proof["proof_id"],),
        ).fetchone()[0]
        assert (binding["work_id"], binding["admitted_generation"], binding["policy_id"]) == (
            "updated-work",
            2,
            "updated-policy",
        )
        assert (
            binding["producer_attempt_id"],
            binding["producer_generation"],
            binding["producer_policy_id"],
        ) == ("attempt", 1, "policy-mapping")
        assert binding["adoption_sha256"] == digest
        assert admit(db, "after-rename") == digest
        db.commit()
        assert db.execute(
            "SELECT published_local_revision FROM koinon_content_objects WHERE id='origin'"
        ).fetchone() == (proof["effective_revision"],)

        another_run(db, "move", "updated-run", move=True)
        db.execute(
            "UPDATE koinon_content_sync_work SET status='admitted',error_code='SOURCE_METADATA_PENDING' "
            "WHERE id='updated-work'"
        )
        assert admit(db, "move-witness", "obs-move", "move") == digest
        move = db.execute(
            "SELECT koinon_begin_source_structure('move','updated-work','obs-move','structure-worker',1,'[]')"
        ).fetchone()[0]
        assert finalize(db, move) == move
        assert complete(db, digest, changed=True, run="move")[2] is True
        db.commit()
        proof_row = db.execute(
            "SELECT previous_publication_id,payload_json->'adoption' "
            "FROM koinon_content_structure_publications "
            "WHERE id=%s",
            (move["proof_id"],),
        ).fetchone()
        assert proof_row == (proof["proof_id"], binding)
        assert db.execute(
            "SELECT remote_parent_id FROM koinon_content_objects WHERE id='origin'"
        ).fetchone() == ("new-folder",)


def another_run(db, run, previous, *, move=False):
    db.execute("UPDATE koinon_content_sync_runs SET status='succeeded' WHERE id=%s", (previous,))
    db.execute(
        "INSERT INTO lattice_jobs SELECT (jsonb_populate_record(NULL::lattice_jobs,"
        "to_jsonb(j)||%s::jsonb)).* FROM lattice_jobs j WHERE id='updated-job'",
        (Jsonb(dict(id="job-" + run, idempotency_key="job-" + run)),),
    )
    db.execute(
        "INSERT INTO koinon_content_sync_runs SELECT (jsonb_populate_record(NULL::koinon_content_sync_runs,"
        "to_jsonb(r)||%s::jsonb)).* FROM koinon_content_sync_runs r WHERE id='updated-run'",
        (
            Jsonb(
                dict(
                    id=run,
                    job_id="job-" + run,
                    operation_id=run,
                    status="queued",
                    page_sequence=0,
                    telemetry_revision=0,
                    finished_at=None,
                )
            ),
        ),
    )
    event = db.execute(
        "SELECT event_json FROM koinon_content_sync_observations WHERE id='updated-observation'"
    ).fetchone()[0]
    if move:
        event["item"]["parents"] = ["new-folder"]
        event["ancestry"] = ["root", "new-folder"]
    db.execute(
        "INSERT INTO koinon_content_sync_observations SELECT (jsonb_populate_record("
        "NULL::koinon_content_sync_observations,to_jsonb(o)||%s::jsonb)).* "
        "FROM koinon_content_sync_observations o "
        "WHERE id='updated-observation'",
        (Jsonb(dict(id="obs-" + run, run_id=run, event_json=event)),),
    )
    db.execute("UPDATE koinon_content_sync_runs SET status='running',page_sequence=1 WHERE id=%s", (run,))


def prepare_replacement(db, revision, *, dataset=False):
    operation = "dataset.replace" if dataset else "document.replace"
    from test_folder_processing_schema_postgres import resolution

    db.execute(
        "UPDATE koinon_content_objects SET generation=3,remote_version='v2',state='pending' WHERE id='origin'"
    )
    resolution(
        db,
        id="replace-resolution",
        mapping_id="mapping",
        object_id="origin",
        generation=3,
        policy_id="updated-policy",
        policy_revision=2,
        remote_version="v2",
        processing_revision="6" * 64,
    )
    db.execute(
        "INSERT INTO koinon_content_sync_work SELECT (jsonb_populate_record(NULL::koinon_content_sync_work,"
        "to_jsonb(w)||%s::jsonb)).* FROM koinon_content_sync_work w WHERE id='updated-work'",
        (
            Jsonb(
                dict(
                    id="replace-work",
                    generation=3,
                    remote_version="v2",
                    processing_resolution_id="replace-resolution",
                    expected_local_revision=revision,
                    expected_sha256="d" * 64,
                    status="admitted",
                    error_code=None,
                )
            ),
        ),
    )
    db.execute(
        "INSERT INTO koinon_content_sync_observations SELECT (jsonb_populate_record("
        "NULL::koinon_content_sync_observations,to_jsonb(o)||%s::jsonb||jsonb_build_object('event_json',"
        "jsonb_set(o.event_json::jsonb,'{item,version}',to_jsonb('v2'::text))))).* "
        "FROM koinon_content_sync_observations o "
        "WHERE id='updated-observation'",
        (
            Jsonb(
                dict(
                    id="replace-observation",
                    page_sequence=2,
                    work_id="replace-work",
                    generation=3,
                    remote_version="v2",
                )
            ),
        ),
    )
    db.execute("UPDATE koinon_content_sync_runs SET page_sequence=2 WHERE id='updated-run'")
    metadata = dict(
        operation=operation,
        sha256="e" * 64,
        bytes=8,
        _koinon_processing=dict(state="unknown", operation=operation),
    )
    db.execute(
        "INSERT INTO lattice_catalog "
        "SELECT (jsonb_populate_record(NULL::lattice_catalog,to_jsonb(c)||%s::jsonb)).* "
        "FROM lattice_catalog c WHERE id='fresh-asset'",
        (
            Jsonb(
                dict(
                    id="replacement",
                    kind="index_version",
                    parent_id="fresh-asset" if dataset else "fresh-source",
                    status="pending",
                    mutation_revision=1,
                    metadata_json=metadata,
                )
            ),
        ),
    )
    db.execute(
        "INSERT INTO lattice_audit(id,tenant_id,subject,action,resource_id,details,created_at) VALUES "
        "('replace-audit','retained','issuer|alice','knowledge.content.recorded','replacement',%s,now())",
        (Jsonb(dict(operation=operation, state="unknown")),),
    )


def reserve_replacement(db):
    db.execute(
        "INSERT INTO koinon_content_imports SELECT (jsonb_populate_record(NULL::koinon_content_imports,"
        "to_jsonb(a)||%s::jsonb)).* FROM koinon_content_imports a WHERE id='attempt'",
        (
            Jsonb(
                dict(
                    id="replacement-attempt",
                    generation=3,
                    mapping_revision=2,
                    processing_resolution_id="replace-resolution",
                    intake_item_id=None,
                    content_operation_id="replacement",
                    remote_version="v2",
                    sha256="e" * 64,
                    size_bytes=8,
                    receipt_json=None,
                    committed_at=None,
                )
            ),
        ),
    )


@pytest.mark.parametrize("retained_pdf", ["Report.pdf", "Renamed.pdf", "Workbook.xlsx"], indirect=True)
async def test_new_producer_reservation_requires_current_adopted_predecessor(retained_pdf):
    _, uri, _, name = retained_pdf
    with psycopg.connect(uri) as db:
        upgrade_and_resume(db)
        digest = admit(db, "first")
        dataset = name == "Workbook.xlsx"
        proof = rename_adopted(db) if name == "Renamed.pdf" else None
        revision = db.execute(
            "SELECT published_local_revision FROM koinon_content_objects WHERE id='origin'"
        ).fetchone()[0]
        complete(db, digest, changed=bool(proof))
        db.commit()
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            prepare_replacement(db, "cpv1:" + "f" * 64, dataset=dataset)
            verify(db, "stale-revision", run_id="updated-run")
            reserve_replacement(db)
        prepare_replacement(db, revision, dataset=dataset)
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            reserve_replacement(db)
        verify(db, "replace-witness", run_id="updated-run")
        reserve_replacement(db)
        header = """INSERT INTO koinon_content_publication_baselines(
                   attempt_id,tenant_id,workspace_id,project_id,
                   mapping_id,object_id,source_id,asset_id,producer_kind,previous_attempt_id,
                   previous_structure_publication_id,evidence_version,processing_resolution_id,resolution_sha256,created_at)
                   SELECT 'replacement-attempt','retained','workspace','project','mapping','origin',
                   'fresh-source','fresh-asset','replace_'||resolved_mode,'attempt',%s,2,id,resolution_sha256,now()
                   FROM koinon_content_file_processing_resolutions WHERE id='replace-resolution'"""
        if proof:
            with (
                pytest.raises(psycopg.errors.CheckViolation, match="exact adopted predecessor"),
                db.transaction(),
            ):
                db.execute(header, (None,))
        expected_structure = proof["proof_id"] if proof else None
        db.execute(header, (expected_structure,))
        assert db.execute(
            "SELECT prior_attempt_id,adoption_id,adoption_sha256,effective_revision,structure_id "
            "FROM koinon_adoption.replacement_predecessors WHERE attempt_id='replacement-attempt'"
        ).fetchone() == ("attempt", "updated-work", digest, revision, expected_structure)


@pytest.mark.parametrize("retained_pdf", ["Report.pdf"], indirect=True)
async def test_adoption_execution_roles_cannot_delegate_attestations(retained_pdf, source_database):
    import secrets
    from contextlib import ExitStack

    from sqlalchemy.engine import make_url
    from test_source_migration_postgres import load

    api_sessions, uri, _, _ = retained_pdf
    _, runtime, _ = source_database
    verifier = runtime + "_effect"
    dbname = make_url(uri).database
    password = secrets.token_urlsafe(32)
    with psycopg.connect(uri, autocommit=True) as admin, ExitStack() as cleanup:
        with psycopg.connect(uri) as setup:
            upgrade_and_resume(setup)
        grants = load("deploy/provision_roles.py")
        for table in (
            "koinon_content_sync_completion_evidence",
            "koinon_content_file_processing_resolutions",
        ):
            grants.grant_table(admin, table, runtime)
        grants.grant_folder_adoption_api(admin, runtime)
        secret = admin.pgconn.encrypt_password(
            password.encode(), verifier.encode(), b"scram-sha-256"
        ).decode()
        admin.execute(
            sql.SQL(
                "CREATE ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEROLE NOCREATEDB NOBYPASSRLS PASSWORD {}"
            ).format(sql.Identifier(verifier), sql.Literal(secret))
        )
        cleanup.callback(admin.execute, sql.SQL("DROP ROLE {}").format(sql.Identifier(verifier)))
        cleanup.callback(admin.execute, sql.SQL("DROP OWNED BY {}").format(sql.Identifier(verifier)))
        # The verifier can perform ordinary folder work plus the two attestation operations.
        admin.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(runtime), sql.Identifier(verifier)))
        for grant in (
            "GRANT SELECT ON public.koinon_content_original_reservations TO {}",
            "GRANT USAGE ON SCHEMA koinon_adoption TO {}",
            "GRANT INSERT,SELECT(verification_sha256) ON koinon_adoption.verifications TO {}",
            "GRANT EXECUTE ON FUNCTION koinon_adoption.admit(text,text,text,text,text,integer) TO {}",
        ):
            admin.execute(sql.SQL(grant).format(sql.Identifier(verifier)))
        verifier_dsn = (
            make_url(uri).set(username=verifier, password=password).render_as_string(hide_password=False)
        )
        api_dsn = (
            api_sessions.kw["bind"].url.set(drivername="postgresql").render_as_string(hide_password=False)
        )
        with psycopg.connect(verifier_dsn) as db:
            assert db.execute("SELECT session_user,current_user,current_database()").fetchone() == (
                verifier,
                verifier,
                dbname,
            )
            digest = admit(db, "first-restricted")
        with psycopg.connect(api_dsn) as api:
            assert api.execute("SELECT session_user,current_user").fetchone() == (runtime, runtime)
            for table in ("publications", "verifications", "effect_checks", "replacement_predecessors"):
                assert not api.execute(
                    "SELECT has_table_privilege(current_user,%s,'INSERT')", ("koinon_adoption." + table,)
                ).fetchone()[0]
            with pytest.raises(psycopg.errors.CheckViolation, match="adopt"), api.transaction():
                complete(api, digest)
        with psycopg.connect(verifier_dsn) as db:
            assert admit(db, "finish-restricted") == digest
            assert complete(db, digest)[0] == "attempt"


@pytest.mark.parametrize("retained_pdf", ["Report.pdf"], indirect=True)
async def test_latest_observation_lookup_stays_bounded_with_many_competing_files(
    retained_pdf, record_property
):
    _, uri, _, _ = retained_pdf
    with psycopg.connect(uri) as db:
        upgrade_and_resume(db)
        for page, fixture, count in ((2, "updated-observation", 2000), (3, "structure-observation", 10000)):
            db.execute(
                """INSERT INTO koinon_content_sync_observations SELECT
               (jsonb_populate_record(NULL::koinon_content_sync_observations,to_jsonb(o)
                 ||jsonb_build_object('id','many-'||%s::text||'-'||i,'run_id','updated-run',
                        'page_sequence',%s::int,'item_sequence',i))).*
               FROM koinon_content_sync_observations o CROSS JOIN generate_series(1,%s) i WHERE o.id=%s""",
                (page, page, count, fixture),
            )
            db.execute("UPDATE koinon_content_sync_runs SET page_sequence=%s WHERE id='updated-run'", (page,))
        db.execute("ANALYZE koinon_content_sync_observations")
        explain = """
            EXPLAIN (ANALYZE,FORMAT JSON) SELECT id FROM koinon_content_sync_observations
              WHERE work_id='updated-work' AND run_id='updated-run'
              ORDER BY page_sequence DESC,item_sequence DESC LIMIT 1
        """
        plan = db.execute(explain).fetchone()[0][0]["Plan"]
        nodes = [plan]
        for node in nodes:
            nodes.extend(node.get("Plans", []))
        record_property(
            "maximum_rows_examined", max(n["Actual Rows"] + n.get("Rows Removed by Filter", 0) for n in nodes)
        )
        record_property("indexes", ",".join(n["Index Name"] for n in nodes if "Index Name" in n))
        assert plan["Actual Rows"] == 1
        assert max(n["Actual Rows"] + n.get("Rows Removed by Filter", 0) for n in nodes) <= 32, plan
