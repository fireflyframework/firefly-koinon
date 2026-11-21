# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Read complete recorded Memory identities through the deployed API role."""

import psycopg
import pytest
from psycopg.types.json import Jsonb
from test_release_proof_postgres import _proof_database, publish, seed, seed_memory

from koinon.answers.release_proof_dtos import MemoryIntegrityCapture, ReleaseProofIdentity


@pytest.fixture
def recorded_database():
    yield from _proof_database("heads")


@pytest.mark.integration
@pytest.mark.parametrize("branch", ["none", "historical", "active"])
def test_context_includes_verified_memory_for_a_noncontributing_release(recorded_database, branch):
    db = recorded_database
    case = seed(db, catalog=True)
    if branch == "active":
        with psycopg.connect(str(db.url)) as owner:
            owner.execute(
                """UPDATE koinon_chat_tool_results SET payload=jsonb_set(payload::jsonb,
                   '{generation,status}','"started"') WHERE id=%s""",
                (case.ids["generation"],),
            )
    if branch != "none":
        seed_memory(db, case)
    publish(db, case)
    release = case.ids["release"]
    with psycopg.connect(str(db.url)) as owner:
        observed = owner.execute("SELECT koinon_capture_release_memory(%s)", (release,)).fetchone()[0]
        owner.execute("SET LOCAL ROLE koinon_release_proof_owner")
        owner.execute(
            "SELECT koinon_store_release_memory(%s,'publication','worker',1,NULL)", (Jsonb(observed),)
        )
    request = dict(
        tenant_id=case.ids["tenant"],
        owner_subject="issuer|owner",
        thread_id=case.ids["thread"],
        run_id=case.ids["run"],
        message_id=case.ids["message"],
        release_result_id=release,
        projection_version=1,
        source_reference_id="unrelated",
    )
    with psycopg.connect(str(db.url.set(username=db.roles["api"]))) as api:
        rows = api.execute("SELECT * FROM koinon_compare_release_context(%s)", (Jsonb([request]),)).fetchall()
    assert len(rows) == 1
    proof = ReleaseProofIdentity.model_validate(rows[0][0])
    assert proof.source is None
    assert proof.memory is not None
    assert proof.memory == MemoryIntegrityCapture.model_validate(observed)
    assert proof.branch_native_sha256 is not None
    assert proof.memory_branch == branch

    with psycopg.connect(str(db.url.set(username=db.roles["api"]))) as api:
        wrong_actor = {**request, "owner_subject": "issuer|another-reader"}
        assert not api.execute(
            "SELECT * FROM koinon_compare_release_context(%s)", (Jsonb([wrong_actor]),)
        ).fetchall()
        assert not api.execute(
            "SELECT has_function_privilege(current_user,'koinon_exact_recorded_memory(text[])','EXECUTE')"
        ).fetchone()[0]
    if branch == "historical":
        with psycopg.connect(str(db.url)) as owner:
            owner.execute(
                "UPDATE koinon_chat_memory_manifests SET folder_id='different' WHERE generation_id=%s",
                (case.ids["generation"],),
            )
        with psycopg.connect(str(db.url.set(username=db.roles["api"]))) as api:
            changed = api.execute(
                "SELECT * FROM koinon_compare_release_context(%s)", (Jsonb([request]),)
            ).fetchone()
        assert ReleaseProofIdentity.model_validate(changed[0]).memory is None


@pytest.mark.integration
def test_combined_scope_budget_precedes_hashing_and_ignores_other_owners(recorded_database):
    db = recorded_database
    cases = [seed(db, catalog=True), seed(db, catalog=True)]
    requests = []
    for case in cases:
        publish(db, case)
        requests.append(
            dict(
                tenant_id=case.ids["tenant"],
                owner_subject="issuer|owner",
                thread_id=case.ids["thread"],
                run_id=case.ids["run"],
                message_id=case.ids["message"],
                release_result_id=case.ids["release"],
                projection_version=1,
            )
        )
    with psycopg.connect(str(db.url)) as owner:
        owner.execute(
            "UPDATE koinon_chat_runs SET scope=json_build_object('context',repeat('z',16777216))"
            " WHERE id=ANY(%s)",
            ([case.ids["run"] for case in cases],),
        )
    with psycopg.connect(str(db.url.set(username=db.roles["api"]))) as api:
        with (
            pytest.raises(psycopg.DatabaseError, match="recorded memory batch bound") as exc,
            api.transaction(),
        ):
            api.execute("SELECT * FROM koinon_compare_release_context(%s)", (Jsonb(requests),))
        assert exc.value.sqlstate == "P5501"
        visible = [requests[0], {**requests[1], "owner_subject": "issuer|other"}]
        result = api.execute("SELECT * FROM koinon_compare_release_context(%s)", (Jsonb(visible),)).fetchall()
        assert [r[0]["header"]["release_result_id"] for r in result] == [cases[0].ids["release"]]


@pytest.mark.integration
def test_shared_memory_bytes_are_hashed_once_per_batch(recorded_database):
    db = recorded_database
    first = seed(db, catalog=True)
    seed_memory(db, first)
    second = seed(db, catalog=True, conversation=first)
    seed_memory(db, second, remembers=first)
    keys = []
    for case in (first, second):
        publish(db, case)
        keys.append(case.ids["release"])
        with psycopg.connect(str(db.url)) as owner:
            observed = owner.execute("SELECT koinon_capture_release_memory(%s)", (keys[-1],)).fetchone()[0]
            owner.execute("SET LOCAL ROLE koinon_release_proof_owner")
            owner.execute(
                "SELECT koinon_store_release_memory(%s,'publication','worker',1,NULL)", (Jsonb(observed),)
            )

    # Instrument only this disposable database. The original PostgreSQL hash still computes every result.
    with psycopg.connect(str(db.url)) as owner:
        notices = []
        owner.add_notice_handler(lambda notice: notices.append(notice.message_primary))
        owner.execute(
            "ALTER FUNCTION koinon_release_native_hash(text,jsonb) RENAME TO measured_original_hash"
        )
        owner.execute("""
            CREATE FUNCTION public.koinon_release_native_hash(domain text,fields jsonb) RETURNS text
            LANGUAGE plpgsql AS $$ BEGIN
                RAISE NOTICE '%',domain;
                RETURN public.measured_original_hash(domain,fields);
            END $$
        """)
        rows = owner.execute("SELECT release_id FROM koinon_exact_recorded_memory(%s)", (keys,)).fetchall()
        assert sorted(row[0] for row in rows) == sorted(keys)
        for domain in ("memory-pin-v1", "memory-dependency-v1"):
            assert notices.count(domain) == 1, domain

        owner.execute("UPDATE koinon_chat_tool_results SET payload='{}' WHERE id=%s", (first.ids["pin"],))
        assert not owner.execute(
            "SELECT release_id FROM koinon_exact_recorded_memory(%s)", (keys,)
        ).fetchall()
