# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise publication between maintenance pages and through certificate issuance."""

from datetime import timedelta
from uuid import uuid4

import psycopg
import pytest
from pyfly.data.transaction import current_unit_of_work
from sqlalchemy import update
from test_release_proof_postgres import _proof_database, insert_release, seed, seed_memory
from test_release_publication_postgres import worker

from koinon.answers.release_proofs import current_publication
from koinon.assistants.entities import ChatEvent, ChatMessage, ChatRun, ToolResult
from koinon.assistants.run_sources import run_source_unit

pytestmark = pytest.mark.integration


@pytest.fixture
def database():
    yield from _proof_database("heads")


async def publish(db, case, created_at):
    async with (
        worker(db) as (assistants, publisher),
        run_source_unit(
            assistants,
            case.ids["run"],
            "worker",
            write=True,
            purpose="release_answer",
            proof_publisher=publisher,
        ),
    ):
        assistants.memory = None
        admission = current_publication()
        session = current_unit_of_work("primary").resource
        session.add(
            ToolResult(
                id=admission.release_id,
                run_id=case.ids["run"],
                kind="answer_release",
                payload=case.release,
                created_at=created_at,
            )
        )
        await session.flush()
        await session.execute(
            update(ChatMessage).where(ChatMessage.id == case.ids["message"]).values(text="Answer")
        )
        await publisher.publish_verified_release(admission, admission.release_id)
        session.add(
            ChatEvent(id=uuid4().hex, run_id=case.ids["run"], sequence=1, type="message_metadata", data={})
        )
        await session.execute(update(ChatRun).where(ChatRun.id == case.ids["run"]).values(sequence=1))
        return admission.release_id


def call(db, role, query, *args):
    url = db.url.set(username=db.roles[role]) if role else db.url
    with psycopg.connect(str(url)) as connection:
        return connection.execute(query, args).fetchone()[0]


async def test_interleaved_publications_preserve_the_fixed_audit_and_certificate(database):
    db = database
    first, second, earlier, later, subsequent = [seed(db, catalog=True) for _ in range(5)]
    for case in (earlier, later):
        seed_memory(db, case)
    epoch = call(db, None, "SELECT koinon_cutover_release_proofs(%s)", "a" * 64)
    first_id = await publish(db, first, first.now)
    second_id = await publish(db, second, second.now)
    job = uuid4().hex

    def maintenance(query, *args):
        return call(db, "maintenance", query, *args)

    claim = maintenance("SELECT koinon_claim_release_coverage(%s,'claim',NULL,%s)", job, epoch)
    for case, release_id in ((first, first_id), (second, second_id)):
        claim = maintenance(
            "SELECT koinon_checkpoint_release_coverage(%s,'claim',%s,%s,%s,'already_present')",
            job,
            claim["revision"],
            release_id,
            case.now,
        )
    audit = maintenance("SELECT koinon_begin_release_audit(%s,'claim',%s)", job, claim["revision"])

    def page(claim):
        return maintenance(
            "SELECT koinon_page_release_audit(%s,%s,%s,1)", job, claim["audit_token"], claim["revision"]
        )

    start = page(audit)
    assert start["claim"]["cursor_release_id"] == first_id
    await publish(db, earlier, first.now - timedelta(days=1))
    await publish(db, later, second.now + timedelta(days=1))
    end = page(start["claim"])
    assert end["exhausted"] and end["claim"]["cursor_release_id"] == second_id, end["reason"]
    final = end["claim"]
    certificate = maintenance(
        "SELECT koinon_finish_release_audit(%s,%s,%s)", job, final["audit_token"], final["revision"]
    )
    assert certificate["integrity_revision"] == audit["integrity_revision"]
    await publish(db, subsequent, subsequent.now)
    assert maintenance("SELECT koinon_release_projection_coverage(%s)", job)["ready"]
    with psycopg.connect(str(db.url.set(username=db.roles["api"]))) as writer:
        writer.execute("UPDATE koinon_chat_messages SET text='changed' WHERE id=%s", (first.ids["user"],))
    assert not maintenance("SELECT koinon_release_projection_coverage(%s)", job)["ready"]


