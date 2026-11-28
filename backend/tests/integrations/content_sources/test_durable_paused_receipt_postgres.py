# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A paused folder must use the verifier before adopting a populated policy."""

from uuid import uuid4

import psycopg
import pytest
from flycanon.models.entities.source import SourceRow
from psycopg.types.json import Jsonb
from test_folder_adoption_schema_postgres import (
    pause_legacy_folder,
)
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
from test_source_migration_postgres import load
from test_validation_postgres import capture, header
from test_validation_postgres import validations as validations

pytestmark = pytest.mark.integration


@pytest.fixture
async def paused_upgrade(retained_pdf, validations, source_database, request):
    folder_size = getattr(request, "param", 1)
    _, uri, _, _ = retained_pdf
    target, _, engine = source_database
    load("deploy/migrate.py").migrate(target.render_as_string(hide_password=False))
    with engine.begin() as setup:
        setup.execute(
            SourceRow.__table__.insert().values(
                id="native-source",
                tenant_id="retained",
                workspace_id="native-space",
                filename="Report.pdf",
                kind="pdf",
                status="ingested",
                content_sha256="d" * 64,
            )
        )
    with psycopg.connect(uri) as db:
        request = {**pause_legacy_folder(db), "recursive": True}
        if folder_size > 1:
            db.execute(
                "INSERT INTO koinon_content_objects(id,tenant_id,mapping_id,item_id,"
                "generation,mapping_revision,state,updated_at) "
                "SELECT 'extra-'||n,'retained','mapping','new-'||n,1,1,'pending',now() "
                "FROM generate_series(1,%s) n",
                (folder_size - 1,),
            )
            db.execute(
                "UPDATE koinon_content_sync_states SET scan_max_items=2048,revision=revision+1 "
                "WHERE mapping_id='mapping'"
            )
        baseline = db.execute("SELECT koinon_adoption.paused_policy('retained','mapping')").fetchone()[0]
        db.execute(
            "INSERT INTO lattice_memberships(id,subject,tenant_id,workspace_id,role,active,created_at) "
            "VALUES('reviewer','issuer|alice','retained','workspace','editor',true,now())"
        )
        db.commit()
        validation = header(
            api_version=2, mapping_id="mapping", expected_revision=baseline["mapping_revision"]
        )
        validation.connection_revision = baseline["connection_revision"]
        validation.scan_max_items = 2048
        validation.reserved_bytes = 2048 * 16384 + 8388608
        async with validations.begin() as session:
            session.add(validation)
            await session.flush()
            val_id, session_hash = validation.id, validation.session_hash

        await capture(validations, validation)
        for action in (
            "state='verifying',enumeration_complete=true",
            "state='checking_changes'",
            "state='complete',manifest_sha256=repeat('1',64)",
        ):
            db.execute(
                f"UPDATE koinon_content_mapping_validations SET {action},revision=revision+1 WHERE id=%s",
                (val_id,),
            )
        db.commit()
        return uri, request, baseline, val_id, session_hash


