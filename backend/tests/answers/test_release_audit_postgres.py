# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Certify bounded retained-answer coverage under actual maintenance grants."""

from uuid import uuid4

import psycopg
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_release_proof_postgres import _proof_database

from koinon.answers.release_backfill import AnswerReleaseBackfill

pytestmark = pytest.mark.integration


@pytest.fixture
def audit_database():
    yield from _proof_database("heads")


async def test_empty_epoch_can_be_certified_and_later_integrity_change_invalidates_it(audit_database):
    db = audit_database
    with psycopg.connect(str(db.url)) as owner:
        epoch = owner.execute("SELECT koinon_cutover_release_proofs(%s)", ("a" * 64,)).fetchone()[0]
    engine = create_async_engine(
        db.url.set(drivername="postgresql+asyncpg", username=db.roles["maintenance"])
    )
    try:
        sessions = async_sessionmaker(engine)
        role = db.roles["maintenance"]
        discovery = AnswerReleaseBackfill.for_database(sessions, role)
        audit = AnswerReleaseBackfill.for_database(sessions, role, audit=True)
        job = uuid4().hex
        await discovery.run(job, coverage_epoch=epoch)
        result = await audit.run(job, coverage_epoch=epoch)
        assert result.coverage_ready and result.processed == 0
        with psycopg.connect(str(db.url)) as owner:
            owner.execute("UPDATE koinon_chat_messages SET text=text WHERE false")
        async with audit.unit_factory() as unit:
            claim = await unit.acquire(job, None, coverage_epoch=epoch)
            assert not (await unit.coverage(claim)).ready
    finally:
        await engine.dispose()


def test_only_maintenance_can_advance_audits_and_stale_pages_are_rejected(audit_database):
    db = audit_database
    with psycopg.connect(str(db.url)) as owner:
        epoch = owner.execute("SELECT koinon_cutover_release_proofs(%s)", ("a" * 64,)).fetchone()[0]
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        job = uuid4().hex

        def begin():
            claim = maint.execute(
                "SELECT koinon_claim_release_coverage(%s,'claim',NULL,%s)", (job, epoch)
            ).fetchone()[0]
            return maint.execute(
                "SELECT koinon_begin_release_audit(%s,%s,%s)", (job, claim["claim_token"], claim["revision"])
            ).fetchone()[0]

        first = begin()
        latest = begin()
        assert latest["audit_id"] == first["audit_id"] and latest["revision"] > first["revision"]
        with pytest.raises(psycopg.Error) as stale, maint.transaction():
            maint.execute(
                "SELECT koinon_page_release_audit(%s,%s,%s,25)",
                (job, first["audit_token"], first["revision"]),
            )
        assert stale.value.sqlstate == "P5504"
    for role in ("api", "publisher"):
        with (
            psycopg.connect(str(db.url.set(username=db.roles[role]))) as process,
            pytest.raises(psycopg.errors.InsufficientPrivilege),
        ):
            process.execute("SELECT koinon_begin_release_audit(%s,'claim',1)", (job,))