def test_cutover_rejects_predecessor_that_submits_only_answer_proof(database):
    from test_release_proof_postgres import publish as predecessor

    db = database
    case = seed(db, catalog=True)
    call(db, None, "SELECT koinon_cutover_release_proofs(%s)", "b" * 64)
    with pytest.raises(psycopg.errors.CheckViolation, match="memory"):
        predecessor(db, case)
    assert (
        call(db, None, "SELECT count(*) FROM koinon_chat_tool_results WHERE id=%s", case.ids["release"]) == 0
    )


def test_missing_result_identity_across_runs_invalidates_a_terminal_classification(database):
    db = database
    invalid, writer_case = [seed(db, catalog=True) for _ in range(2)]
    invalid.release["release"]["result_pins"] = [{"id": "named-missing-result", "sha256": "0" * 64}]
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, invalid)
    epoch = call(db, None, "SELECT koinon_cutover_release_proofs(%s)", "c" * 64)
    job = uuid4().hex
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:

        def query(sql, *args):
            return maint.execute(sql, args).fetchone()[0]

        claim = query("SELECT koinon_claim_release_coverage(%s,'claim',NULL,%s)", job, epoch)
        maint.commit()
        claim = query(
            "SELECT koinon_checkpoint_release_coverage(%s,'claim',%s,%s,%s,'invalid')",
            job,
            claim["revision"],
            invalid.ids["release"],
            invalid.now,
        )
        audit = query("SELECT koinon_begin_release_audit(%s,'claim',%s)", job, claim["revision"])
        page = query(
            "SELECT koinon_page_release_audit(%s,%s,%s,1)", job, audit["audit_token"], audit["revision"]
        )
        audit = page["claim"]
        assert query(
            "SELECT koinon_finish_release_audit(%s,%s,%s)", job, audit["audit_token"], audit["revision"]
        )
        maint.commit()
        sql = """INSERT INTO koinon_chat_tool_results(id,run_id,kind,payload,created_at)
            VALUES(%s,%s,'search','{}',now())"""
        with psycopg.connect(str(db.url.set(username=db.roles["api"]))) as other:
            other.execute(sql, ("unrelated-result", writer_case.ids["run"]))
        assert query("SELECT koinon_release_projection_coverage(%s)", job)["ready"]
        with psycopg.connect(str(db.url.set(username=db.roles["api"]))) as other:
            other.execute(sql, ("named-missing-result", writer_case.ids["run"]))
        assert not query("SELECT koinon_release_projection_coverage(%s)", job)["ready"]


async def test_certificate_and_manifest_absence_mutation_serialize(database):
    db = database
    case = seed(db, catalog=True)
    epoch = call(db, None, "SELECT koinon_cutover_release_proofs(%s)", "d" * 64)
    release = await publish(db, case, case.now)
    job = uuid4().hex
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:

        def query(sql, *args):
            return maint.execute(sql, args).fetchone()[0]

        claim = query("SELECT koinon_claim_release_coverage(%s,'claim',NULL,%s)", job, epoch)
        maint.commit()
        claim = query(
            "SELECT koinon_checkpoint_release_coverage(%s,'claim',%s,%s,%s,'already_present')",
            job,
            claim["revision"],
            release,
            case.now,
        )
        audit = query("SELECT koinon_begin_release_audit(%s,'claim',%s)", job, claim["revision"])
        audit = query(
            "SELECT koinon_page_release_audit(%s,%s,%s,1)", job, audit["audit_token"], audit["revision"]
        )["claim"]
        maint.commit()
        with psycopg.connect(str(db.url.set(username=db.roles["api"]))) as other:
            other.execute("UPDATE koinon_chat_messages SET text='blocked' WHERE id=%s", (case.ids["user"],))
            with pytest.raises(psycopg.errors.LockNotAvailable), maint.transaction():
                query(
                    "SELECT koinon_finish_release_audit(%s,%s,%s)",
                    job,
                    audit["audit_token"],
                    audit["revision"],
                )
            other.rollback()
        assert query(
            "SELECT koinon_finish_release_audit(%s,%s,%s)", job, audit["audit_token"], audit["revision"]
        )
        with (
            psycopg.connect(str(db.url.set(username=db.roles["api"]))) as other,
            pytest.raises(psycopg.errors.LockNotAvailable),
            other.transaction(),
        ):
            other.execute("UPDATE koinon_chat_messages SET text='blocked' WHERE id=%s", (case.ids["user"],))
        maint.commit()
        assert query("SELECT koinon_release_projection_coverage(%s)", job)["ready"]
        seed_memory(db, case)
        assert not query("SELECT koinon_release_projection_coverage(%s)", job)["ready"]


