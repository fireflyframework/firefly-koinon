# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Real migrated PostgreSQL proof and role boundaries on an owned disposable DB."""

import importlib.util
import json
import os
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
import sqlalchemy as sa
from alembic import command
from psycopg import sql
from psycopg.types.json import Json, Jsonb
from sqlalchemy.engine import make_url

from koinon.answers.contexts import context_hash
from koinon.answers.receipts import AnswerRelease, digest, text_digest, verified_release
from koinon.answers.release_proof_dtos import ReleaseProofCapture, ReleaseProofIdentity
from koinon.assistants.entities import (
    AgentConfiguration,
    ChatMessage,
    ChatRun,
    ChatThread,
    Provider,
    ToolResult,
)
from koinon.catalog.entities import CatalogEntry, Tenant

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[3]


def load(path):
    spec = importlib.util.spec_from_file_location(Path(path).stem, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def proof_database():
    yield from _proof_database("koinon_0057_proof_indexes")


@pytest.fixture
def coverage_database():
    yield from _proof_database("koinon_0060_release_coverage")


@pytest.fixture
def previous_head_database():
    yield from _proof_database("koinon_0059_structure_proofs")


@pytest.fixture
def previous_memory_database():
    yield from _proof_database("koinon_0061_memory_integrity")


@pytest.fixture
def integrity_database():
    yield from _proof_database("koinon_0062_memory_writer_roles")


def _proof_database(head):
    uri = os.environ.get("KOINON_ANSWER_PROOF_TEST_PG_URL")
    if not uri:
        pytest.skip("Requires an explicitly owned proof PostgreSQL fixture")
    base = make_url(uri)
    assert base.host == "127.0.0.1" and base.port in {5439, 55439, 55440}
    suffix = uuid4().hex[:12]
    database = "release_proof_" + suffix
    roles = {kind: "proof_" + kind + "_" + suffix for kind in ("api", "publisher", "maintenance")}
    target = base.set(database=database)
    engine = sa.create_engine(target.set(drivername="postgresql+psycopg"))
    with psycopg.connect(uri, autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(sql.Identifier(database))
        )
        for role in roles.values():
            admin.execute(
                sql.SQL(
                    "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS"
                ).format(sql.Identifier(role))
            )
    try:
        migrations = load("deploy/migrate.py")
        if head == "heads":
            migrations.migrate(str(target))
        else:
            with engine.connect() as connection:
                config = migrations.history_config(
                    "native", ROOT / "deploy/migrations/native_versions", connection
                )
                command.upgrade(config, head)
                connection.commit()
        provisioner = load("deploy/provision_roles.py")
        with psycopg.connect(str(target)) as admin:
            for kind, role in roles.items():
                provisioner.grant_release_proof_role(admin, role, kind=kind)
                if kind != "maintenance":
                    for table in (
                        "koinon_chat_threads",
                        "koinon_chat_runs",
                        "koinon_chat_messages",
                        "koinon_chat_tool_results",
                        "koinon_chat_events",
                    ):
                        provisioner.grant_table(admin, table, role)
        yield SimpleNamespace(url=target, engine=engine, roles=roles, provisioner=provisioner)
    finally:
        engine.dispose()
        # Only this invocation's UUID-named disposable objects are removed.
        with psycopg.connect(uri, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
            for role in roles.values():
                admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


def seed(db, *, value=10.0, sources=True, catalog=False, conversation=None):
    suffix = uuid4().hex[:12]
    ids = {
        name: name + "_" + suffix
        for name in (
            "tenant",
            "provider",
            "agent",
            "thread",
            "user",
            "message",
            "run",
            "generation",
            "pin",
            "release",
        )
    }
    if conversation is not None:
        for field in ("tenant", "provider", "agent", "thread"):
            ids[field] = conversation.ids[field]
    now = datetime.now(UTC)
    refs = [
        dict(
            id="source-" + letter,
            kind="document",
            asset_id=f"asset-{letter}-{suffix}" if catalog else "asset-" + letter,
            title="Protected title " + letter,
            source_version_id="version-" + letter,
            extraction_id="extract-" + letter,
            source_part_id="part-" + letter,
            source_part_sha256=letter * 64,
            used_revision="source-part-sha256:" + letter * 64,
            page_basis="recorded_loader",
            recorded_page=1,
        )
        for letter in ("a", "b")
    ]
    payload = {
        "generation_id": ids["generation"],
        "number": value,
        "asset_ids": [ref["asset_id"] for ref in refs],
        "source_manifest": {"version": 1, "complete": True, "sources": refs},
    }
    artifacts = [{"id": ids["pin"], "run_id": ids["run"]}]
    with db.engine.begin() as c:
        if conversation is None:
            c.execute(Tenant.__table__.insert().values(id=ids["tenant"], name="Proof test"))
            c.execute(
                Provider.__table__.insert().values(
                    id=ids["provider"],
                    tenant_id=ids["tenant"],
                    name="Test",
                    kind="openai",
                    base_url="http://invalid.test",
                )
            )
            c.execute(
                AgentConfiguration.__table__.insert().values(
                    id=ids["agent"],
                    tenant_id=ids["tenant"],
                    provider_id=ids["provider"],
                    name="Test",
                    model_id="test",
                )
            )
            c.execute(
                ChatThread.__table__.insert().values(
                    id=ids["thread"], tenant_id=ids["tenant"], subject="issuer|owner", title="Test"
                )
            )
        c.execute(
            ChatMessage.__table__.insert().values(
                id=ids["user"], thread_id=ids["thread"], role="user", text="Question"
            )
        )
        c.execute(
            ChatMessage.__table__.insert().values(
                id=ids["message"],
                thread_id=ids["thread"],
                role="assistant",
                text="Answer",
                artifacts=artifacts,
            )
        )
        c.execute(
            ChatRun.__table__.insert().values(
                id=ids["run"],
                tenant_id=ids["tenant"],
                thread_id=ids["thread"],
                message_id=ids["message"],
                user_message_id=ids["user"],
                agent_id=ids["agent"],
                agent_revision=1,
                provider_revision=1,
                client_request_id=suffix,
                payload_hash="0" * 64,
                status="running",
                worker_id="worker",
                attempts=1,
                lease_until=now + timedelta(minutes=10),
            )
        )
        c.execute(
            ToolResult.__table__.insert().values(
                id=ids["generation"],
                run_id=ids["run"],
                kind="generation",
                payload={"generation": {"start_sequence": 1}},
                created_at=now,
            )
        )
        c.execute(
            ToolResult.__table__.insert().values(
                id=ids["pin"], run_id=ids["run"], kind="search", payload=payload
            )
        )
    receipt = AnswerRelease(
        run_id=ids["run"],
        message_id=ids["message"],
        tenant_id=ids["tenant"],
        generation_id=ids["generation"],
        publication_sequence=2,
        outcome="grounded",
        text_sha256=text_digest("Answer"),
        citations_sha256=digest([]),
        artifacts_sha256=digest(artifacts),
        policy_sha256=digest({}),
        fact_ids=("fact",),
        result_pins=({"id": ids["pin"], "sha256": digest({"kind": "search", "payload": payload})},),
        source_refs=refs[:1] if sources else (),
        created_at=now,
    )
    seal = digest(receipt.model_dump(mode="json"))
    release = {
        "release": receipt.model_dump(mode="json"),
        "seal_sha256": seal,
        "generation_id": ids["generation"],
        "reset_sequence": 0,
        "context_sha256": context_hash(seal, 0),
    }
    case = SimpleNamespace(ids=ids, release=release, payload=payload, artifacts=artifacts, now=now)
    if catalog:
        seed_source_catalog(db, case)
    return case


def insert_release(connection, case):
    connection.execute(
        "INSERT INTO koinon_chat_tool_results(id,run_id,kind,payload,created_at) "
        "VALUES(%s,%s,'answer_release',%s,%s)",
        (case.ids["release"], case.ids["run"], Json(case.release), case.now),
    )


def capture(connection, case):
    value = connection.execute(
        "SELECT public.koinon_capture_release_proof(%s)", (case.ids["release"],)
    ).fetchone()[0]
    return ReleaseProofCapture.model_validate(value)


def publish(db, case, *, connection=None):
    scope = (
        nullcontext(connection)
        if connection is not None
        else psycopg.connect(str(db.url.set(username=db.roles["publisher"])))
    )
    with scope as worker:
        insert_release(worker, case)
        # The unchanged verifier is executed over authoritative persisted rows.
        message = worker.execute(
            "SELECT text,citations,artifacts,answer_policy FROM koinon_chat_messages WHERE id=%s",
            (case.ids["message"],),
        ).fetchone()
        rows = worker.execute(
            "SELECT id,run_id,kind,payload,created_at FROM koinon_chat_tool_results WHERE run_id=%s",
            (case.ids["run"],),
        ).fetchall()
        assert (
            verified_release(
                SimpleNamespace(
                    id=case.ids["message"],
                    text=message[0],
                    citations=message[1],
                    artifacts=message[2],
                    answer_policy=message[3],
                ),
                [
                    SimpleNamespace(id=r[0], run_id=r[1], kind=r[2], payload=r[3], created_at=r[4])
                    for r in rows
                ],
            )
            is not None
        )
        state = capture(worker, case)
        result = worker.execute(
            "SELECT public.koinon_publish_release_proof(%s,%s,'worker',1)",
            (case.ids["release"], state.state_sha256),
        ).fetchone()[0]
        assert ReleaseProofIdentity.model_validate(result).header.release_result_id == case.ids["release"]
    return state


def compare(db, case, source="source-a"):
    request = dict(
        tenant_id=case.ids["tenant"],
        owner_subject="issuer|owner",
        thread_id=case.ids["thread"],
        run_id=case.ids["run"],
        message_id=case.ids["message"],
        release_result_id=case.ids["release"],
        projection_version=1,
        source_reference_id=source,
    )
    with psycopg.connect(str(db.url.set(username=db.roles["api"]))) as api:
        return api.execute(
            "SELECT * FROM public.koinon_compare_release_proofs(%s)", (Jsonb([request]),)
        ).fetchall()


def test_migrated_proof_contains_only_receipt_selected_source(proof_database):
    case = seed(proof_database)
    state = publish(proof_database, case)
    assert [s.source_reference_id for s in state.sources] == ["source-a"]
    assert state.sources[0].supporting_result_ids == (case.ids["pin"],)
    result = compare(proof_database, case)
    assert len(result) == 1 and result[0][0]["source"]["source_part_id"] == "part-a"
    assert "Protected title" not in json.dumps(result) and "Answer" not in json.dumps(result)
    assert compare(proof_database, case, "source-b") == []


@pytest.mark.parametrize("corruption", ["delete_source", "substitute_source", "delete_pin"])
def test_deleted_requested_proof_child_denies_comparison(proof_database, corruption):
    db = proof_database
    case = seed(db)
    publish(db, case)
    with psycopg.connect(str(db.url)) as owner:
        # A damaged restore or privileged corruption must fail closed at read time.
        table = (
            "koinon_answer_release_proof_pins"
            if corruption == "delete_pin"
            else "koinon_answer_release_proof_sources"
        )
        owner.execute(sql.SQL("ALTER TABLE {} DISABLE TRIGGER USER").format(sql.Identifier(table)))
        statement = (
            sql.SQL("UPDATE {} SET asset_id='substituted' WHERE release_result_id=%s")
            if corruption == "substitute_source"
            else sql.SQL("DELETE FROM {} WHERE release_result_id=%s")
        )
        owner.execute(statement.format(sql.Identifier(table)), (case.ids["release"],))
        owner.execute(sql.SQL("ALTER TABLE {} ENABLE TRIGGER USER").format(sql.Identifier(table)))
    assert compare(db, case) == []


def test_context_comparison_preserves_verified_noncontributors(proof_database):
    db = proof_database
    case = seed(db)
    publish(db, case)
    request = dict(
        tenant_id=case.ids["tenant"],
        owner_subject="issuer|owner",
        thread_id=case.ids["thread"],
        run_id=case.ids["run"],
        message_id=case.ids["message"],
        release_result_id=case.ids["release"],
        projection_version=1,
        source_reference_id="unrelated-source",
    )
    with psycopg.connect(str(db.url.set(username=db.roles["api"]))) as api:
        result = api.execute(
            "SELECT * FROM public.koinon_compare_release_context(%s)", (Jsonb([request]),)
        ).fetchall()
    assert len(result) == 1
    assert result[0][0]["header"]["release_result_id"] == case.ids["release"]
    assert result[0][0]["source"] is None
    assert compare(db, case, "unrelated-source") == []


@pytest.mark.parametrize("before,after", [(10.0, "10"), (-0.0, "0")])
def test_equal_jsonb_numbers_cannot_hide_native_pin_change(proof_database, before, after):
    case = seed(proof_database, value=before)
    publish(proof_database, case)
    with psycopg.connect(str(proof_database.url)) as owner:
        raw = owner.execute(
            "SELECT payload::text FROM koinon_chat_tool_results WHERE id=%s", (case.ids["pin"],)
        ).fetchone()[0]
        changed = raw.replace('"number": ' + str(before), '"number": ' + after)
        assert changed != raw
        assert owner.execute("SELECT %s::jsonb=%s::jsonb", (raw, changed)).fetchone()[0]
        owner.execute(
            "UPDATE koinon_chat_tool_results SET payload=%s::json WHERE id=%s", (changed, case.ids["pin"])
        )
    assert compare(proof_database, case) == []


def test_completion_fields_do_not_invalidate_but_new_generation_does(proof_database):
    case = seed(proof_database)
    publish(proof_database, case)
    with psycopg.connect(str(proof_database.url)) as owner:
        owner.execute(
            "UPDATE koinon_chat_runs SET "
            "status='completed',sequence=99,worker_id=NULL,lease_until=NULL WHERE id=%s",
            (case.ids["run"],),
        )
        owner.execute(
            "UPDATE koinon_chat_tool_results SET "
            "payload=jsonb_set(payload::jsonb,'{generation,finished_at}','\"later\"')::json WHERE id=%s",
            (case.ids["generation"],),
        )
    assert len(compare(proof_database, case)) == 1
    with psycopg.connect(str(proof_database.url)) as owner:
        owner.execute(
            "INSERT INTO koinon_chat_tool_results(id,run_id,kind,payload,created_at) "
            "VALUES(%s,%s,'generation',%s,now())",
            ("new_" + case.ids["generation"], case.ids["run"], Json({"generation": {"start_sequence": 100}})),
        )
    assert compare(proof_database, case) == []


def test_api_cannot_execute_or_switch_to_private_writer(proof_database):
    db = proof_database
    with psycopg.connect(str(db.url.set(username=db.roles["api"])), autocommit=True) as api:
        for statement, params in [
            ("SELECT public.koinon_publish_release_proof('fake','fake','worker',1)", ()),
            ("SELECT public.koinon_backfill_release_proof('fake','fake','job','claim',1)", ()),
            ("SELECT public.koinon_capture_release_proof('fake')", ()),
            ("SELECT public.koinon_prepare_release_backfill('fake','job','claim',1)", ()),
        ]:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                api.execute(statement, params)
        for role in (*db.roles.values(), "koinon_release_proof_owner"):
            if role != db.roles["api"]:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    api.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))


