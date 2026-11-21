# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Only explicitly released retired generations can be physically removed."""

import json
from dataclasses import asdict, replace
from datetime import timedelta
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.types.json import Jsonb

from flycanon.core.services.retrieval.chroma_store import JsonChromaVectorStore

from .test_projection_journal import journal, native_write, prepare, runtime, scope
from .test_projection_journal import route as route
from .test_projection_recovery import SCOPE, stage_and_promote
from .test_projection_recovery import chroma as chroma
from .test_projection_recovery import operator as operator
from .test_source_head_revision import SOURCE, seed
from .test_source_head_revision import database as database


@pytest.fixture
def retirement(operator):
    import projection_retirement

    return projection_retirement


def test_runtime_cannot_release_retained_generations(route):
    db, role, _ = route
    with psycopg.connect(db) as conn:
        assert conn.execute(
            "SELECT has_function_privilege(%s,"
            "'canon_revision.release_projection_retention(text,text,uuid,bigint,text,uuid,timestamptz)','EXECUTE')",
            (role,),
        ).fetchone() == (False,)


@pytest.fixture
def maintenance(route):
    db, _, _ = route
    name = sql.Identifier("retirement_" + uuid4().hex)
    signatures = (
        "release_projection_retention(text,text,uuid,bigint,text,uuid,timestamptz)",
        "hold_projection_retention(text,text,uuid)",
        "claim_projection_retirement(text,text,uuid,bigint,text,uuid)",
        "open_projection_retirement(text,text,uuid,bigint,text,uuid,bigint)",
        "finish_projection_retirement(text,text,uuid,bigint,text,uuid,bigint)",
    )
    with psycopg.connect(db, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(name))
        try:
            admin.execute(sql.SQL("GRANT USAGE ON SCHEMA canon_revision TO {}").format(name))
            for signature in signatures:
                admin.execute(
                    sql.SQL("GRANT EXECUTE ON FUNCTION canon_revision.{} TO {}").format(
                        sql.SQL(signature), name
                    )
                )
            with psycopg.connect(db, autocommit=True) as conn:
                conn.execute(sql.SQL("SET ROLE {}").format(name))
                assert not conn.execute(
                    "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user"
                ).fetchone()[0]
                yield conn
        finally:
            admin.execute(sql.SQL("DROP OWNED BY {}").format(name))
            admin.execute(sql.SQL("DROP ROLE {}").format(name))


@pytest.fixture
def release_time(maintenance):
    # PostgreSQL enforces the deadline, including when it runs on a separate host.
    return maintenance.execute("SELECT clock_timestamp()").fetchone()[0]


async def test_retirement_requires_explicit_release_and_resumes_an_interrupted_delete(
    route, chroma, retirement, maintenance, release_time
):
    from flycanon.core.services.retrieval.chroma_store import ChromaContractError

    db, role, embedding_set = route
    config, _, _ = chroma
    source = str(uuid4())
    with psycopg.connect(db) as admin:
        seed(admin, source)
    first, old_rows = await stage_and_promote(db, role, embedding_set, source, config)
    address = retirement.Generation(
        *SCOPE, UUID(first.generation_id), 1, "blue", UUID(config["collection_id"])
    )
    remote = retirement.ChromaGenerationRemoval(config)
    with psycopg.connect(db) as conn:
        runtime(conn, role)
        pin = journal(conn, "pin", *SCOPE, [source], 1, "blue", 60)
    assert not retirement.release(maintenance, address, release_time)
    current, current_rows = await stage_and_promote(db, role, embedding_set, source, config)
    assert not await retirement.collect(maintenance, address, remote)
    assert not retirement.release(maintenance, replace(address, incarnation="stale"), release_time)
    assert retirement.release(maintenance, address, release_time)
    assert retirement.hold(maintenance, address)
    assert not await retirement.collect(maintenance, address, remote)
    assert retirement.release(maintenance, address, release_time)
    assert not await retirement.collect(maintenance, address, remote)
    with psycopg.connect(db) as conn:
        runtime(conn, role)
        assert journal(conn, "release", *SCOPE, pin["lease_id"])
    assert retirement.release(maintenance, address, release_time + timedelta(days=1))
    assert not await retirement.collect(maintenance, address, remote)
    assert retirement.release(maintenance, address, release_time)
    assert not await retirement.collect(maintenance, replace(address, incarnation="stale"), remote)
    assert not await retirement.collect(maintenance, replace(address, collection=uuid4()), remote)

    class LostDeleteResponse:
        async def remove(self, generation, ids):
            with psycopg.connect(db) as competitor:
                competitor.execute("SET LOCAL lock_timeout='100ms'")
                with pytest.raises(psycopg.errors.LockNotAvailable):
                    competitor.execute(
                        "UPDATE canon_revision.projection_routes SET enabled=false "
                        "WHERE tenant_id='tenant' AND workspace_id='docs'"
                    )
            with psycopg.connect(db) as competitor:
                competitor.execute("SET LOCAL lock_timeout='100ms'")
                with pytest.raises(psycopg.errors.LockNotAvailable):
                    competitor.execute(
                        "SELECT 1 FROM canon_source_heads WHERE source_id=%s FOR UPDATE", (source,)
                    )
            await remote.remove(generation, ids)
            raise ConnectionError("lost acknowledgement")

    with pytest.raises(ConnectionError):
        await retirement.collect(maintenance, address, LostDeleteResponse())
    assert not retirement.hold(maintenance, address)
    with psycopg.connect(db) as admin:
        assert admin.execute(
            "UPDATE canon_revision.projection_retirement SET lease_until=clock_timestamp() "
            "WHERE generation_id=%s AND removed_at IS NULL RETURNING fence",
            (address.generation,),
        ).fetchone() == (1,)
    assert await retirement.collect(maintenance, address, remote)
    assert not await retirement.collect(maintenance, address, remote)

    async with JsonChromaVectorStore(**config) as store:
        for target, records in ((current, current_rows), (first, old_rows)):
            check = store.verify_generation(
                records,
                namespace="t/tenant/w/docs",
                generation_id=target.generation_id,
                manifest_sha256=target.manifest_digest,
                incarnation="blue",
            )
            if target == current:
                assert (await check).record_count == 1
            else:
                with pytest.raises(ChromaContractError, match="generation_missing"):
                    await check
    with psycopg.connect(db) as conn:
        runtime(conn, role)
        saved = journal(conn, "lookup", *SCOPE, first.operation_id)
        assert saved["state"] == "retired"
        assert json.loads(saved["payload"])["records"] == old_rows
        assert journal(conn, "ready", Jsonb(asdict(current)))