async def test_batch_budget_counts_distinct_dependencies_and_combines_attachment_bytes(database):
    db = database
    cases = [seed(db, catalog=True) for _ in range(2)]
    for case in cases:
        seed_memory(db, case)
    keys = [await publish(db, case, case.now) for case in cases]
    with psycopg.connect(str(db.url)) as owner:
        # Materialize scaled inverse-index inputs from two authentic captures. Synthetic
        # associations live only in this rolled-back test transaction.
        owner.execute("SET LOCAL session_replication_role=replica")
        owner.execute(
            """
            INSERT INTO koinon_answer_memory_dependencies
            SELECT (jsonb_populate_record(d,jsonb_build_object('ordinal',i,'run_id','remembered-'||i))).*
            FROM koinon_answer_memory_dependencies d CROSS JOIN generate_series(1,100) i
            WHERE d.release_result_id=ANY(%s)""",
            (keys,),
        )

        def admitted():
            return owner.execute("SELECT koinon_release_audit_budget(%s)", (keys,)).fetchone()[0]

        assert admitted()
        with owner.transaction(force_rollback=True):
            owner.execute(
                """UPDATE koinon_answer_memory_dependencies SET run_id='other-'||ordinal
                          WHERE release_result_id=%s AND ordinal>0""",
                (keys[0],),
            )
            assert not admitted()
        with owner.transaction(force_rollback=True):
            owner.execute(
                """
                INSERT INTO koinon_answer_memory_pins
                SELECT (jsonb_populate_record(p,jsonb_build_object('dependency_ordinal',1+i/128,
                          'ordinal',mod(i,128),'id','shared-pin-'||i))).*
                FROM koinon_answer_memory_pins p CROSS JOIN generate_series(0,999) i
                WHERE p.release_result_id=ANY(%s) AND p.dependency_ordinal=0
            """,
                (keys,),
            )
            assert admitted()
            owner.execute(
                """UPDATE koinon_answer_memory_pins SET id='separate-'||id
                          WHERE release_result_id=%s AND dependency_ordinal>0""",
                (keys[0],),
            )
            assert not admitted()
        with owner.transaction(force_rollback=True):
            owner.execute(
                """
                INSERT INTO koinon_answer_release_proof_sources
                SELECT (jsonb_populate_record(s.original,jsonb_build_object('release_result_id',k,
                          'source_reference_id','shared-source-'||i))).*
                FROM (SELECT src AS original FROM koinon_answer_release_proof_sources src
                      WHERE release_result_id=%s LIMIT 1) s
                CROSS JOIN unnest(%s::text[]) k CROSS JOIN generate_series(1,250) i
            """,
                (keys[0], keys),
            )
            assert admitted()
            owner.execute(
                """UPDATE koinon_answer_release_proof_sources SET asset_id='different-asset'
                          WHERE release_result_id=%s AND source_reference_id LIKE 'shared-source-%%'""",
                (keys[0],),
            )
            assert not admitted()
        owner.execute(
            """INSERT INTO koinon_chat_attachment_links
            (run_id,attachment_id,message_id,tenant_id,subject,thread_id,ordinal,sha256,revision,snapshot,created_at)
            VALUES (%s,'large-link',%s,%s,'issuer|owner',%s,0,repeat('a',64),1,
                    jsonb_build_object('large',repeat('z',16*1024*1024)),now())""",
            (cases[0].ids["run"], cases[0].ids["user"], cases[0].ids["tenant"], cases[0].ids["thread"]),
        )
        assert admitted()
        owner.execute(
            "UPDATE koinon_chat_messages SET text=repeat('q',16*1024*1024) WHERE id=%s",
            (cases[1].ids["user"],),
        )
        assert not admitted()
        owner.rollback()