def test_immutability_survives_accidental_table_and_column_overgrant(proof_database):
    db = proof_database
    case = seed(db)
    publish(db, case)
    tables = db.provisioner.RELEASE_PROOF_TABLES[:3]
    with psycopg.connect(str(db.url)) as owner:
        for table in tables:
            owner.execute(
                sql.SQL("GRANT ALL ON TABLE {} TO {}").format(
                    sql.Identifier(table), sql.Identifier(db.roles["api"])
                )
            )
    try:
        with psycopg.connect(str(db.url.set(username=db.roles["api"])), autocommit=True) as api:
            for table in tables:
                for operation in (
                    "UPDATE {} SET projection_version=projection_version",
                    "DELETE FROM {}",
                    "TRUNCATE {} CASCADE",
                ):
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        api.execute(sql.SQL(operation).format(sql.Identifier(table)))
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                api.execute(
                    "INSERT INTO koinon_answer_release_proof_pins SELECT "
                    "release_result_id,projection_version,'forged',result_kind,"
                    "canonical_sha256,native_sha256 "
                    "FROM koinon_answer_release_proof_pins LIMIT 1"
                )
    finally:
        with psycopg.connect(str(db.url)) as owner:
            db.provisioner.grant_release_proof_role(owner, db.roles["api"], kind="api")


@pytest.mark.parametrize(
    "worker_id,forged_state,code",
    [
        ("old-worker", False, "P5504"),
        ("worker", True, "P5503"),
    ],
)
def test_publication_failure_rolls_back_receipt_and_proof(proof_database, worker_id, forged_state, code):
    db = proof_database
    case = seed(db)
    with (
        pytest.raises(psycopg.Error) as error,
        psycopg.connect(str(db.url.set(username=db.roles["publisher"]))) as worker,
    ):
        insert_release(worker, case)
        state = capture(worker, case)
        worker.execute(
            "SELECT public.koinon_publish_release_proof(%s,%s,%s,1)",
            (case.ids["release"], "0" * 64 if forged_state else state.state_sha256, worker_id),
        )
    assert error.value.sqlstate == code
    with psycopg.connect(str(db.url)) as owner:
        assert (
            owner.execute(
                "SELECT count(*) FROM koinon_chat_tool_results WHERE id=%s", (case.ids["release"],)
            ).fetchone()[0]
            == 0
        )
        assert (
            owner.execute(
                "SELECT count(*) FROM koinon_answer_release_proofs WHERE release_result_id=%s",
                (case.ids["release"],),
            ).fetchone()[0]
            == 0
        )


def test_stale_claim_and_blocked_checkpoint_preserve_cursor(proof_database):
    db = proof_database
    case = seed(db)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        claim = maint.execute(
            "SELECT public.koinon_claim_release_projection(%s,'claim',%s)",
            (case.ids["run"], case.ids["tenant"]),
        ).fetchone()[0]
        maint.commit()
        state = capture(maint, case)
        with maint.transaction():
            with pytest.raises(psycopg.Error) as error, maint.transaction():
                maint.execute(
                    "SELECT public.koinon_backfill_release_proof(%s,%s,%s,'stale',%s)",
                    (case.ids["release"], state.state_sha256, claim["job_id"], claim["revision"]),
                )
            assert error.value.sqlstate == "P5504"
        candidate = maint.execute(
            "SELECT * FROM public.koinon_release_projection_candidates(%s,'claim',%s,25)",
            (claim["job_id"], claim["revision"]),
        ).fetchone()[0]
        maint.execute(
            "SELECT public.koinon_checkpoint_release_projection(%s,'claim',%s,%s,%s,'blocked')",
            (claim["job_id"], claim["revision"], candidate["release_result_id"], candidate["created_at"]),
        )
    with psycopg.connect(str(db.url)) as owner:
        assert owner.execute(
            "SELECT state,cursor_release_id,blocked FROM koinon_answer_release_projection_jobs WHERE "
            "job_id=%s",
            (claim["job_id"],),
        ).fetchone() == ("blocked", None, 1)


def test_migration_has_usable_identity_indexes(proof_database):
    noise = seed(proof_database)
    with psycopg.connect(str(proof_database.url)) as owner:
        owner.execute(
            """INSERT INTO koinon_chat_tool_results(id,run_id,kind,payload,created_at)
          SELECT %s||n::text,%s,'search','{}',now() FROM generate_series(1,20000) n""",
            ("noise_" + noise.ids["pin"], noise.ids["run"]),
        )
        owner.execute(
            """INSERT INTO koinon_chat_events(id,run_id,sequence,type,data,created_at)
          SELECT %s||n::text,%s,n,'other','{}',now() FROM generate_series(1,20000) n""",
            ("noise_" + noise.ids["pin"], noise.ids["run"]),
        )
        owner.execute("ANALYZE koinon_chat_tool_results")
        owner.execute("ANALYZE koinon_chat_events")
        for query, index in (
            (
                "SELECT id FROM koinon_chat_tool_results WHERE kind='answer_release' ORDER BY "
                "created_at,id LIMIT 25",
                "ix_answer_release_keyset",
            ),
            (
                "SELECT id FROM koinon_chat_tool_results WHERE run_id='selected' AND "
                "kind='generation' ORDER BY id",
                "ix_answer_result_selector",
            ),
            (
                "SELECT sequence FROM koinon_chat_events WHERE run_id='selected' AND "
                "type='message_reset' ORDER BY sequence DESC LIMIT 1",
                "ix_answer_event_selector",
            ),
        ):
            plan = owner.execute("EXPLAIN (FORMAT JSON) " + query).fetchone()[0]
            serialized = json.dumps(plan)
            assert "Seq Scan" not in serialized and "Index" in serialized
            assert owner.execute(
                "SELECT indisvalid FROM pg_index WHERE indexrelid=to_regclass(%s)", (index,)
            ).fetchone() == (True,)