def promote_empty(conn, role, target, body):
    descriptor = Jsonb(asdict(target))
    with conn.transaction():
        runtime(conn, role)
        fence = journal(conn, "claim", descriptor, 60)
    with conn.transaction():
        scope(conn)
        journal(conn, "begin", descriptor, fence)
        native_write(conn, target, body)
        journal(conn, "activate", descriptor, fence, target.manifest_digest, 0)


def test_pending_replay_keeps_its_predecessor_generation(route, retirement, maintenance, release_time):
    db, role, embedding_set = route
    source = str(uuid4())

    with psycopg.connect(db, autocommit=True) as admin:
        with admin.transaction():
            seed(admin, source)
            old, body = prepare(admin, embedding_set, source, empty=True)
        promote_empty(admin, role, old, body)
        with admin.transaction():
            pending, _ = prepare(admin, embedding_set, source, empty=True)
            new, body = prepare(admin, embedding_set, source, empty=True)
        promote_empty(admin, role, new, body)
        address = retirement.Generation(*SCOPE, UUID(old.generation_id), 1, "blue", uuid4())
        assert retirement.release(maintenance, address, release_time)
        with maintenance.transaction():
            scope(maintenance)
            token = maintenance.execute(
                "SELECT canon_revision.claim_projection_retirement(%s,%s,%s,%s,%s,%s)",
                address.parameters,
            ).fetchone()[0]
            assert token is None
        with admin.transaction():
            runtime(admin, role)
            assert journal(admin, "lookup", *SCOPE, pending.operation_id)["state"] == "prepared"
        with admin.transaction(), pytest.raises(psycopg.errors.CheckViolation, match="immutable"):
            admin.execute(
                "UPDATE canon_revision.projection_targets SET state='ready' WHERE generation_id=%s",
                (old.generation_id,),
            )