def test_release_marker_and_inverse_keys_stay_private_after_reprovisioning(database):
    db = database
    with psycopg.connect(str(db.url)) as owner:
        marker = owner.execute(
            "SELECT 'koinon_release_audit_private.pending_publications'::regclass::oid"
        ).fetchone()[0]
        for kind, role in db.roles.items():
            db.provisioner.grant_release_proof_role(owner, role, kind=kind)
            privileges = owner.execute(
                """
                SELECT has_table_privilege(%s,%s::oid,'INSERT,UPDATE,DELETE,SELECT,TRUNCATE'),
                       has_schema_privilege(%s,'koinon_release_audit_private','USAGE'),
                       has_function_privilege(%s,'koinon_audit_uses_result(text)','EXECUTE'),
                       has_function_privilege(%s,'koinon_audit_origin_rows(jsonb,text,boolean,text)','EXECUTE')
            """,
                (role, marker, role, role, role),
            ).fetchone()
            assert privileges == (False, False, False, False)
    with psycopg.connect(str(db.url.set(username=db.roles["api"]))) as runtime:
        runtime.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        with pytest.raises(psycopg.Error) as rejected:
            runtime.execute("DELETE FROM koinon_chat_tool_results WHERE false")
        assert rejected.value.sqlstate == "P5504"


def test_dependency_invalidation_and_audit_tail_use_indexes_with_unrelated_results(database):
    db = database
    case = seed(db, catalog=True)
    with psycopg.connect(str(db.url)) as owner:
        # Representative selector, missing-pin and keyset distributions in this fixture only.
        owner.execute("SET LOCAL session_replication_role=replica")
        owner.execute("""
            INSERT INTO koinon_chat_tool_results(id,run_id,kind,payload,created_at)
            SELECT 'audit-result-'||i,'unrelated-'||i,
                CASE WHEN i<=1000 THEN 'answer_release' ELSE 'search' END,
                jsonb_build_object('release',jsonb_build_object(
                  'result_pins',jsonb_build_array(jsonb_build_object('id','missing-'||i)))),
                now() + i*interval '1 second' FROM generate_series(1,11000) i""")
        owner.execute("ANALYZE koinon_chat_tool_results")

        def plan(statement, *arguments):
            return "\n".join(
                row[0] for row in owner.execute("EXPLAIN (ANALYZE, BUFFERS) " + statement, arguments)
            )

        pin = plan(
            """SELECT id FROM koinon_chat_tool_results WHERE kind='answer_release'
                   AND (payload::jsonb#>'{release,result_pins}')
                     @> jsonb_build_array(jsonb_build_object('id',%s::text))""",
            "missing-700",
        )
        tail = plan("""SELECT id FROM koinon_chat_tool_results WHERE kind='answer_release'
                    AND (created_at,id)<=(now()+interval '500 seconds','z')
                    ORDER BY created_at DESC,id DESC LIMIT 1""")
        selected = plan(
            """SELECT id FROM koinon_chat_tool_results WHERE id=ANY(%s)""",
            [f"audit-result-{i}" for i in range(1, 201)],
        )
        run = plan(
            """SELECT id FROM koinon_chat_tool_results WHERE kind='answer_release' AND run_id=%s""",
            case.ids["run"],
        )
        # Inspect the actual admission query, including the current-result join, at full selection.
        from psycopg import sql

        budget_sql = owner.execute(
            "SELECT prosrc FROM pg_proc WHERE oid='koinon_audit_material_bytes(text[])'::regprocedure"
        ).fetchone()[0]
        owner.execute("PREPARE coverage_material(text[]) AS " + budget_sql.replace("keys", "$1"))
        budget_plan = plan(
            sql.SQL("EXECUTE coverage_material({})")
            .format(sql.Literal([f"audit-result-{i}" for i in range(1, 201)]))
            .as_string(owner)
        )
        assert "Seq Scan on koinon_chat_tool_results" not in budget_plan, budget_plan
        assert "ix_audit_named_result_pins" in pin, pin
        assert "ix_answer_release_keyset" in tail, tail
        assert "Index" in run and "Seq Scan" not in run, run
        assert "Index" in selected and "Seq Scan" not in selected, selected
        owner.rollback()