def test_capture_classifies_bounds_and_ambiguous_generations(proof_database):
    db = proof_database
    case = seed(db)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
        owner.execute(
            """INSERT INTO koinon_chat_tool_results(id,run_id,kind,payload,created_at)
          SELECT %s,run_id,kind,payload,created_at FROM koinon_chat_tool_results WHERE id=%s""",
            ("tie_" + case.ids["generation"], case.ids["generation"]),
        )
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"])), autocommit=True) as maint:
        with pytest.raises(psycopg.Error) as error:
            capture(maint, case)
        assert error.value.sqlstate == "P5502"
    with psycopg.connect(str(db.url)) as owner:
        owner.execute(
            """INSERT INTO koinon_chat_tool_results(id,run_id,kind,payload,created_at)
          SELECT %s||n::text,%s,'search','{}',now() FROM generate_series(1,2001) n""",
            ("bound_" + case.ids["pin"], case.ids["run"]),
        )
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"])), autocommit=True) as maint:
        with pytest.raises(psycopg.Error) as error:
            capture(maint, case)
        assert error.value.sqlstate == "P5501"


def test_incomplete_provenance_retains_valid_receipt_without_document_entry(proof_database):
    db = proof_database
    case = seed(db)
    case.payload["source_manifest"]["complete"] = False
    case.release["release"]["result_pins"][0]["sha256"] = digest({"kind": "search", "payload": case.payload})
    case.release["seal_sha256"] = digest(case.release["release"])
    case.release["context_sha256"] = context_hash(case.release["seal_sha256"], 0)
    with psycopg.connect(str(db.url)) as owner:
        owner.execute(
            "UPDATE koinon_chat_tool_results SET payload=%s WHERE id=%s",
            (Json(case.payload), case.ids["pin"]),
        )
    state = publish(db, case)
    assert not state.header.provenance_complete and state.sources == ()
    assert len(compare(db, case, None)) == 1
    assert compare(db, case) == []


def test_deferred_constraint_rejects_header_without_exact_children(proof_database):
    db = proof_database
    case = seed(db)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
        state = capture(owner, case)
    header = state.header.model_dump(mode="json")
    header.update(
        state_sha256=state.state_sha256,
        verifier="fixture",
        writer_kind="backfill",
        maintenance_claim_id="fixture",
        created_at=case.now.isoformat(),
    )
    for field in (
        "state_sha256",
        "canonical_seal_sha256",
        "release_native_sha256",
        "message_native_sha256",
        "selection_native_sha256",
        "active_selector_sha256",
    ):
        header[field] = "\\x" + header[field]
    with pytest.raises(psycopg.errors.CheckViolation), psycopg.connect(str(db.url)) as owner:
        owner.execute("SET LOCAL ROLE koinon_release_proof_owner")
        owner.execute(
            """INSERT INTO koinon_answer_release_proofs
          SELECT (jsonb_populate_record(NULL::koinon_answer_release_proofs,%s)).*""",
            (Jsonb(header),),
        )
    with psycopg.connect(str(db.url)) as owner:
        assert (
            owner.execute(
                "SELECT count(*) FROM koinon_answer_release_proofs WHERE release_result_id=%s",
                (case.ids["release"],),
            ).fetchone()[0]
            == 0
        )


@pytest.fixture(scope="module")
def native_read_proof_database():
    yield from _proof_database("heads")


def capture_with_native_read(db, *, changed=None, cite_observed=False):
    case = seed(db)
    # A corpus enumeration can observe metadata for an asset that supplies no cited text.
    case.payload["asset_ids"].append("observed-only")
    read = {
        "result_id": case.ids["pin"],
        "generation_id": case.ids["generation"],
        "stage": "rlm.corpus",
        "domain": "documents",
        "tenant_id": case.ids["tenant"],
        "workspace_id": "workspace",
        "entity_id": "observed-only",
        "content_sha256": "c" * 64,
        "source_ids": ["observed-source"],
        "read_kind": "metadata",
    }
    case.payload["native_reads"] = [read]
    if changed:
        key, value = changed
        if key in {"asset_ids", "origin_token_id"}:
            case.payload[key] = value
        else:
            read[key] = value
    if cite_observed:
        case.release["release"]["source_refs"].append(
            dict(case.release["release"]["source_refs"][0], id="metadata-only", asset_id="observed-only")
        )
    case.release["release"]["result_pins"][0]["sha256"] = digest({"kind": "search", "payload": case.payload})
    case.release["seal_sha256"] = digest(case.release["release"])
    case.release["context_sha256"] = context_hash(case.release["seal_sha256"], 0)
    with psycopg.connect(str(db.url)) as owner:
        owner.execute(
            "UPDATE koinon_chat_tool_results SET payload=%s WHERE id=%s",
            (Json(case.payload), case.ids["pin"]),
        )
        insert_release(owner, case)
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maintenance:
        return capture(maintenance, case)


@pytest.mark.parametrize("cite_observed", [False, True])
def test_observed_native_assets_do_not_become_citation_sources(native_read_proof_database, cite_observed):
    state = capture_with_native_read(native_read_proof_database, cite_observed=cite_observed)
    assert state.header.provenance_complete is not cite_observed
    assert [(source.asset_id, source.source_reference_id) for source in state.sources] == [
        ("asset-a", "source-a")
    ]


@pytest.mark.parametrize(
    "changed",
    [
        ("result_id", "other-result"),
        ("generation_id", "prior-generation"),
        ("tenant_id", "other-tenant"),
        ("origin_token_id", "other-token"),
        ("asset_ids", ["asset-a", "asset-b", "observed-only", "unobserved"]),
        ("asset_ids", ["asset-a", "asset-b"]),
        ("entity_id", None),
    ],
)
def test_mismatched_native_pin_scope_rejects_proof(native_read_proof_database, changed):
    with pytest.raises(psycopg.Error) as failure:
        capture_with_native_read(native_read_proof_database, changed=changed)
    assert failure.value.sqlstate == "P5503"


def test_native_scope_upgrade_preserves_legacy_proof_identity_and_permissions():
    def function_properties(connection):
        return connection.execute(
            """SELECT proowner::regrole::text,proacl::text,prosecdef,proconfig FROM pg_proc
               WHERE oid='public.koinon_capture_release_proof(text)'::regprocedure"""
        ).fetchone()

    for db in _proof_database("koinon_0100_feed_indexes"):
        case = seed(db)
        with psycopg.connect(str(db.url)) as owner:
            insert_release(owner, case)
            previous = capture(owner, case)
            properties = function_properties(owner)
        with db.engine.begin() as connection:
            config = load("deploy/migrate.py").history_config(
                "native", ROOT / "deploy/migrations/native_versions", connection
            )
            command.upgrade(config, "koinon_0101_native_proof_scope")
        with psycopg.connect(str(db.url)) as owner:
            assert capture(owner, case) == previous
            assert function_properties(owner) == properties
        assert capture_with_native_read(db).header.provenance_complete


def test_source_conflict_is_not_silently_dropped(proof_database):
    db = proof_database
    case = seed(db)
    conflicting = dict(case.payload["source_manifest"]["sources"][0], source_part_id="conflicting")
    case.payload["source_manifest"]["sources"].append(conflicting)
    with psycopg.connect(str(db.url)) as owner:
        owner.execute(
            "UPDATE koinon_chat_tool_results SET payload=%s WHERE id=%s",
            (Json(case.payload), case.ids["pin"]),
        )
        insert_release(owner, case)
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"])), autocommit=True) as maint:
        with pytest.raises(psycopg.Error) as error:
            capture(maint, case)
        assert error.value.sqlstate == "P5503"


def test_backfill_commits_exact_proof_and_checkpoint_together(proof_database):
    db = proof_database
    case = seed(db)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        claim = maint.execute(
            "SELECT public.koinon_claim_release_projection(%s,'claim',%s)",
            (case.ids["run"], case.ids["tenant"]),
        ).fetchone()[0]
        maint.commit()
        state = capture(maint, case)
        maint.execute(
            "SELECT public.koinon_backfill_release_proof(%s,%s,%s,'claim',%s)",
            (case.ids["release"], state.state_sha256, claim["job_id"], claim["revision"]),
        )
        maint.execute(
            "SELECT public.koinon_checkpoint_release_projection(%s,'claim',%s,%s,%s,'projected')",
            (claim["job_id"], claim["revision"], case.ids["release"], case.now),
        )
    assert len(compare(db, case)) == 1
    with psycopg.connect(str(db.url)) as owner:
        assert owner.execute(
            "SELECT state,projected FROM koinon_answer_release_projection_jobs WHERE job_id=%s",
            (claim["job_id"],),
        ).fetchone() == ("complete", 1)


@pytest.mark.parametrize(
    "original,changed",
    [
        ('{"number":1e1}', '{"number":10}'),
        ('{"number":-0.0}', '{"number":0}'),
        ('{"text":"é"}', '{"text":"\\u00e9"}'),
        ('{"a":1,"b":2}', '{"b":2,"a":1}'),
        ('{"nested":[null,1e1]}', '{"nested":[null,10]}'),
    ],
)
def test_native_hash_preserves_json_lexemes(proof_database, original, changed):
    with psycopg.connect(str(proof_database.url)) as owner:
        row = owner.execute(
            """SELECT %s::jsonb=%s::jsonb,
          public.koinon_release_native_hash('fixture',jsonb_build_array(%s::json::text))
          <>public.koinon_release_native_hash('fixture',jsonb_build_array(%s::json::text))""",
            (original, changed, original, changed),
        ).fetchone()
        assert row == (True, True)
        assert owner.execute("""SELECT
          public.koinon_release_native_hash('fixture',jsonb_build_array(NULL::text))
          <>public.koinon_release_native_hash('fixture',jsonb_build_array('null'::json::text))""").fetchone()[
            0
        ]