async def test_deleted_source_generation_respects_existing_readers_and_retention(
    route, chroma, retirement, maintenance, release_time
):
    from flycanon.core.services.retrieval.chroma_store import ChromaContractError

    db, role, embedding_set = route
    config, _, _ = chroma
    source = str(uuid4())
    with psycopg.connect(db) as admin:
        seed(admin, source)
        admin.execute(
            sql.SQL("GRANT SELECT, DELETE ON public.canon_sources TO {}").format(sql.Identifier(role))
        )
    target, rows = await stage_and_promote(db, role, embedding_set, source, config)
    address = retirement.Generation(
        *SCOPE, UUID(target.generation_id), 1, "blue", UUID(config["collection_id"])
    )
    removal = retirement.ChromaGenerationRemoval(config)

    with psycopg.connect(db) as conn:
        runtime(conn, role)
        pin = journal(conn, "pin", *SCOPE, [source], 1, "blue", 60)
    with psycopg.connect(db) as conn:
        runtime(conn, role)
        assert conn.execute("DELETE FROM public.canon_sources WHERE id=%s", (source,)).rowcount == 1
        conn.rollback()
    assert not retirement.release(maintenance, address, release_time)
    with psycopg.connect(db) as conn:
        runtime(conn, role)
        assert conn.execute("DELETE FROM public.canon_sources WHERE id=%s", (source,)).rowcount == 1

    with psycopg.connect(db) as conn:
        runtime(conn, role)
        assert journal(conn, "lookup", *SCOPE, target.operation_id)["state"] == "retired"
    assert not await retirement.collect(maintenance, address, removal)
    assert retirement.release(maintenance, address, release_time)
    assert not await retirement.collect(maintenance, address, removal)
    with psycopg.connect(db) as conn:
        runtime(conn, role)
        assert journal(conn, "release", *SCOPE, pin["lease_id"])
    with psycopg.connect(db) as conn:
        conn.execute(SOURCE, (source, "b" * 64))
    # Reuse of the ID exposes the old lineage head until a new version is committed.
    assert not await retirement.collect(maintenance, address, removal)
    with psycopg.connect(db) as conn:
        runtime(conn, role)
        conn.execute("DELETE FROM public.canon_sources WHERE id=%s", (source,))

    class CheckConcurrentRecreation:
        async def remove(self, generation, ids):
            with psycopg.connect(db) as conn:
                conn.execute("SET LOCAL lock_timeout='150ms'")
                with pytest.raises(psycopg.errors.LockNotAvailable):
                    conn.execute(SOURCE, (source, "b" * 64))
            await removal.remove(generation, ids)

    assert await retirement.collect(maintenance, address, CheckConcurrentRecreation())
    async with JsonChromaVectorStore(**config) as store:
        with pytest.raises(ChromaContractError, match="generation_missing"):
            await store.verify_generation(
                rows,
                namespace="t/tenant/w/docs",
                generation_id=target.generation_id,
                manifest_sha256=target.manifest_digest,
                incarnation="blue",
            )


def test_operator_retires_a_preexisting_orphan_by_exact_generation(
    route, maintenance, retirement, release_time
):
    db, role, embedding_set = route
    source = str(uuid4())
    with psycopg.connect(db, autocommit=True) as admin:
        with admin.transaction():
            seed(admin, source)
            target, body = prepare(admin, embedding_set, source, empty=True)
        promote_empty(admin, role, target, body)
        # Preserve the exact persisted state created by a source deletion on revision 0032.
        with admin.transaction():
            trigger_installed = admin.execute(
                "SELECT EXISTS (SELECT FROM pg_trigger WHERE tgrelid='public.canon_sources'::regclass "
                "AND tgname='retire_deleted_source')"
            ).fetchone()[0]
            if trigger_installed:
                admin.execute("ALTER TABLE public.canon_sources DISABLE TRIGGER retire_deleted_source")
            admin.execute("DELETE FROM public.canon_sources WHERE id=%s", (source,))
            if trigger_installed:
                admin.execute("ALTER TABLE public.canon_sources ENABLE TRIGGER retire_deleted_source")
        with admin.transaction():
            runtime(admin, role)
            assert journal(admin, "lookup", *SCOPE, target.operation_id)["state"] == "ready"
        address = retirement.Generation(*SCOPE, UUID(target.generation_id), 1, "blue", uuid4())
        assert not retirement.release(maintenance, replace(address, workspace="other"), release_time)
        assert not retirement.release(maintenance, replace(address, revision=9), release_time)
        assert retirement.release(maintenance, address, release_time)
        with admin.transaction():
            runtime(admin, role)
            entry = journal(admin, "lookup", *SCOPE, target.operation_id)
            assert entry["state"] == "retired"
            assert json.loads(entry["payload"]) == json.loads(body)
        with maintenance.transaction():
            scope(maintenance)
            assert (
                maintenance.execute(
                    "SELECT canon_revision.claim_projection_retirement(%s,%s,%s,%s,%s,%s)",
                    address.parameters,
                ).fetchone()[0]
                == 1
            )


def test_invalidation_remains_recoverable_until_its_source_is_deleted(
    route, maintenance, retirement, release_time
):
    db, role, embedding_set = route
    source = str(uuid4())
    with psycopg.connect(db, autocommit=True) as admin:
        with admin.transaction():
            seed(admin, source)
            target, body = prepare(admin, embedding_set, source, empty=True)
        promote_empty(admin, role, target, body)
        with admin.transaction():
            runtime(admin, role)
            assert journal(admin, "invalidate", Jsonb(asdict(target)))
        address = retirement.Generation(*SCOPE, UUID(target.generation_id), 1, "blue", uuid4())
        assert not retirement.release(maintenance, address, release_time)
        admin.execute("DELETE FROM public.canon_sources WHERE id=%s", (source,))
        assert retirement.release(maintenance, address, release_time)
        with admin.transaction():
            runtime(admin, role)
            assert journal(admin, "lookup", *SCOPE, target.operation_id)["state"] == "retired"