def test_forward_upgrade_expires_old_certificate_and_preserves_answer_bytes():
    from alembic import command
    from test_release_proof_postgres import ROOT, load
    from test_release_proof_postgres import publish as predecessor

    fixture = _proof_database("koinon_0077b_memory_context")
    db = next(fixture)
    try:
        case = seed(db, catalog=True)
        predecessor(db, case)

        def stored():
            return call(
                db,
                None,
                "SELECT encode(state_sha256,'hex') FROM koinon_answer_release_proofs "
                "WHERE release_result_id=%s",
                case.ids["release"],
            )

        before = stored()
        epoch = call(db, None, "SELECT koinon_cutover_release_proofs(%s)", "e" * 64)
        # A different, empty tenant already has a certificate at the predecessor revision.
        job = uuid4().hex

        def maintenance(query, *args):
            return call(db, "maintenance", query, *args)

        claim = maintenance("SELECT koinon_claim_release_coverage(%s,'claim','empty-tenant',%s)", job, epoch)
        audit = maintenance("SELECT koinon_begin_release_audit(%s,'claim',%s)", job, claim["revision"])
        audit = maintenance(
            "SELECT koinon_page_release_audit(%s,%s,%s,1)", job, audit["audit_token"], audit["revision"]
        )["claim"]
        assert maintenance(
            "SELECT koinon_finish_release_audit(%s,%s,%s)", job, audit["audit_token"], audit["revision"]
        )
        with db.engine.connect() as connection:
            migrations = load("deploy/migrate.py")
            config = migrations.history_config(
                "native", ROOT / "deploy/migrations/native_versions", connection
            )
            command.upgrade(config, "koinon_0078_memory_audit")
            connection.commit()
        assert stored() == before
        assert not maintenance("SELECT koinon_release_projection_coverage(%s)", job)["ready"]
    finally:
        fixture.close()


@pytest.mark.parametrize("ceiling", ["authority_bytes", "combined_bytes", "authority_rows"])
async def test_origin_preflight_reserves_the_whole_selected_batch(database, ceiling):
    from psycopg.types.json import Jsonb
    from test_memory_original_publication_postgres import replace_manifest

    db = database
    cases = [seed(db, catalog=True) for _ in range(3)]
    requests = []
    for case in cases:
        seed_memory(db, case)
        body = call(
            db,
            None,
            "SELECT manifest_json FROM koinon_chat_memory_manifests WHERE generation_id=%s",
            case.ids["generation"],
        )
        body["authority_sha256"] = "a" * 64
        replace_manifest(db, case, body)
        if ceiling == "combined_bytes":
            with psycopg.connect(str(db.url)) as owner:
                owner.execute(
                    """INSERT INTO koinon_chat_tool_results(id,run_id,kind,payload,created_at)
                    VALUES (%s,%s,'other',jsonb_build_object('bytes',repeat('a',12800000)),now())""",
                    (uuid4().hex, case.ids["run"]),
                )
        release = await publish(db, case, case.now)
        requests.append(
            dict(
                release_result_id=release,
                projection_version=1,
                run_id=case.ids["run"],
                message_id=case.ids["message"],
                tenant_id=case.ids["tenant"],
                owner_subject="issuer|owner",
                thread_id=case.ids["thread"],
                memory_environment={"deployment": "0" * 64, "managed": False, "issuer": None},
            )
        )

    def compare(batch):
        return call(
            db,
            "api",
            "SELECT count(*) FROM koinon_compare_release_context(%s) p WHERE p ? 'memory'",
            Jsonb(batch),
        )

    def scale(case, amount):
        with psycopg.connect(str(db.url)) as owner:
            if ceiling == "authority_rows":
                owner.execute(
                    """INSERT INTO lattice_memberships(id,tenant_id,subject,role,active,created_at)
                    SELECT %s||i,%s,'issuer|owner','reader',true,now() FROM generate_series(1,%s) i
                    ON CONFLICT(id) DO NOTHING""",
                    (case.ids["tenant"], case.ids["tenant"], amount),
                )
            else:
                owner.execute(
                    """INSERT INTO koinon_organization_chat_settings
                    (tenant_id,memory_policy_json,revision,updated_by,updated_at)
                    VALUES (%s,jsonb_build_object('pad',repeat('p',%s)),1,'sizing',now())
                    ON CONFLICT(tenant_id) DO UPDATE SET memory_policy_json=excluded.memory_policy_json""",
                    (case.ids["tenant"], amount),
                )

    below, above = {
        "authority_rows": (4000, 4120),
        "authority_bytes": (4100000, 4250000),
        "combined_bytes": (3850000, 4050000),
    }[ceiling]
    for case in cases[:2]:
        scale(case, below)
    scale(cases[2], above * 2)
    assert compare(requests[:2]) == 2
    for case in cases[:2]:
        scale(case, above)
    assert compare(requests[:1]) == 1
    with pytest.raises(psycopg.Error) as exceeded:
        compare(requests[:2])
    assert exceeded.value.sqlstate == "P5501"