def test_fresh_metadata_installs_equivalent_guards(proof_database):
    from pyfly.data.relational.sqlalchemy import Base

    from koinon.answers.release_proof_entities import (
        COVERAGE_TABLES,
        INTEGRITY_TABLES,
        MEMORY_TABLES,
        PROOF_TABLES,
    )
    from koinon.assistants.entities import ChatEvent
    from koinon.assistants.history.entities import ChatFolder
    from koinon.assistants.memory.entities import ChatMemoryManifest

    db = proof_database
    name = "proof_metadata_" + uuid4().hex[:12]
    url = db.url.set(database=name)
    engine = sa.create_engine(url.set(drivername="postgresql+psycopg"))
    with psycopg.connect(str(db.url), autocommit=True) as owner:
        owner.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(sql.Identifier(name))
        )
    try:
        tables = [
            model.__table__
            for model in (
                Tenant,
                Provider,
                AgentConfiguration,
                ChatFolder,
                ChatThread,
                ChatMessage,
                ChatRun,
                ChatEvent,
                ToolResult,
                ChatMemoryManifest,
            )
        ]
        Base.metadata.create_all(
            engine, tables=[*tables, *PROOF_TABLES, *COVERAGE_TABLES, *MEMORY_TABLES, *INTEGRITY_TABLES]
        )
        with psycopg.connect(str(url)) as owner:
            for kind, role in db.roles.items():
                db.provisioner.grant_release_proof_role(owner, role, kind=kind)
                if kind != "maintenance":
                    for table in tables:
                        if table.name.startswith("koinon_chat_"):
                            db.provisioner.grant_table(owner, table.name, role)
        fresh = SimpleNamespace(url=url, engine=engine, roles=db.roles, provisioner=db.provisioner)
        case = seed(fresh)
        publish(fresh, case)
        assert len(compare(fresh, case)) == 1
        test_api_cannot_execute_or_switch_to_private_writer(fresh)
        test_immutability_survives_accidental_table_and_column_overgrant(fresh)
        with (
            psycopg.connect(str(url.set(username=db.roles["publisher"]))) as publisher,
            pytest.raises(psycopg.errors.InsufficientPrivilege),
        ):
            publisher.execute("SELECT koinon_prepare_release_memory('missing','job','claim',1,NULL,NULL)")
        with psycopg.connect(str(url)) as owner:
            assert owner.execute(
                "SELECT proof_required FROM koinon_answer_release_coverage_epochs"
            ).fetchone() == (False,)
            assert owner.execute(
                "SELECT count(*) FROM pg_trigger WHERE tgname='release_requires_proof' "
                "AND tgdeferrable AND tginitdeferred"
            ).fetchone() == (1,)
            assert owner.execute(
                "SELECT count(*) FROM pg_trigger WHERE tgname='memory_exact' AND tgdeferrable"
            ).fetchone() == (1,)
    finally:
        engine.dispose()
        with psycopg.connect(str(db.url), autocommit=True) as owner:
            owner.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def test_pin_fingerprint_guard_has_a_causal_mutation_probe(proof_database):
    from koinon.answers.release_proof_guards import BATCH_CONTEXT_SQL

    db = proof_database
    case = seed(db)
    publish(db, case)
    with psycopg.connect(str(db.url)) as owner:
        owner.execute(
            "UPDATE koinon_chat_tool_results SET "
            "payload=jsonb_set(payload::jsonb,'{number}','11')::json WHERE id=%s",
            (case.ids["pin"],),
        )
    assert compare(db, case) == []
    mutant = BATCH_CONTEXT_SQL.replace("WHERE p.valid", "WHERE true")
    assert mutant != BATCH_CONTEXT_SQL
    with psycopg.connect(str(db.url)) as owner:
        installed_compare = owner.execute(
            "SELECT pg_get_functiondef('public.koinon_compare_release_context(jsonb)'::regprocedure)"
        ).fetchone()[0]
    try:
        with psycopg.connect(str(db.url)) as owner:
            owner.execute(mutant)
        # The same denial assertion fails when native-state equality is omitted.
        with pytest.raises(AssertionError):
            assert compare(db, case) == []
    finally:
        with psycopg.connect(str(db.url)) as owner:
            owner.execute(installed_compare)
    assert compare(db, case) == []


def test_prepare_backfill_holds_state_against_competing_mutations(proof_database):
    db = proof_database
    case = seed(db)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        claim = maint.execute(
            "SELECT public.koinon_claim_release_projection(%s,'claim',%s)",
            (case.ids["run"], case.ids["tenant"]),
        ).fetchone()[0]
        maint.commit()
        maint.execute("SET LOCAL lock_timeout='1s'")
        maint.execute("SET LOCAL statement_timeout='5s'")
        prepared = maint.execute(
            "SELECT public.koinon_prepare_release_backfill(%s,%s,'claim',%s)",
            (case.ids["release"], claim["job_id"], claim["revision"]),
        ).fetchone()[0]
        state = ReleaseProofCapture.model_validate(prepared)
        with psycopg.connect(str(db.url), autocommit=True) as competing:
            competing.execute("SET lock_timeout='10ms'")
            for statement, parameters in (
                ("UPDATE koinon_chat_tool_results SET payload='{}' WHERE id=%s", (case.ids["pin"],)),
                ("UPDATE koinon_chat_messages SET text='changed' WHERE id=%s", (case.ids["message"],)),
                (
                    """INSERT INTO koinon_chat_events(id,run_id,sequence,type,data,created_at)
                  VALUES(%s,%s,200,'message_reset','{}',now())""",
                    ("reset_" + case.ids["run"], case.ids["run"]),
                ),
            ):
                with pytest.raises(psycopg.errors.LockNotAvailable):
                    competing.execute(statement, parameters)
        assert capture(maint, case) == state
        maint.execute(
            "SELECT public.koinon_backfill_release_proof(%s,%s,%s,'claim',%s)",
            (case.ids["release"], state.state_sha256, claim["job_id"], claim["revision"]),
        )
    assert len(compare(db, case)) == 1


def test_prepare_rejects_stale_claim_before_waiting_for_parent_locks(proof_database):
    db = proof_database
    case = seed(db)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        claim = maint.execute(
            "SELECT public.koinon_claim_release_projection(%s,'claim',%s)",
            (case.ids["run"], case.ids["tenant"]),
        ).fetchone()[0]
    with psycopg.connect(str(db.url)) as owner:
        owner.execute("SELECT id FROM koinon_chat_runs WHERE id=%s FOR UPDATE", (case.ids["run"],))
        with psycopg.connect(str(db.url.set(username=db.roles["maintenance"])), autocommit=True) as maint:
            maint.execute("SET lock_timeout='10ms'")
            with pytest.raises(psycopg.Error) as error:
                maint.execute(
                    "SELECT public.koinon_prepare_release_backfill(%s,%s,'stale',%s)",
                    (case.ids["release"], claim["job_id"], claim["revision"]),
                )
            assert error.value.sqlstate == "P5504"


def claim_coverage(db, case, *, epoch=None):
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        return maint.execute(
            "SELECT public.koinon_claim_release_coverage(%s,'claim',%s,%s)",
            (case.ids["run"], case.ids["tenant"], epoch),
        ).fetchone()[0]


@pytest.mark.parametrize("shape", ["root32", "depth33", "cycle", "missing", "foreign", "missing_asset"])
def test_maintenance_requires_complete_catalog_ancestry(integrity_database, shape):
    db = integrity_database
    case = seed(db)
    count = 33 if shape == "depth33" else 32
    ids = [f"ancestor_{i}_{case.ids['run']}" for i in range(count - 1)] + ["asset-a"]
    with db.engine.begin() as connection:
        for index, identity in enumerate(ids if shape != "missing_asset" else []):
            connection.execute(
                CatalogEntry.__table__.insert().values(
                    id=identity,
                    tenant_id=case.ids["tenant"],
                    kind="folder",
                    name="Private",
                    parent_id=ids[index - 1] if index else None,
                    created_by="issuer|owner",
                )
            )
    with psycopg.connect(str(db.url)) as owner:
        if shape in {"cycle", "missing", "foreign"}:
            owner.execute("ALTER TABLE lattice_catalog DISABLE TRIGGER ALL")
            if shape == "foreign":
                other = seed(db)
                owner.execute(
                    "UPDATE lattice_catalog SET tenant_id=%s WHERE id=%s",
                    (other.ids["tenant"], ids[0]),
                )
            else:
                owner.execute(
                    "UPDATE lattice_catalog SET parent_id=%s WHERE id=%s",
                    (ids[-1] if shape == "cycle" else "absent-parent", ids[0]),
                )
            owner.execute("ALTER TABLE lattice_catalog ENABLE TRIGGER ALL")
        insert_release(owner, case)
    claim = claim_coverage(db, case)
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maintenance:
        parameters = (case.ids["release"], claim["job_id"], claim["revision"])
        query = "SELECT public.koinon_prepare_release_backfill(%s,%s,'claim',%s)"
        if shape == "root32":
            state = maintenance.execute(query, parameters).fetchone()[0]
            assert state["header"]["release_result_id"] == case.ids["release"]
        else:
            with pytest.raises(psycopg.Error) as error:
                maintenance.execute(query, parameters)
            assert error.value.sqlstate in {"P5501", "P5503"}