@pytest.mark.parametrize("retained_pdf", ["Report.pdf"], indirect=True)
async def test_durable_receipt_rechecks_native_state_on_apply(paused_upgrade, validations):
    uri, request, baseline, val_id, session_hash = paused_upgrade
    with psycopg.connect(uri) as db:
        operation = uuid4()
        start = (
            "SELECT koinon_adoption.start_operation('retained','issuer|alice','mapping',%s,%s,%s,%s,100,3600)"
        )
        arguments = (val_id, operation, session_hash, Jsonb(request))
        with db.transaction(force_rollback=True):
            # During a rolling installation the missing domain must keep the original ceiling.
            db.execute("DELETE FROM koinon_adoption.folder_writer_domains WHERE domain='structured'")
            db.execute(
                "INSERT INTO koinon_content_objects(id,tenant_id,mapping_id,item_id,"
                "generation,mapping_revision,state,updated_at) "
                "SELECT 'extra-'||n,'retained','mapping','new-'||n,1,1,'pending',now() "
                "FROM generate_series(1,1024) n"
            )
            big = db.execute(start.replace(",100,3600", ",2048,3600"), arguments).fetchone()[0][
                "operation_id"
            ]
            for _ in range(5):
                outcome = db.execute("SELECT koinon_adoption.enumerate_operation(%s,256)", (big,)).fetchone()[
                    0
                ]
            assert (outcome["state"], outcome["issue"], outcome["sealed"]) == (
                "needs_review",
                "population_limit",
                False,
            )
        started = db.execute(start, arguments).fetchone()[0]
        opid = started["operation_id"]
        assert db.execute(start, arguments).fetchone()[0] == started
        assert started["state"] == "enumerating"
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute(
                "SELECT koinon_adoption.operation_status('retained','unrelated','mapping',%s,%s)",
                (opid, session_hash),
            )
        while not (
            enumerated := db.execute("SELECT koinon_adoption.enumerate_operation(%s,1)", (opid,)).fetchone()[
                0
            ]
        )["sealed"]:
            assert enumerated["state"] == "enumerating"
        assert (enumerated["total"], enumerated["state"]) == (1, "verifying")
        with db.transaction(force_rollback=True):
            db.execute("DELETE FROM koinon_adoption.operation_items WHERE operation_id=%s", (opid,))
            db.execute(
                "UPDATE koinon_adoption.operations SET state='ready',total=0,verified=0 WHERE id=%s", (opid,)
            )
            with (
                pytest.raises(psycopg.errors.CheckViolation, match="folder population changed"),
                db.transaction(),
            ):
                db.execute(
                    "SELECT koinon_adoption.consume_operation(%s,'retained','issuer|alice','mapping',"
                    "%s,%s,%s,'review')",
                    (opid, val_id, session_hash, Jsonb(request)),
                )
        token = db.execute("SELECT koinon_adoption.claim_operation(%s)", (opid,)).fetchone()[0]["lease"]
        db.commit()
        candidate = db.execute(
            "SELECT koinon_adoption.operation_candidate(%s,'origin',%s)", (opid, token)
        ).fetchone()[0]
        assert candidate["producer"]["attempt_id"] == "attempt"
        with (
            psycopg.connect(uri) as competing,
            pytest.raises(psycopg.errors.LockNotAvailable),
            competing.transaction(),
        ):
            competing.execute(
                "SELECT slot FROM koinon_adoption.operation_slots WHERE operation_id=%s FOR UPDATE NOWAIT",
                (opid,),
            )
        with db.transaction(force_rollback=True):
            canceled = db.execute(
                "SELECT koinon_adoption.cancel_operation('retained','issuer|alice','mapping',%s,%s)",
                (opid, session_hash),
            ).fetchone()[0]
            assert canceled["state"] == "canceled"
            assert db.execute(
                "SELECT koinon_adoption.operation_candidate(%s,'origin',%s)", (opid, token)
            ).fetchone() == (None,)
            assert db.execute("SELECT koinon_adoption.claim_operation(%s)", (opid,)).fetchone() == (None,)
        page = "SELECT koinon_adoption.operation_items_page('retained','issuer|alice','mapping',%s,%s,%s,1)"
        assert db.execute(page, (opid, session_hash, None)).fetchone()[0] == {
            "items": [{"object_id": "origin", "state": "checking"}],
            "next_after": None,
        }
        assert db.execute(page, (opid, session_hash, "origin")).fetchone()[0] == {
            "items": [],
            "next_after": None,
        }
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute(page, (opid, None, None))
        db.execute(
            "SELECT set_config('app.tenant_id','retained',true),"
            "set_config('app.workspace_id','native-space',true)"
        )
        stamp = db.execute(
            "SELECT canon_adoption_document_epoch('retained','native-space','native-source')"
        ).fetchone()[0]
        finish = "SELECT koinon_adoption.finish_operation_item(%s,'origin',%s,%s,%s,'qualified',%s,%s,%s,%s)"
        now = db.execute("SELECT clock_timestamp(),clock_timestamp()-interval '31 seconds'").fetchone()
        proof = (
            opid,
            token,
            Jsonb(candidate),
            Jsonb(stamp),
            "2" * 64,
            candidate["producer"]["sha256"],
            candidate["producer"]["size_bytes"],
        )
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute(finish, (*proof, now[1]))
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            before_lease = db.execute(
                "SELECT issued_at-interval '1 millisecond' FROM koinon_adoption.operation_slots "
                "WHERE operation_id=%s",
                (opid,),
            ).fetchone()[0]
            db.execute(finish, (*proof, before_lease))
        ready = db.execute(finish, (*proof, now[0])).fetchone()[0]
        assert (ready["state"], ready["verified"]) == ("ready", 1)
        db.commit()
        with psycopg.connect(uri) as resumed:
            assert resumed.execute(finish, (*proof, now[0])).fetchone()[0]["verified"] == 1
            with pytest.raises(psycopg.errors.CheckViolation), resumed.transaction():
                resumed.execute(finish, (*proof, now[1]))
            consume = (
                "SELECT koinon_adoption.consume_operation(%s,'retained','issuer|alice','mapping',%s,%s,%s,%s)"
            )
            binding = (opid, val_id, session_hash, Jsonb(request))
            checked = resumed.execute(consume, (*binding, "review")).fetchone()[0]
            assert checked["state"] == "ready"
            review = resumed.execute(
                "SELECT koinon_adoption.population('retained','issuer|alice','mapping',%s,100)",
                (Jsonb(request),),
            ).fetchone()[0]
            assert review["retained_count"] == 1
            with psycopg.connect(uri) as writer, pytest.raises(psycopg.errors.LockNotAvailable):
                writer.execute("SET LOCAL lock_timeout='100ms'")
                writer.execute("UPDATE koinon_content_objects SET generation=generation+1 WHERE id='origin'")
            resumed.commit()
            with resumed.transaction(force_rollback=True):
                resumed.execute(
                    "SELECT set_config('app.tenant_id','retained',true),"
                    "set_config('app.workspace_id','native-space',true)"
                )
                resumed.execute(
                    f"UPDATE {SourceRow.__tablename__} SET filename='Updated.pdf' WHERE id='native-source'"
                )
                with (
                    pytest.raises(psycopg.errors.CheckViolation, match="native publication changed"),
                    resumed.transaction(),
                ):
                    resumed.execute(consume, (*binding, "review"))
            with resumed.transaction(force_rollback=True):
                resumed.execute(
                    "INSERT INTO koinon_content_objects(id,tenant_id,mapping_id,item_id,"
                    "generation,mapping_revision,state,updated_at) "
                    "VALUES('transient','retained','mapping','transient',1,1,'pending',now())"
                )
                resumed.execute("DELETE FROM koinon_content_objects WHERE id='transient'")
                resumed.execute(
                    "INSERT INTO koinon_content_objects(id,tenant_id,mapping_id,item_id,"
                    "generation,mapping_revision,state,updated_at) "
                    "VALUES('transient','retained','mapping','transient',1,1,'pending',now())"
                )
                resumed.execute("DELETE FROM koinon_content_objects WHERE id='transient'")
                with pytest.raises(psycopg.errors.CheckViolation), resumed.transaction():
                    resumed.execute(consume, (*binding, "review"))
                check_status = resumed.execute(
                    "SELECT koinon_adoption.operation_status('retained','issuer|alice','mapping',%s,%s)",
                    (opid, session_hash),
                ).fetchone()[0]
                assert check_status["state"] == "needs_review"
            with (
                pytest.raises(psycopg.errors.CheckViolation, match="completed paused policy switch"),
                resumed.transaction(),
            ):
                resumed.execute(consume, (*binding, "apply"))
            assert resumed.execute(
                "SELECT state FROM koinon_adoption.operations WHERE id=%s", (opid,)
            ).fetchone() == ("ready",)
            resumed.commit()
            # Keep proof history intact while a freshly authenticated browser renews the review.
            renewed = header(
                api_version=2, mapping_id="mapping", expected_revision=baseline["mapping_revision"]
            )
            renewed.connection_revision = baseline["connection_revision"]
            renewed.session_hash = "b" * 64
            async with validations.begin() as session:
                session.add(renewed)
                await session.flush()
                next_id, next_session = renewed.id, renewed.session_hash
            await capture(validations, renewed)
            for action in (
                "state='verifying',enumeration_complete=true",
                "state='checking_changes'",
                "state='complete',manifest_sha256=repeat('2',64)",
            ):
                resumed.execute(
                    f"UPDATE koinon_content_mapping_validations SET {action},revision=revision+1 WHERE id=%s",
                    (next_id,),
                )
            call = "SELECT koinon_adoption.renew_operation(%s,'retained','issuer|alice','mapping',%s,%s,%s)"
            with pytest.raises(psycopg.errors.CheckViolation), resumed.transaction():
                resumed.execute(call, (opid, next_id, next_session, Jsonb({**request, "recursive": False})))
            assert (
                resumed.execute(call, (opid, next_id, next_session, Jsonb(request))).fetchone()[0]["verified"]
                == 1
            )
            with pytest.raises(psycopg.errors.InsufficientPrivilege), resumed.transaction():
                resumed.execute(
                    "SELECT koinon_adoption.operation_status('retained','issuer|alice','mapping',%s,%s)",
                    (opid, session_hash),
                )
            binding = (opid, next_id, next_session, Jsonb(request))
            session_hash = next_session
            seed_proposal(resumed, review, request)
            resumed.commit()
            result = resumed.execute(consume, (*binding, "apply")).fetchone()[0]
            assert result["state"] == "applied"
            accept_policy(resumed, request)
            resumed.commit()
            status = resumed.execute(
                "SELECT koinon_adoption.operation_status('retained','issuer|alice','mapping',%s,%s)",
                (opid, session_hash),
            ).fetchone()[0]
            assert (status["state"], status["verified"]) == ("applied", 1)
            assert (
                resumed.execute(start, (val_id, operation, session_hash, Jsonb(request))).fetchone()[0][
                    "operation_id"
                ]
                == opid
            )