@pytest.mark.parametrize("with_memory", [False, True])
def test_audit_compares_attested_releases_and_detects_changed_protected_data(audit_database, with_memory):
    from psycopg.types.json import Jsonb
    from test_release_proof_postgres import claim_coverage, publish, seed, seed_memory

    db = audit_database
    case = seed(db, catalog=True)
    if with_memory:
        seed_memory(db, case)
    publish(db, case)
    release_id = case.ids["release"]
    # Populate an existing companion as it was stored by an earlier deployment before cutover.
    with psycopg.connect(str(db.url)) as owner:
        observation = owner.execute("SELECT koinon_capture_release_memory(%s)", (release_id,)).fetchone()[0]
        owner.execute("SET LOCAL ROLE koinon_release_proof_owner")
        owner.execute(
            "SELECT koinon_store_release_memory(%s,'publication','worker',1,NULL)", (Jsonb(observation),)
        )
    with psycopg.connect(str(db.url)) as owner:
        epoch = owner.execute("SELECT koinon_cutover_release_proofs(%s)", ("c" * 64,)).fetchone()[0]
    claim = claim_coverage(db, case, epoch=epoch)
    job = claim["job_id"]
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        claim = maint.execute(
            "SELECT koinon_checkpoint_release_coverage(%s,'claim',%s,%s,%s,'already_present')",
            (job, claim["revision"], release_id, case.now),
        ).fetchone()[0]
    assert claim["state"] == "complete"

    def audit_page(maint):
        a = maint.execute(
            "SELECT koinon_begin_release_audit(%s,%s,%s)", (job, claim["claim_token"], claim["revision"])
        ).fetchone()[0]
        return maint.execute(
            "SELECT koinon_page_release_audit(%s,%s,%s,25)", (job, a["audit_token"], a["revision"])
        ).fetchone()[0]

    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        page = audit_page(maint)
        assert page["exhausted"] and page["processed"] == 1 and page["missing_release_ids"] == []
        a = page["claim"]
        result = maint.execute(
            "SELECT koinon_finish_release_audit(%s,%s,%s)", (job, a["audit_token"], a["revision"])
        ).fetchone()[0]
        assert result["coverage_epoch"] == epoch
    with psycopg.connect(str(db.url)) as writer:
        if with_memory:
            writer.execute(
                "UPDATE koinon_chat_messages SET text='changed question' WHERE id=%s", (case.ids["user"],)
            )
        else:
            writer.execute(
                "UPDATE koinon_chat_messages SET text='changed answer' WHERE id=%s", (case.ids["message"],)
            )
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maint:
        assert not maint.execute("SELECT koinon_release_projection_coverage(%s)", (job,)).fetchone()[0][
            "ready"
        ]
        page = audit_page(maint)
        assert page["missing_release_ids"] == [release_id] and not page["exhausted"]
        a = page["claim"]
        assert (
            maint.execute(
                "SELECT koinon_finish_release_audit(%s,%s,%s)", (job, a["audit_token"], a["revision"])
            ).fetchone()[0]
            is None
        )


def test_global_audit_resumes_at_committed_key_and_rechecks_terminal_fingerprint(audit_database):
    from test_release_proof_postgres import insert_release, seed

    db = audit_database
    cases = [seed(db, catalog=True) for _ in range(2)]
    with psycopg.connect(str(db.url)) as owner:
        for case in cases:
            insert_release(owner, case)
            owner.execute(
                "UPDATE koinon_chat_messages SET text='invalid retained answer' WHERE id=%s",
                (case.ids["message"],),
            )
    with psycopg.connect(str(db.url)) as owner:
        epoch = owner.execute("SELECT koinon_cutover_release_proofs(%s)", ("a" * 64,)).fetchone()[0]
    job = uuid4().hex
    with psycopg.connect(str(db.url.set(username=db.roles["maintenance"])), autocommit=True) as maint:
        claim = maint.execute(
            "SELECT koinon_claim_release_coverage(%s,'claim',NULL,%s)", (job, epoch)
        ).fetchone()[0]
        for case in cases:
            claim = maint.execute(
                "SELECT koinon_checkpoint_release_coverage(%s,'claim',%s,%s,%s,'invalid')",
                (job, claim["revision"], case.ids["release"], case.now),
            ).fetchone()[0]

        def begin():
            return maint.execute(
                "SELECT koinon_begin_release_audit(%s,'claim',%s)", (job, claim["revision"])
            ).fetchone()[0]

        def page(a):
            return maint.execute(
                "SELECT koinon_page_release_audit(%s,%s,%s,1)", (job, a["audit_token"], a["revision"])
            ).fetchone()[0]

        a = begin()
        with pytest.raises(RuntimeError, match="interrupt"), maint.transaction():
            assert not page(a)["exhausted"]
            raise RuntimeError("interrupt before committing the journal")
        recovered = page(a)
        assert (
            not recovered["exhausted"] and recovered["claim"]["cursor_release_id"] == cases[0].ids["release"]
        )
        resumed = page(begin())
        assert resumed["exhausted"] and resumed["claim"]["cursor_release_id"] == cases[1].ids["release"]
        with psycopg.connect(str(db.url)) as owner:
            owner.execute(
                "UPDATE koinon_chat_messages SET text='another change' WHERE id=%s",
                (cases[0].ids["message"],),
            )
        stale = page(resumed["claim"])
        assert stale["restart_required"] and not stale["exhausted"]
        first_again = page(begin())
        assert first_again["missing_release_ids"] == [cases[0].ids["release"]]