def test_missing_mapping_sync_state_rejects_partial_source_fence(integrity_database):
    from koinon.answers.release_proof_guards import COMPLETE_MAINTENANCE_FENCE_SQL, MAINTENANCE_FENCE_SQL
    from koinon.integrations.content_sources.entities import PersonalSourceConnection
    from koinon.integrations.content_sources.sync_entities import SourceFolderBinding

    db = integrity_database
    case = seed(db)
    connection_id = "connection_" + case.ids["run"]
    mapping_id = "mapping_" + case.ids["run"]
    with db.engine.begin() as connection:
        connection.execute(
            CatalogEntry.__table__.insert().values(
                id="root",
                tenant_id=case.ids["tenant"],
                kind="workspace",
                name="Private",
                created_by="issuer|owner",
            )
        )
        connection.execute(
            CatalogEntry.__table__.insert().values(
                id="asset-a",
                tenant_id=case.ids["tenant"],
                kind="folder",
                name="Private",
                created_by="issuer|owner",
                parent_id="root",
                workspace_id="root",
                project_id="root",
            )
        )
        connection.execute(
            PersonalSourceConnection.__table__.insert().values(
                id=connection_id,
                tenant_id=case.ids["tenant"],
                owner="issuer|owner",
                provider="google_drive",
            )
        )
        connection.execute(
            sa.Table("koinon_content_mappings", sa.MetaData(), autoload_with=connection)
            .insert()
            .values(
                id=mapping_id,
                tenant_id=case.ids["tenant"],
                owner="issuer|owner",
                connection_id=connection_id,
                provider="google_drive",
                external_subject="opaque",
                issuer="https://invalid.test",
                drive_id="drive",
                root_id="root",
                workspace_id="root",
                project_id="root",
                parent_id="root",
                request_json={},
                request_sha256="0" * 64,
                config_fingerprint="",
                status="reviewed",
                revision=1,
                reviewed_at=datetime.now(UTC),
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
        )
        connection.execute(
            SourceFolderBinding.__table__.insert().values(
                tenant_id=case.ids["tenant"],
                mapping_id=mapping_id,
                remote_folder_id="root",
                local_folder_id="asset-a",
                local_parent_id="root",
                ancestry_json=["root"],
            )
        )
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
    claim = claim_coverage(db, case)
    query = "SELECT public.koinon_prepare_release_backfill(%s,%s,'claim',%s)"
    parameters = (case.ids["release"], claim["job_id"], claim["revision"])

    def rejects_incomplete_fence():
        with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maintenance:
            with pytest.raises(psycopg.Error) as error:
                maintenance.execute(query, parameters)
            assert error.value.sqlstate == "P5503"

    rejects_incomplete_fence()
    try:
        with psycopg.connect(str(db.url)) as owner:
            owner.execute(MAINTENANCE_FENCE_SQL)
        with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
            rejects_incomplete_fence()
    finally:
        with psycopg.connect(str(db.url)) as owner:
            owner.execute(COMPLETE_MAINTENANCE_FENCE_SQL)
    rejects_incomplete_fence()


def test_memory_capture_binds_manifest_absence_and_protected_bytes(integrity_database):
    from koinon.answers.release_proof_dtos import MemoryIntegrityCapture
    from koinon.assistants.memory.dtos import MemoryManifest
    from koinon.assistants.memory.entities import ChatMemoryManifest
    from koinon.organization_chat.dtos import OrganizationMemoryPolicy

    db = integrity_database
    case = seed(db)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
        absent = owner.execute("SELECT koinon_capture_release_memory(%s)", (case.ids["release"],)).fetchone()[
            0
        ]
    assert MemoryIntegrityCapture.model_validate(absent).state == "manifest_absent"
    value = MemoryManifest(
        generation_id=case.ids["generation"],
        run_id=case.ids["run"],
        tenant_id=case.ids["tenant"],
        thread_id=case.ids["thread"],
        subject="issuer|owner",
        mode="current_thread",
        scope_sha256="a" * 64,
        organization_policy_revision=0,
        effective_policy=OrganizationMemoryPolicy(),
        input_sha256="b" * 64,
        created_at=datetime.now(UTC),
    )
    body = value.model_dump(mode="json")
    with db.engine.begin() as connection:
        connection.execute(
            ChatMemoryManifest.__table__.insert().values(
                id="memory",
                generation_id=value.generation_id,
                run_id=value.run_id,
                tenant_id=value.tenant_id,
                subject=value.subject,
                thread_id=value.thread_id,
                start_sequence=1,
                scope_sha256=value.scope_sha256,
                manifest_json=body,
                manifest_sha256=digest(body),
                created_at=value.created_at,
            )
        )
    with psycopg.connect(str(db.url)) as owner:
        observed = owner.execute(
            "SELECT koinon_capture_release_memory(%s)", (case.ids["release"],)
        ).fetchone()[0]
        parsed = MemoryIntegrityCapture.model_validate(observed)
        assert parsed.state == "manifest_present" and parsed.manifest.id == "memory"
        assert observed["native_state_sha256"] != absent["native_state_sha256"]
        owner.execute(
            "UPDATE koinon_chat_memory_manifests SET manifest_json=%s WHERE id='memory'",
            (Json({**body, "input_sha256": "c" * 64, "protected_extra": "DO_NOT_RETURN"}),),
        )
        changed = owner.execute(
            "SELECT koinon_capture_release_memory(%s)", (case.ids["release"],)
        ).fetchone()[0]
        assert changed["native_state_sha256"] != observed["native_state_sha256"]
        assert "DO_NOT_RETURN" not in json.dumps(changed)


def test_private_memory_storage_seals_absence_and_rejects_stale_capture(integrity_database):
    db = integrity_database
    case = seed(db)
    publish(db, case)
    with psycopg.connect(str(db.url)) as owner:
        capture_value = owner.execute(
            "SELECT koinon_capture_release_memory(%s)", (case.ids["release"],)
        ).fetchone()[0]
    with (
        psycopg.connect(str(db.url.set(username=db.roles["api"]))) as reader,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        reader.execute(
            "SELECT koinon_store_release_memory(%s,'publication','worker',1,NULL)",
            (Jsonb(capture_value),),
        )
    with psycopg.connect(str(db.url)) as owner:
        owner.execute("SET LOCAL ROLE koinon_release_proof_owner")
        stored = owner.execute(
            "SELECT koinon_store_release_memory(%s,'publication','worker',1,NULL)", (Jsonb(capture_value),)
        ).fetchone()[0]
        assert stored == capture_value
    with psycopg.connect(str(db.url)) as owner:
        assert (
            owner.execute("SELECT koinon_stored_release_memory(%s)", (case.ids["release"],)).fetchone()[0]
            == capture_value
        )
        with pytest.raises(psycopg.Error) as error, owner.transaction():
            owner.execute("SET LOCAL ROLE koinon_release_proof_owner")
            owner.execute(
                "SELECT koinon_store_release_memory(%s,'publication','worker',1,NULL)",
                (Jsonb({**capture_value, "native_state_sha256": "0" * 64}),),
            )
        assert error.value.sqlstate == "P5503"
    with psycopg.connect(str(db.url)) as owner, pytest.raises(psycopg.errors.InsufficientPrivilege):
        owner.execute("DELETE FROM koinon_answer_memory_attestations")


def seed_memory(db, case, *, remembers=None, attachments=()):
    from koinon.assistants.memory.dtos import MemoryDependency, MemoryManifest, MemoryResultPin
    from koinon.assistants.memory.entities import ChatMemoryManifest
    from koinon.assistants.memory.integrity import original_attachment_digest
    from koinon.organization_chat.dtos import OrganizationMemoryPolicy

    dependency = case if remembers is None else remembers
    with psycopg.connect(str(db.url)) as owner:
        payload = owner.execute(
            "SELECT payload FROM koinon_chat_tool_results WHERE id=%s", (dependency.ids["pin"],)
        ).fetchone()[0]
    dep = MemoryDependency(
        run_id=dependency.ids["run"],
        thread_id=dependency.ids["thread"],
        generation_id=dependency.ids["generation"],
        conversation_title="DO_NOT_RETURN_TITLE",
        user_created_at=datetime.now(UTC),
        user_message_id=dependency.ids["user"],
        answer_message_id=dependency.ids["message"],
        user_sha256=text_digest("Question"),
        answer_sha256=text_digest("Answer"),
        scope_sha256=digest({}),
        attachment_sha256=original_attachment_digest(attachments),
        result_pins=(
            MemoryResultPin(id=dependency.ids["pin"], sha256=digest({"kind": "search", "payload": payload})),
        ),
    )
    memory = MemoryManifest(
        generation_id=case.ids["generation"],
        run_id=case.ids["run"],
        tenant_id=case.ids["tenant"],
        thread_id=case.ids["thread"],
        subject="issuer|owner",
        mode="current_thread",
        scope_sha256=digest({}),
        organization_policy_revision=0,
        effective_policy=OrganizationMemoryPolicy(),
        input_sha256="b" * 64,
        dependencies=(dep,),
        turns=(dep,),
        created_at=datetime.now(UTC),
    )
    body = memory.model_dump(mode="json")
    with db.engine.begin() as connection:
        connection.execute(
            ChatMemoryManifest.__table__.insert().values(
                id="manifest_" + case.ids["run"],
                generation_id=memory.generation_id,
                run_id=memory.run_id,
                tenant_id=memory.tenant_id,
                thread_id=memory.thread_id,
                subject=memory.subject,
                start_sequence=1,
                scope_sha256=memory.scope_sha256,
                manifest_sha256=digest(body),
                manifest_json=body,
                created_at=memory.created_at,
            )
        )


@pytest.mark.parametrize("corruption", [None, "missing_pin", "extra_turn", "substituted_dependency"])
def test_memory_complete_child_guard_is_atomic(integrity_database, corruption):
    from koinon.answers.release_proof_dtos import MemoryIntegrityCapture

    db = integrity_database
    case = seed(db)
    seed_memory(db, case)
    publish(db, case)
    with psycopg.connect(str(db.url)) as owner:
        captured = owner.execute(
            "SELECT koinon_capture_release_memory(%s)", (case.ids["release"],)
        ).fetchone()[0]
    value = MemoryIntegrityCapture.model_validate(captured)
    assert value.dependencies[0].result_pins[0].id == case.ids["pin"]
    assert value.turns == (0,)
    assert "DO_NOT_RETURN_TITLE" not in json.dumps(captured)

    def commit_companion():
        with psycopg.connect(str(db.url)) as owner:
            owner.execute("SET LOCAL ROLE koinon_release_proof_owner")
            stored = owner.execute(
                "SELECT koinon_store_release_memory(%s,'backfill',NULL,NULL,'claim')", (Jsonb(captured),)
            ).fetchone()[0]
            assert stored == captured
            if corruption == "missing_pin":
                owner.execute("ALTER TABLE koinon_answer_memory_pins DISABLE TRIGGER USER")
                owner.execute("DELETE FROM koinon_answer_memory_pins")
            elif corruption == "extra_turn":
                owner.execute(
                    "INSERT INTO koinon_answer_memory_turns SELECT release_result_id,"
                    "release_projection_version,memory_projection_version,1,dependency_ordinal "
                    "FROM koinon_answer_memory_turns"
                )
            elif corruption == "substituted_dependency":
                owner.execute("ALTER TABLE koinon_answer_memory_dependencies DISABLE TRIGGER USER")
                owner.execute("UPDATE koinon_answer_memory_dependencies SET user_sha256=%s", ("0" * 64,))

    if corruption:
        with pytest.raises(psycopg.errors.CheckViolation, match="complete exact memory child set"):
            commit_companion()
    else:
        commit_companion()
    with psycopg.connect(str(db.url)) as owner:
        assert owner.execute("SELECT count(*) FROM koinon_answer_memory_attestations").fetchone()[0] == (
            0 if corruption else 1
        )


def test_integrity_revision_serializes_mutations_without_losing_retried_write(integrity_database):
    db = integrity_database
    case = seed(db)
    with psycopg.connect(str(db.url)) as blocker:
        blocker.execute("SET LOCAL ROLE koinon_release_proof_owner")
        before = blocker.execute("SELECT koinon_lock_release_integrity(true)").fetchone()[0]
        with psycopg.connect(str(db.url)) as mutation:
            with pytest.raises(psycopg.errors.LockNotAvailable):
                mutation.execute(
                    "UPDATE koinon_chat_messages SET text='changed' WHERE id=%s", (case.ids["user"],)
                )
            mutation.rollback()
            assert (
                mutation.execute(
                    "SELECT text FROM koinon_chat_messages WHERE id=%s", (case.ids["user"],)
                ).fetchone()[0]
                == "Question"
            )
    with psycopg.connect(str(db.url)) as mutation:
        mutation.execute("UPDATE koinon_chat_messages SET text='changed' WHERE id=%s", (case.ids["user"],))
    with psycopg.connect(str(db.url)) as observer:
        assert (
            observer.execute("SELECT revision FROM koinon_release_integrity_revision").fetchone()[0] > before
        )
        assert (
            observer.execute(
                "SELECT text FROM koinon_chat_messages WHERE id=%s", (case.ids["user"],)
            ).fetchone()[0]
            == "changed"
        )
    with (
        psycopg.connect(str(db.url.set(username=db.roles["api"]))) as reader,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        reader.execute("SELECT koinon_lock_release_integrity(true)")


def test_integrity_registration_rejects_old_snapshot_transaction(integrity_database):
    db = integrity_database
    with psycopg.connect(str(db.url)) as observer:
        observer.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        observer.execute("SET LOCAL ROLE koinon_release_proof_owner")
        with pytest.raises(psycopg.Error) as error:
            observer.execute("SELECT koinon_lock_release_integrity(true)")
        assert error.value.sqlstate == "P5504"


def seed_source_catalog(db, case):
    with db.engine.begin() as connection:
        for identity in case.payload["asset_ids"]:
            connection.execute(
                CatalogEntry.__table__.insert().values(
                    id=identity,
                    tenant_id=case.ids["tenant"],
                    kind="folder",
                    name="Private",
                    created_by="issuer|owner",
                )
            )


@pytest.mark.parametrize("late", [False, True])
def test_memory_publisher_requires_preparation_before_release_insert(integrity_database, late):
    from koinon.assistants.memory.integrity import verify_recorded_memory_integrity

    db = integrity_database
    case = seed(db)
    seed_source_catalog(db, case)

    def commit_release():
        with psycopg.connect(str(db.url.set(username=db.roles["publisher"]))) as worker:
            if not late:
                worker.execute("SELECT koinon_prepare_memory_publication(%s,'worker',1)", (case.ids["run"],))
            publish(db, case, connection=worker)
            if late:
                worker.execute("SELECT koinon_prepare_memory_publication(%s,'worker',1)", (case.ids["run"],))
            memory = worker.execute(
                "SELECT koinon_prepare_release_memory(%s,NULL,NULL,NULL,'worker',1)", (case.ids["release"],)
            ).fetchone()[0]
            verified = verify_recorded_memory_integrity(
                None,
                (),
                generation_id=case.ids["generation"],
                owner="issuer|owner",
                tenant_id=case.ids["tenant"],
                run_id=case.ids["run"],
                thread_id=case.ids["thread"],
            )
            assert verified.state == memory["state"] == "manifest_absent"
            result = worker.execute(
                "SELECT koinon_publish_release_memory(%s,NULL,NULL,NULL,'worker',1)", (Jsonb(memory),)
            ).fetchone()[0]
            assert result == memory

    if late:
        with pytest.raises(psycopg.Error) as error:
            commit_release()
        assert error.value.sqlstate == "P5504"
    else:
        commit_release()
    with psycopg.connect(str(db.url)) as owner:
        assert owner.execute("SELECT count(*) FROM koinon_answer_memory_attestations").fetchone()[0] == (
            0 if late else 1
        )


def test_memory_source_contention_rolls_back_before_chat_lock(integrity_database):
    db = integrity_database
    case = seed(db)
    seed_source_catalog(db, case)
    with psycopg.connect(str(db.url)) as source:
        source.execute("SELECT id FROM lattice_catalog WHERE id='asset-a' FOR UPDATE")
        with psycopg.connect(str(db.url.set(username=db.roles["publisher"]))) as worker:
            with pytest.raises(psycopg.errors.LockNotAvailable):
                worker.execute("SELECT koinon_prepare_memory_publication(%s,'worker',1)", (case.ids["run"],))
            worker.rollback()
        with psycopg.connect(str(db.url)) as observer:
            assert (
                observer.execute(
                    "SELECT id FROM koinon_chat_runs WHERE id=%s FOR UPDATE NOWAIT", (case.ids["run"],)
                ).fetchone()[0]
                == case.ids["run"]
            )


def test_memory_preparation_rejects_ambiguous_generation(integrity_database):
    db = integrity_database
    case = seed(db)
    seed_source_catalog(db, case)
    with db.engine.begin() as connection:
        connection.execute(
            ToolResult.__table__.insert().values(
                id="ambiguous-generation",
                run_id=case.ids["run"],
                kind="generation",
                payload={"generation": {"start_sequence": 1}},
            )
        )
    with psycopg.connect(str(db.url.set(username=db.roles["publisher"]))) as worker:
        with pytest.raises(psycopg.Error) as error:
            worker.execute("SELECT koinon_prepare_memory_publication(%s,'worker',1)", (case.ids["run"],))
        assert error.value.sqlstate == "P5501"


@pytest.mark.parametrize("mode", ["valid", "wrong_claim", "new_transaction"])
def test_memory_maintenance_requires_exact_same_transaction_claim(integrity_database, mode):
    db = integrity_database
    case = seed(db)
    seed_source_catalog(db, case)
    publish(db, case)
    claim = claim_coverage(db, case)
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        memory = maint.execute(
            "SELECT koinon_prepare_release_memory(%s,%s,'claim',%s,NULL,NULL)",
            (case.ids["release"], claim["job_id"], claim["revision"]),
        ).fetchone()[0]
        if mode == "new_transaction":
            maint.commit()

        def write():
            return maint.execute(
                "SELECT koinon_publish_release_memory(%s,%s,%s,%s,NULL,NULL)",
                (
                    Jsonb(memory),
                    claim["job_id"],
                    "wrong" if mode == "wrong_claim" else "claim",
                    claim["revision"],
                ),
            ).fetchone()[0]

        if mode == "valid":
            assert write() == memory
        else:
            with pytest.raises(psycopg.Error) as error:
                write()
            assert error.value.sqlstate == "P5504"
            maint.rollback()
    with psycopg.connect(str(db.url)) as owner:
        assert owner.execute("SELECT count(*) FROM koinon_answer_memory_attestations").fetchone()[0] == (
            1 if mode == "valid" else 0
        )


@pytest.mark.parametrize("caller", ["publisher", "maintenance"])
@pytest.mark.parametrize("operation", ["prepare", "publish"])
def test_memory_writer_rejects_cross_role_capability_before_locks(integrity_database, caller, operation):
    db = integrity_database
    case = seed(db)
    seed_source_catalog(db, case)
    publish(db, case)
    claim = claim_coverage(db, case)
    args = (
        (claim["job_id"], "claim", claim["revision"], None, None)
        if caller == "publisher"
        else (None, None, None, "worker", 1)
    )
    with psycopg.connect(str(db.url)) as blocker:
        value = blocker.execute(
            "SELECT koinon_capture_release_memory(%s)", (case.ids["release"],)
        ).fetchone()[0]
        blocker.execute("SELECT id FROM koinon_release_integrity_revision WHERE id=1 FOR UPDATE")
        with (
            psycopg.connect(str(db.url.set(username=db.roles[caller]))) as worker,
            pytest.raises(psycopg.errors.InsufficientPrivilege),
        ):
            if operation == "prepare":
                worker.execute(
                    "SELECT koinon_prepare_release_memory(%s,%s,%s,%s,%s,%s)", (case.ids["release"], *args)
                )
            else:
                worker.execute(
                    "SELECT koinon_publish_release_memory(%s,%s,%s,%s,%s,%s)", (Jsonb(value), *args)
                )


@pytest.mark.parametrize(
    "args",
    [
        (None, None, None, None, None),
        (None, "extra", None, "worker", 1),
        ("job", "claim", 1, "worker", 1),
        ("job", None, 1, None, None),
        ("job", "claim", None, None, None),
    ],
)
def test_memory_writer_rejects_mixed_or_missing_capability_before_locks(integrity_database, args):
    db = integrity_database
    with psycopg.connect(str(db.url)) as blocker:
        blocker.execute("SELECT id FROM koinon_release_integrity_revision WHERE id=1 FOR UPDATE")
        with psycopg.connect(str(db.url.set(username=db.roles["publisher"]))) as worker:
            with pytest.raises(psycopg.Error) as error:
                worker.execute("SELECT koinon_prepare_release_memory('missing',%s,%s,%s,%s,%s)", args)
            assert error.value.sqlstate == "P5504"


@pytest.mark.parametrize("caller", ["publisher", "maintenance"])
def test_memory_writer_rejects_forged_capability_before_locks(integrity_database, caller):
    db = integrity_database
    case = seed(db)
    seed_source_catalog(db, case)
    publish(db, case)
    claim = claim_coverage(db, case)
    with psycopg.connect(str(db.url)) as blocker:
        blocker.execute("SELECT id FROM koinon_release_integrity_revision WHERE id=1 FOR UPDATE")
        with psycopg.connect(str(db.url.set(username=db.roles[caller]))) as worker:
            with pytest.raises(psycopg.Error) as error:
                if caller == "publisher":
                    worker.execute(
                        "SELECT koinon_prepare_memory_publication(%s,'forged-worker',1)", (case.ids["run"],)
                    )
                else:
                    worker.execute(
                        "SELECT koinon_prepare_release_memory(%s,%s,'forged-claim',%s,NULL,NULL)",
                        (case.ids["release"], claim["job_id"], claim["revision"]),
                    )
            assert error.value.sqlstate == "P5504"


def test_coverage_status_requires_certificate_without_scanning_retained_bodies(integrity_database):
    db = integrity_database
    case = seed(db)
    publish(db, case)
    claim = claim_coverage(db, case)
    with psycopg.connect(str(db.url)) as owner:
        # A status call must not invoke the per-release body projector, even for one row.
        owner.execute("""CREATE OR REPLACE FUNCTION public.koinon_capture_release_proof(release_id text)
            RETURNS jsonb LANGUAGE plpgsql STABLE AS $$ BEGIN
            RAISE EXCEPTION 'status loaded a retained body'; END $$""")
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        status = maint.execute(
            "SELECT koinon_release_projection_coverage(%s)", (claim["job_id"],)
        ).fetchone()[0]
    assert status["ready"] is False
    assert status["missing_release_ids"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("optional,present", [(False, False), (False, True), (True, True)])
async def test_repository_verifier_publishes_or_rolls_back_unstored_optional_evidence(
    integrity_database, optional, present
):
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from koinon.answers.release_backfill import MaintenanceUnit
    from koinon.answers.release_proof_dtos import MemoryAttachmentCapture, ReleaseProjectionClaim
    from koinon.answers.release_proofs import (
        _CaptureBudget,
        _load_original_memory,
        _memory_verification_scope,
    )
    from koinon.assistants.memory.integrity import OriginalAttachmentVerification, verify_memory_capture
    from koinon.catalog.errors import AccessDenied

    db = integrity_database
    case = seed(db)
    seed_source_catalog(db, case)
    if present:
        seed_memory(db, case)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
    claim = ReleaseProjectionClaim.model_validate(claim_coverage(db, case))
    engine = create_async_engine(
        db.url.set(drivername="postgresql+asyncpg", username=db.roles["maintenance"])
    )
    unit = None

    async def publish_verified():
        nonlocal unit
        async with AsyncSession(engine) as session, session.begin():
            unit = MaintenanceUnit(session)
            repository = unit.repository
            before = await repository.prepare_memory_capture(case.ids["release"], claim=claim)
            release = await repository.prepare_backfill(claim, case.ids["release"])
            async with _memory_verification_scope(session, release, maintenance=(unit, claim)) as permit:
                manifest, rows = await _load_original_memory(session, before, release, _CaptureBudget())
                after = await repository.prepare_memory_capture(case.ids["release"], claim=claim)
                attachment = MemoryAttachmentCapture(
                    generation_id=case.ids["generation"],
                    dependency_run_id=case.ids["run"],
                    original_attachment_sha256=digest([]),
                    native_snapshot_sha256="a" * 64,
                    links=(),
                )
                verified = verify_memory_capture(
                    permit,
                    before,
                    manifest,
                    rows,
                    after,
                    attachments=(OriginalAttachmentVerification(attachment, (), attachment),)
                    if optional
                    else (),
                )
                await repository.backfill(
                    release, job_id=claim.job_id, claim_token=claim.claim_token, job_revision=claim.revision
                )
                await repository.publish_memory_capture(verified)

    try:
        if optional:
            with pytest.raises(AccessDenied) as error:
                await publish_verified()
            assert error.value.code == "MEMORY_UNAVAILABLE"
            assert unit is not None and not unit.active
        else:
            await publish_verified()
        with psycopg.connect(str(db.url)) as owner:
            assert owner.execute("SELECT count(*) FROM koinon_answer_release_proofs").fetchone()[0] == (
                0 if optional else 1
            )
            assert owner.execute("SELECT count(*) FROM koinon_answer_memory_attestations").fetchone()[0] == (
                0 if optional else 1
            )
            assert (
                owner.execute("SELECT claim_token FROM koinon_answer_release_projection_jobs").fetchone()[0]
                == "claim"
            )
    finally:
        await engine.dispose()


def test_busy_canonical_lock_is_checked_before_chat_parent(coverage_database):
    db = coverage_database
    case = seed(db)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
    claim = claim_coverage(db, case)
    with psycopg.connect(str(db.url)) as canonical:
        canonical.execute("SELECT id FROM lattice_tenants WHERE id=%s FOR UPDATE", (case.ids["tenant"],))
        with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
            with pytest.raises(psycopg.errors.LockNotAvailable):
                maint.execute(
                    "SELECT public.koinon_prepare_release_backfill(%s,%s,'claim',%s)",
                    (case.ids["release"], claim["job_id"], claim["revision"]),
                )
            maint.rollback()
        with psycopg.connect(str(db.url)) as observer:
            observer.execute("SET LOCAL lock_timeout='10ms'")
            assert (
                observer.execute(
                    "SELECT id FROM koinon_chat_runs WHERE id=%s FOR UPDATE NOWAIT", (case.ids["run"],)
                ).fetchone()[0]
                == case.ids["run"]
            )


def test_deferred_key_remains_pending_after_discovery_and_retries_atomically(coverage_database):
    db = coverage_database
    case = seed(db)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
    claim = claim_coverage(db, case)
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        candidate = maint.execute(
            "SELECT * FROM public.koinon_release_coverage_candidates(%s,'claim',%s,1,false)",
            (claim["job_id"], claim["revision"]),
        ).fetchone()[0]
        claim = maint.execute(
            "SELECT public.koinon_defer_release_projection(%s,'claim',%s,%s,%s,'contention')",
            (claim["job_id"], claim["revision"], case.ids["release"], candidate["created_at"]),
        ).fetchone()[0]
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        coverage = maint.execute(
            "SELECT public.koinon_release_projection_coverage(%s)", (claim["job_id"],)
        ).fetchone()[0]
        assert coverage["unresolved_count"] == 1 and coverage["discovery_complete"]
        assert not coverage["ready"] and claim["state"] == "running"
        assert (
            maint.execute(
                "SELECT * FROM public.koinon_release_coverage_candidates(%s,'claim',%s,1,true)",
                (claim["job_id"], claim["revision"]),
            ).fetchall()
            == []
        )
    with psycopg.connect(str(db.url)) as owner:
        owner.execute("SET LOCAL ROLE koinon_release_proof_owner")
        owner.execute(
            "UPDATE koinon_answer_release_projection_retries "
            "SET next_retry_at=clock_timestamp()-interval '1 second' WHERE job_id=%s",
            (claim["job_id"],),
        )
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        retry = maint.execute(
            "SELECT * FROM public.koinon_release_coverage_candidates(%s,'claim',%s,1,true)",
            (claim["job_id"], claim["revision"]),
        ).fetchone()[0]
        assert retry["is_retry"] and retry["release_result_id"] == case.ids["release"]
        state = maint.execute(
            "SELECT public.koinon_prepare_release_backfill(%s,%s,'claim',%s)",
            (case.ids["release"], claim["job_id"], claim["revision"]),
        ).fetchone()[0]
        maint.execute(
            "SELECT public.koinon_backfill_release_proof(%s,%s,%s,'claim',%s)",
            (case.ids["release"], state["state_sha256"], claim["job_id"], claim["revision"]),
        )
        claim = maint.execute(
            "SELECT public.koinon_checkpoint_release_coverage(%s,'claim',%s,%s,%s,'projected')",
            (claim["job_id"], claim["revision"], case.ids["release"], retry["created_at"]),
        ).fetchone()[0]
    assert claim["state"] == "complete"
    assert len(compare(db, case)) == 1
    with psycopg.connect(str(db.url)) as owner:
        assert (
            owner.execute(
                "SELECT count(*) FROM koinon_answer_release_projection_retries WHERE job_id=%s",
                (claim["job_id"],),
            ).fetchone()[0]
            == 0
        )


def test_cutover_drains_old_writers_and_rejects_old_snapshot(coverage_database):
    db = coverage_database
    old = seed(db)
    after = seed(db)
    with psycopg.connect(str(db.url)) as writer:
        insert_release(writer, old)
        with psycopg.connect(str(db.url), autocommit=True) as cutover:
            with pytest.raises(psycopg.errors.LockNotAvailable):
                cutover.execute("SELECT public.koinon_cutover_release_proofs(%s)", ("a" * 64,))
            assert cutover.execute(
                "SELECT proof_required FROM koinon_answer_release_coverage_epochs"
            ).fetchone() == (False,)
    with psycopg.connect(str(db.url)) as snapshot:
        snapshot.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        assert snapshot.execute(
            "SELECT proof_required FROM koinon_answer_release_coverage_epochs"
        ).fetchone() == (False,)
        with psycopg.connect(str(db.url)) as cutover:
            epoch = cutover.execute(
                "SELECT public.koinon_cutover_release_proofs(%s)", ("a" * 64,)
            ).fetchone()[0]
            assert epoch
        insert_release(snapshot, after)
        with pytest.raises(psycopg.errors.SerializationFailure):
            snapshot.commit()
    with psycopg.connect(str(db.url)) as owner:
        assert (
            owner.execute(
                "SELECT count(*) FROM koinon_chat_tool_results WHERE id=%s", (after.ids["release"],)
            ).fetchone()[0]
            == 0
        )
    state = publish(db, after)
    assert state.header.release_result_id == after.ids["release"]


def test_coverage_reports_late_earlier_key_and_does_not_infer_cutover(coverage_database):
    db = coverage_database
    earlier = seed(db)
    last = seed(db)
    publish(db, last)
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        claim = maint.execute(
            "SELECT public.koinon_claim_release_coverage(%s,'claim',NULL,NULL)", (last.ids["run"],)
        ).fetchone()[0]
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        cursor = maint.execute(
            "SELECT * FROM public.koinon_release_coverage_candidates(%s,'claim',%s,1,false)",
            (claim["job_id"], claim["revision"]),
        ).fetchone()[0]
        claim = maint.execute(
            "SELECT public.koinon_checkpoint_release_coverage(%s,'claim',%s,%s,%s,'already_present')",
            (claim["job_id"], claim["revision"], last.ids["release"], cursor["created_at"]),
        ).fetchone()[0]
    assert claim["state"] == "complete"
    with psycopg.connect(str(db.url)) as owner:
        # A valid late commit belongs to this all-tenant scope below the old cursor.
        insert_release(owner, earlier)
        assert capture(owner, earlier).header.tenant_id == earlier.ids["tenant"]
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        coverage = maint.execute(
            "SELECT public.koinon_release_projection_coverage(%s)", (claim["job_id"],)
        ).fetchone()[0]
    assert not coverage["ready"]
    assert coverage["missing_release_ids"] == [earlier.ids["release"]]


def test_retry_capacity_stops_discovery_without_advancing_cursor(coverage_database):
    db = coverage_database
    case = seed(db)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
    claim = claim_coverage(db, case)
    with psycopg.connect(str(db.url)) as owner:
        owner.execute("SET LOCAL ROLE koinon_release_proof_owner")
        owner.execute(
            "INSERT INTO koinon_answer_release_projection_retries "
            "SELECT %s,1,'held-'||i,%s,%s,now(),NULL,'contention',1,now()+interval '1 hour' "
            "FROM generate_series(1,1000) i",
            (claim["job_id"], case.ids["tenant"], case.ids["run"]),
        )
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        assert (
            maint.execute(
                "SELECT * FROM public.koinon_release_coverage_candidates(%s,'claim',%s,25,false)",
                (claim["job_id"], claim["revision"]),
            ).fetchall()
            == []
        )
        coverage = maint.execute(
            "SELECT public.koinon_release_projection_coverage(%s)", (claim["job_id"],)
        ).fetchone()[0]
        assert coverage["capacity_reached"] and coverage["unresolved_count"] == 1000
        assert not coverage["discovery_complete"] and not coverage["ready"]
        assert maint.execute(
            "SELECT cursor_release_id FROM koinon_answer_release_projection_jobs WHERE job_id=%s",
            (claim["job_id"],),
        ).fetchone() == (None,)


def test_due_retry_and_later_discovery_are_both_available(coverage_database):
    db = coverage_database
    first, later = seed(db), seed(db)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, first)
        insert_release(owner, later)
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        claim = maint.execute(
            "SELECT public.koinon_claim_release_coverage('fairness','claim',NULL,NULL)"
        ).fetchone()[0]
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        cursor = maint.execute(
            "SELECT * FROM public.koinon_release_coverage_candidates('fairness','claim',%s,1,false)",
            (claim["revision"],),
        ).fetchone()[0]
        assert cursor["release_result_id"] == first.ids["release"]
        claim = maint.execute(
            "SELECT public.koinon_defer_release_projection('fairness','claim',%s,%s,%s,'contention')",
            (claim["revision"], cursor["release_result_id"], cursor["created_at"]),
        ).fetchone()[0]
    with psycopg.connect(str(db.url)) as owner:
        owner.execute("SET LOCAL ROLE koinon_release_proof_owner")
        owner.execute(
            "UPDATE koinon_answer_release_projection_retries SET next_retry_at=now()-interval '1 second' "
            "WHERE job_id='fairness'"
        )
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        selected = []
        for preference in (False, True):
            selected.append(
                maint.execute(
                    "SELECT * FROM public.koinon_release_coverage_candidates('fairness','claim',%s,1,%s)",
                    (claim["revision"], preference),
                ).fetchone()[0]
            )
    assert [row["release_result_id"] for row in selected] == [later.ids["release"], first.ids["release"]]
    assert [row["is_retry"] for row in selected] == [False, True]


def test_current_epoch_is_required_and_ordinary_roles_cannot_cut_over(coverage_database):
    db = coverage_database
    case = seed(db)
    with (
        psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        maint.execute("SELECT public.koinon_cutover_release_proofs(%s)", ("a" * 64,))
    with psycopg.connect(str(db.url)) as owner:
        epoch = owner.execute("SELECT public.koinon_cutover_release_proofs(%s)", ("a" * 64,)).fetchone()[0]
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        with pytest.raises(psycopg.Error) as error:
            maint.execute(
                "SELECT public.koinon_claim_release_coverage('bad','claim',%s,'stale-epoch')",
                (case.ids["tenant"],),
            )
        assert error.value.sqlstate == "P5504"
    claim = claim_coverage(db, case, epoch=epoch)
    assert claim["coverage_epoch"] == epoch and claim["state"] == "complete"
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        coverage = maint.execute(
            "SELECT public.koinon_release_projection_coverage(%s)", (claim["job_id"],)
        ).fetchone()[0]
    assert coverage["ready"] and coverage["coverage_epoch"] == epoch


def test_two_hundred_release_comparison_is_set_based_and_index_bounded(proof_database):
    from koinon.answers.release_proof_guards import BATCH_CONTEXT_SQL

    db = proof_database
    cases = [seed(db) for _ in range(200)]
    for case in cases:
        publish(db, case)
    requests = [
        dict(
            tenant_id=case.ids["tenant"],
            owner_subject="issuer|owner",
            thread_id=case.ids["thread"],
            run_id=case.ids["run"],
            message_id=case.ids["message"],
            release_result_id=case.ids["release"],
            projection_version=1,
            source_reference_id="source-a",
        )
        for case in cases
    ]
    unrelated = seed(db)
    with psycopg.connect(str(db.url)) as owner:
        owner.execute(
            "INSERT INTO koinon_chat_tool_results(id,run_id,kind,payload,created_at) "
            "SELECT %s||i,%s,'unrelated',json_build_object('padding',repeat('x',1000)),now() "
            "FROM generate_series(1,10000) i",
            ("bulk_" + unrelated.ids["run"], unrelated.ids["run"]),
        )
        owner.execute("ANALYZE koinon_chat_tool_results")
        query = (
            BATCH_CONTEXT_SQL.split(" RETURN QUERY\n", 1)[1]
            .split("\nEXCEPTION", 1)[0]
            .strip()
            .removesuffix(";")
        )
        query = query.replace("jsonb_array_elements(requests)", "jsonb_array_elements(%s::jsonb)")
        plan = owner.execute("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + query, (Jsonb(requests),)).fetchone()[
            0
        ][0]

        def nodes(node):
            yield node
            for child in node.get("Plans", ()):
                yield from nodes(child)

        scans = [
            node for node in nodes(plan["Plan"]) if node.get("Relation Name") == "koinon_chat_tool_results"
        ]
        assert scans and all(node["Node Type"] != "Seq Scan" for node in scans)
        installed_capture = owner.execute(
            "SELECT pg_get_functiondef('public.koinon_capture_release_proof(text)'::regprocedure)"
        ).fetchone()[0]
        owner.execute("""CREATE OR REPLACE FUNCTION public.koinon_capture_release_proof(release_id text)
          RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
          BEGIN RAISE EXCEPTION 'scalar capture must not run in batched comparison'; END $$""")
    try:
        with psycopg.connect(str(db.url.set(username=db.roles["api"]))) as api:
            identities = api.execute(
                "SELECT * FROM public.koinon_compare_release_context(%s)", (Jsonb(requests),)
            ).fetchall()
        assert {row[0]["header"]["release_result_id"] for row in identities} == {
            case.ids["release"] for case in cases
        }
        assert all(row[0]["source"]["source_reference_id"] == "source-a" for row in identities)
        assert "padding" not in json.dumps(identities)
    finally:
        with psycopg.connect(str(db.url)) as owner:
            owner.execute(installed_capture)


@pytest.mark.asyncio
async def test_comparison_query_budget_detects_a_real_duplicate(proof_database):
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from koinon.answers.release_proof_dtos import ReleaseProofRequest
    from koinon.answers.release_proof_repository import AnswerReleaseProofRepository

    db = proof_database
    case = seed(db)
    publish(db, case)
    request = ReleaseProofRequest(
        tenant_id=case.ids["tenant"],
        owner_subject="issuer|owner",
        thread_id=case.ids["thread"],
        run_id=case.ids["run"],
        message_id=case.ids["message"],
        release_result_id=case.ids["release"],
        source_reference_id="source-a",
    )
    engine = create_async_engine(db.url.set(drivername="postgresql+asyncpg", username=db.roles["api"]))
    queries = []

    @sa.event.listens_for(engine.sync_engine, "before_cursor_execute")
    def record_query(connection, cursor, statement, parameters, context, executemany):
        if "koinon_compare_release_context" in statement:
            queries.append(statement)

    try:
        async with AsyncSession(engine) as session:
            repository = AnswerReleaseProofRepository(session=session)
            identities = await repository.compare_context((request,))
            assert len(identities) == 1 and identities[0].source.source_reference_id == "source-a"
            assert len(queries) == 1
            # Execute a real duplicated batch: the same budget assertion must fail.
            await repository.compare_context((request,))
            with pytest.raises(AssertionError):
                assert len(queries) == 1
    finally:
        await engine.dispose()


def test_forward_coverage_upgrade_preserves_existing_proofs(previous_head_database):
    db = previous_head_database
    case = seed(db)
    capture_before = publish(db, case)
    with db.engine.connect() as connection:
        config = load("deploy/migrate.py").history_config(
            "native", ROOT / "deploy/migrations/native_versions", connection
        )
        command.upgrade(config, "koinon_0060_release_coverage")
        connection.commit()
    with psycopg.connect(str(db.url)) as owner:
        for kind, role in db.roles.items():
            db.provisioner.grant_release_proof_role(owner, role, kind=kind)
        capture_after = capture(owner, case)
        assert capture_after == capture_before
        assert owner.execute(
            "SELECT proof_required FROM koinon_answer_release_coverage_epochs"
        ).fetchone() == (False,)
    assert len(compare(db, case)) == 1


def test_forward_memory_upgrade_preserves_existing_proofs(coverage_database):
    db = coverage_database
    case = seed(db)
    before = publish(db, case)
    with psycopg.connect(str(db.url)) as owner:
        original = owner.execute(
            "SELECT payload::text FROM koinon_chat_tool_results WHERE id=%s", (case.ids["release"],)
        ).fetchone()[0]
        proof = owner.execute("SELECT row_to_json(p)::text FROM koinon_answer_release_proofs p").fetchone()[0]
    with db.engine.connect() as connection:
        config = load("deploy/migrate.py").history_config(
            "native", ROOT / "deploy/migrations/native_versions", connection
        )
        command.upgrade(config, "koinon_0061_memory_integrity")
        connection.commit()
    with psycopg.connect(str(db.url)) as owner:
        for kind, role in db.roles.items():
            db.provisioner.grant_release_proof_role(owner, role, kind=kind)
        assert capture(owner, case) == before
        assert (
            owner.execute(
                "SELECT payload::text FROM koinon_chat_tool_results WHERE id=%s", (case.ids["release"],)
            ).fetchone()[0]
            == original
        )
        assert (
            owner.execute("SELECT row_to_json(p)::text FROM koinon_answer_release_proofs p").fetchone()[0]
            == proof
        )
        assert owner.execute(
            "SELECT proof_required FROM koinon_answer_release_coverage_epochs"
        ).fetchone() == (False,)
        assert owner.execute("SELECT count(*) FROM koinon_release_coverage_audits").fetchone() == (0,)
    assert len(compare(db, case)) == 1
    # An old publisher still works before an explicitly authorized cutover.
    subsequent = seed(db)
    publish(db, subsequent)
    assert len(compare(db, subsequent)) == 1


def test_forward_memory_role_upgrade_rejects_predecessor_cross_role_access(previous_memory_database):
    db = previous_memory_database
    case = seed(db)
    seed_source_catalog(db, case)
    before = publish(db, case)
    claim = claim_coverage(db, case)
    statement = "SELECT koinon_prepare_release_memory(%s,%s,'claim',%s,NULL,NULL)"
    args = (case.ids["release"], claim["job_id"], claim["revision"])
    # Demonstrate the predecessor defect against the same data and real process login.
    with psycopg.connect(str(db.url.set(username=db.roles["publisher"]))) as publisher:
        assert publisher.execute(statement, args).fetchone()[0]["release_id"] == case.ids["release"]
        publisher.rollback()
    with db.engine.connect() as connection:
        config = load("deploy/migrate.py").history_config(
            "native", ROOT / "deploy/migrations/native_versions", connection
        )
        command.upgrade(config, "koinon_0062_memory_writer_roles")
        connection.commit()
    with psycopg.connect(str(db.url)) as owner:
        for kind, role in db.roles.items():
            db.provisioner.grant_release_proof_role(owner, role, kind=kind)
        assert capture(owner, case) == before
    with (
        psycopg.connect(str(db.url.set(username=db.roles["publisher"]))) as publisher,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        publisher.execute(statement, args)
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        memory = maint.execute(statement, args).fetchone()[0]
        assert (
            maint.execute(
                "SELECT koinon_publish_release_memory(%s,%s,'claim',%s,NULL,NULL)",
                (Jsonb(memory), claim["job_id"], claim["revision"]),
            ).fetchone()[0]
            == memory
        )