def seed_proposal(db, review, request):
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


def accept_policy(db, request, bound=100):
    db.execute(
        "SELECT koinon_adoption.authorize_upgrade('retained','issuer|alice','mapping','updated-policy',%s)",
        (bound,),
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


@pytest.mark.parametrize("retained_pdf", ["Report.pdf"], indirect=True)
@pytest.mark.parametrize("paused_upgrade", [1025], indirect=True)
async def test_large_folder_applies_without_visiting_members_in_the_final_transaction(
    paused_upgrade, record_property
):
    from time import perf_counter

    uri, request, _, validation, browser = paused_upgrade
    actor = "'retained','issuer|alice','mapping'"
    with psycopg.connect(uri) as db:
        opid = db.execute(
            f"SELECT koinon_adoption.start_operation({actor},%s,%s,%s,%s,2048,3600)",
            (validation, uuid4(), browser, Jsonb(request)),
        ).fetchone()[0]["operation_id"]
        for _ in range(5):
            page = db.execute("SELECT koinon_adoption.enumerate_operation(%s,256)", (opid,)).fetchone()[0]
        assert (page["sealed"], page["total"], page["state"]) == (True, 1, "verifying")
        claim = db.execute("SELECT koinon_adoption.claim_operation(%s)", (opid,)).fetchone()[0]
        token = claim["lease"]
        candidate = db.execute(
            "SELECT koinon_adoption.operation_candidate(%s,'origin',%s)", (opid, token)
        ).fetchone()[0]
        db.execute(
            "SELECT set_config('app.tenant_id','retained',true),"
            "set_config('app.workspace_id','native-space',true)"
        )
        stamp = db.execute(
            "SELECT canon_adoption_document_epoch('retained','native-space','native-source')"
        ).fetchone()[0]
        ready = db.execute(
            "SELECT koinon_adoption.finish_operation_item(%s,'origin',%s,%s,%s,"
            "'qualified',%s,%s,%s,clock_timestamp())",
            (
                opid,
                token,
                Jsonb(candidate),
                Jsonb(stamp),
                "2" * 64,
                candidate["producer"]["sha256"],
                candidate["producer"]["size_bytes"],
            ),
        ).fetchone()[0]
        assert ready["state"] == "ready" and ready["verified"] == 1
        db.commit()
        consume = f"SELECT koinon_adoption.consume_operation(%s,{actor},%s,%s,%s,%s)"
        binding = (opid, validation, browser, Jsonb(request))
        with db.transaction(force_rollback=True):
            db.execute("UPDATE canon_sources SET filename='another.pdf' WHERE id='native-source'")
            with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                db.execute(consume, (*binding, "review"))
        with db.transaction(force_rollback=True):
            db.execute("UPDATE koinon_adoption.operations SET total=0,verified=0 WHERE id=%s", (opid,))
            with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                db.execute(consume, (*binding, "apply"))
            with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                db.execute("DELETE FROM koinon_adoption.operation_items WHERE operation_id=%s", (opid,))
        assert db.execute(consume, (*binding, "check_seal")).fetchone()[0] == {
            "guarded": True,
            "manifest_sha256": "1" * 64,
        }
        with db.transaction(force_rollback=True):
            db.execute(
                "DELETE FROM koinon_adoption.folder_validation_seals WHERE validation_id=%s", (validation,)
            )
            assert db.execute(consume, (*binding, "check_seal")).fetchone()[0] == {
                "guarded": False,
                "manifest_sha256": None,
            }
        db.execute(consume, (*binding, "review"))
        review = db.execute(
            f"SELECT koinon_adoption.population({actor},%s,2048)", (Jsonb(request),)
        ).fetchone()[0]
        assert review["version"] == 2 and review["retained_count"] == 1
        seed_proposal(db, review, request)
        with pytest.raises(psycopg.errors.CheckViolation, match="consumed operation"), db.transaction():
            db.execute(
                "SELECT koinon_adoption.authorize_upgrade("
                "'retained','issuer|alice','mapping','updated-policy',2048)"
            )
        db.commit()
    with psycopg.connect(uri) as db:
        # A new backend isolates pending per-process statistics from enumeration.
        # Count actual table accesses made by the final transaction, including
        # deferred switch validation. Elapsed time alone cannot prove a bound.
        started = perf_counter()
        assert db.execute(consume, (*binding, "apply")).fetchone()[0]["state"] == "applied"
        accept_policy(db, request, 2048)
        db.execute("SET CONSTRAINTS ALL IMMEDIATE")
        visits = db.execute(
            "SELECT relname,seq_scan+coalesce(idx_scan,0),seq_tup_read+coalesce(idx_tup_fetch,0) "
            "FROM pg_stat_xact_user_tables "
            "WHERE (schemaname,relname) IN (('public','koinon_content_objects'),"
            "('koinon_adoption','operation_items'),('koinon_adoption','operation_receipts'),"
            "('canon_revision','document_content_epochs'),('structured_revision','dataset_roots'))"
        ).fetchall()
        assert len(visits) == 5 and all(scans == rows == 0 for _, scans, rows in visits), visits
        db.commit()
        record_property("final_transaction_ms", round(1000 * (perf_counter() - started), 2))
        assert db.execute(
            "SELECT m.status,s.enabled FROM koinon_content_mappings m JOIN koinon_content_sync_states s "
            "ON s.mapping_id=m.id WHERE m.id='mapping'"
        ).fetchone() == ("paused", False)
