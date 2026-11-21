# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Publication fencing and paired native/search heads on a migrated PostgreSQL database."""

import json
import runpy
from dataclasses import asdict
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.types.json import Jsonb

from flycanon.core.projection_manifest import projection_manifest_sha256
from flycanon.core.services.sources.lineage.projection_journal import ProjectionTarget

from .test_source_head_revision import ROOT, seed
from .test_source_head_revision import database as database


def scope(conn):
    conn.execute(
        "SELECT set_config('app.tenant_id','tenant',true),set_config('app.workspace_id','docs',true)"
    )


def journal(conn, name, *args):
    return conn.execute(
        "SELECT public.canon_projection_" + name + "(" + ",".join(["%s"] * len(args)) + ")", args
    ).fetchone()[0]


@pytest.fixture(scope="module")
def route(database):
    db, role, _ = database
    embedding_set = str(uuid4())
    with psycopg.connect(db) as conn:
        conn.execute(
            "INSERT INTO canon_workspaces(id,tenant_id,name,status,active_embedding_set_id) "
            "VALUES('docs','tenant','Documents','active',%s) ON CONFLICT (id) DO UPDATE "
            "SET active_embedding_set_id=excluded.active_embedding_set_id",
            (embedding_set,),
        )
        conn.execute(
            "INSERT INTO canon_embedding_sets(id,tenant_id,workspace_id,provider,model,dimensions,status,config_fingerprint)"
            " VALUES(%s,'tenant','docs','local','fixed',64,'active','fixture')",
            (embedding_set,),
        )
        conn.execute("INSERT INTO canon_revision.projection_routes VALUES ('tenant','docs',1,'blue',true)")
        provision = runpy.run_path(str(ROOT / "deploy" / "provision_roles.py"))["provision_chroma_projection"]
        provision(conn, role)
        provision(conn, role, check=True)
    return db, role, embedding_set


def runtime(conn, role):
    conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
    scope(conn)


def prepare(conn, embedding_set, source, *, empty=False):
    version, extraction, operation, attempt = [str(uuid4()) for _ in range(4)]
    previous, predecessor = conn.execute(
        "SELECT version_id,extraction_id FROM canon_source_heads WHERE source_id=%s", (source,)
    ).fetchone()
    artifact = conn.execute(
        "SELECT artifact_id FROM canon_source_versions WHERE id=%s", (previous,)
    ).fetchone()[0]
    binding = {
        "schema": "koinon.source-publication-binding.v1",
        "attempt_id": attempt,
        "descriptor_sha256": "e" * 64,
    }
    conn.execute(
        "INSERT INTO canon_source_versions(id,tenant_id,workspace_id,source_id,artifact_id,logical_key,operation_id,"
        "source_publication_json,predecessor_id,expected_extraction_id) VALUES(%s,'tenant','docs',%s,%s,%s,%s,%s,%s,%s)",
        (version, source, artifact, source, operation, Jsonb(binding), previous, predecessor),
    )
    records = (
        []
        if empty
        else [
            {
                "id": str(uuid4()),
                "text": "sample",
                "metadata": {"doc_id": source, "source_id": source},
                "embedding": [0.1] + [1.0] * 63,
            }
        ]
    )
    target = ProjectionTarget(
        "tenant",
        "docs",
        source,
        operation,
        version,
        extraction,
        previous,
        predecessor,
        attempt,
        binding["descriptor_sha256"],
        "provider-v3",
        "extractor-v2",
        embedding_set,
        "local:fixed",
        64,
        projection_manifest_sha256(records),
        len(records),
        str(uuid4()),
        1,
        "blue",
    )
    body = json.dumps(
        {"records": records, "output": {"artifact_id": artifact, "numeric_metadata": 1e20}},
        sort_keys=True,
        separators=(",", ":"),
    )
    scope(conn)
    assert journal(conn, "prepare", Jsonb(asdict(target)), body) == asdict(target)
    return target, body


def native_write(conn, target, body, *, drift=False):
    payload = json.loads(body)
    conn.execute(
        "INSERT INTO canon_source_extractions(id,tenant_id,workspace_id,source_id,version_id,purpose,"
        "normalized_artifact_id,implementation,coverage,projection)"
        "VALUES(%s,'tenant','docs',%s,%s,'ingestion',%s,'{}','file_section','{}')",
        (target.extraction_id, target.source_id, target.version_id, payload["output"]["artifact_id"]),
    )
    conn.execute("DELETE FROM canon_chunks WHERE source_id=%s", (target.source_id,))
    for row in payload["records"]:
        conn.execute(
            "INSERT INTO canon_chunks(id,source_id,index_in_source,total_chunks,content,char_start,char_end,tenant_id,workspace_id)"
            " VALUES(%s,%s,0,1,%s,0,6,'tenant','docs')",
            (row["id"], target.source_id, row["text"]),
        )
        conn.execute(
            "INSERT INTO canon_chunk_vectors(id,set_id,namespace,embedding,dim,model,text,metadata)"
            " VALUES(%s,%s,'t/tenant/w/docs',%s,64,'local:fixed',%s,%s)",
            (
                row["id"],
                target.embedding_set_id,
                str([0.0] * 64 if drift else row["embedding"]),
                row["text"],
                Jsonb(row["metadata"]),
            ),
        )
    conn.execute("UPDATE canon_sources SET n_chunks=%s WHERE id=%s", (target.record_count, target.source_id))
    conn.execute(
        "UPDATE canon_source_heads SET version_id=%s,extraction_id=%s WHERE source_id=%s",
        (target.version_id, target.extraction_id, target.source_id),
    )
    conn.execute(
        "INSERT INTO canon_source_lineage_events(id,tenant_id,workspace_id,source_id,version_id,extraction_id,status)"
        " VALUES(%s,'tenant','docs',%s,%s,%s,'committed')",
        (str(uuid4()), target.source_id, target.version_id, target.extraction_id),
    )


def test_final_rollback_keeps_previous_native_and_search_heads_and_replays_exact_payload(route):
    db, role, embedding_set = route
    source = str(uuid4())
    with psycopg.connect(db, autocommit=True) as conn:
        with conn.transaction():
            seed(conn, source)
            first, body = prepare(conn, embedding_set, source)
        with conn.transaction():
            runtime(conn, role)
            token = journal(conn, "claim", Jsonb(asdict(first)), 60)
        with conn.transaction():
            runtime(conn, role)
            journal(conn, "begin", Jsonb(asdict(first)), token)
            conn.execute("RESET ROLE")
            native_write(conn, first, body)
            runtime(conn, role)
            journal(conn, "activate", Jsonb(asdict(first)), token, first.manifest_digest, first.record_count)
        with conn.transaction():
            runtime(conn, role)
            selection = journal(conn, "pin", "tenant", "docs", [source], 1, "blue", 60)
            assert selection["targets"] == [asdict(first)]
            assert journal(conn, "pin_valid", "tenant", "docs", selection["lease_id"])
        with conn.transaction():
            candidate, body = prepare(conn, embedding_set, source, empty=True)
            target = Jsonb(asdict(candidate))
            token = journal(conn, "claim", target, 60)
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="Prepared projection must commit"),
            conn.transaction(),
        ):
            scope(conn)
            journal(conn, "begin", target, token)
            native_write(conn, candidate, body)
        with conn.transaction():
            runtime(conn, role)
            assert journal(conn, "ready", Jsonb(asdict(first)))
            assert not journal(conn, "ready", target)
            loaded = journal(conn, "lookup", "tenant", "docs", candidate.operation_id)
            assert loaded == {"target": asdict(candidate), "state": "prepared", "payload": body}
            assert journal(conn, "claim", target, 60) is None
        with conn.transaction():
            scope(conn)
            journal(conn, "begin", target, token)
            native_write(conn, candidate, body)
            journal(conn, "activate", target, token, candidate.manifest_digest, 0)
        with conn.transaction():
            runtime(conn, role)
            assert journal(conn, "ready", target)
            assert not journal(conn, "ready", Jsonb(asdict(first)))
            assert not journal(conn, "pin_valid", "tenant", "docs", selection["lease_id"])
            assert journal(conn, "release", "tenant", "docs", selection["lease_id"])


def test_lease_takeover_integrity_and_epoch_fencing(route):
    db, role, embedding_set = route
    source = str(uuid4())
    with psycopg.connect(db, autocommit=True) as conn:
        with conn.transaction():
            seed(conn, source)
            candidate, body = prepare(conn, embedding_set, source)
            target = Jsonb(asdict(candidate))
            first_token = journal(conn, "claim", target, 60)
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="different immutable payload"),
            conn.transaction(),
        ):
            runtime(conn, role)
            journal(conn, "prepare", target, body.replace("sample", "changed"))
        with conn.transaction():
            conn.execute(
                "UPDATE canon_revision.projection_targets SET lease_until=clock_timestamp() WHERE generation_id=%s",
                (candidate.generation_id,),
            )
            runtime(conn, role)
            next_token = journal(conn, "claim", target, 60)
            assert next_token > first_token
            assert not journal(conn, "fail", target, first_token, None)
        with pytest.raises(psycopg.errors.CheckViolation, match="fence"), conn.transaction():
            runtime(conn, role)
            journal(conn, "begin", target, first_token)
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="Canonical vectors differ"),
            conn.transaction(),
        ):
            scope(conn)
            journal(conn, "begin", target, next_token)
            native_write(conn, candidate, body, drift=True)
            journal(conn, "activate", target, next_token, candidate.manifest_digest, 1)
        with conn.transaction(force_rollback=True):
            conn.execute(
                "UPDATE canon_revision.projection_routes SET route_revision=2,collection_incarnation='green'"
            )
            with pytest.raises(psycopg.errors.CheckViolation, match="route"), conn.transaction():
                scope(conn)
                journal(conn, "begin", target, next_token)
        with conn.transaction():
            conn.execute("UPDATE canon_sources SET n_chunks=n_chunks WHERE id=%s", (source,))
        with pytest.raises(psycopg.errors.CheckViolation, match="preparation is stale"), conn.transaction():
            runtime(conn, role)
            journal(conn, "begin", target, next_token)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            runtime(conn, role)
            journal(conn, "lookup", "other", "docs", candidate.operation_id)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            runtime(conn, role)
            conn.execute("UPDATE canon_revision.projection_targets SET state='ready'")


def test_operation_lookup_active_selection_and_fence_plans_remain_indexed(route):
    db, _, _ = route
    with psycopg.connect(db) as conn, conn.transaction(force_rollback=True):
        conn.execute("""
            INSERT INTO canon_revision.projection_targets
                (generation_id,tenant_id,workspace_id,operation_id,source_id,target,payload,
                 source_incarnation,expected_revision,expected_set_revision,state)
            SELECT md5(g::text)::uuid,'growth','docs',g::text,g::text,'{}','{"records":[]}',1,1,1,
                   CASE WHEN g%5=0 THEN 'ready' ELSE 'prepared' END
                FROM generate_series(1,20000) AS g
        """)
        conn.execute("ANALYZE canon_revision.projection_targets")
        for predicate in (
            "tenant_id='growth' AND workspace_id='docs' AND operation_id='4110'",
            "tenant_id='growth' AND workspace_id='docs' AND source_id='4110' AND state='ready'",
            "generation_id=md5('4110')::uuid",
        ):
            plan = conn.execute(
                "EXPLAIN (ANALYZE, BUFFERS) SELECT target FROM canon_revision.projection_targets WHERE "
                + predicate
            ).fetchall()
            rendered = "\n".join(row[0] for row in plan)
            assert "Index Scan" in rendered and "Seq Scan" not in rendered, rendered
            assert "rows=1 loops=1" in rendered, rendered


async def test_caller_owned_async_session_replays_stored_numbers_and_persists_failure(route):
    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from flycanon.core.services.sources.lineage.projection_journal import ProjectionJournal
    from flycanon.models.repositories.lineage.repository import NativeLineageUnit

    db, role, embedding_set = route
    with psycopg.connect(db) as connection:
        source = str(uuid4())
        seed(connection, source)
        target, body = prepare(connection, embedding_set, source)
    engine = create_async_engine(make_url(db).set(drivername="postgresql+asyncpg"))
    try:
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)).as_string()))
            await session.execute(
                text(
                    "SELECT set_config('app.tenant_id','tenant',true),"
                    "set_config('app.workspace_id','docs',true)"
                )
            )
            repository: ProjectionJournal = NativeLineageUnit(session).projections
            retained = await repository.lookup("tenant", "docs", target.operation_id)
            assert retained is not None and retained.target == target
            assert retained.payload == json.loads(body)
            assert type(retained.payload["output"]["numeric_metadata"]) is float
            assert await repository.prepare(target, retained.payload) == target
            damaged = {**retained.payload, "records": []}
            with pytest.raises(ValueError, match="differ"):
                await repository.prepare(target, damaged)
            token = await repository.claim(target)
            assert token is not None
            assert await repository.fail(target, token, retry_seconds=None)
            assert await repository.claim(target) is None
            result = await repository.lookup("tenant", "docs", target.operation_id)
            assert result is not None and result.state == "failed"
    finally:
        await engine.dispose()


def test_crash_on_final_claim_reports_retry_exhaustion(route):
    db, role, embedding_set = route
    with psycopg.connect(db) as conn:
        source = str(uuid4())
        seed(conn, source)
        target, _ = prepare(conn, embedding_set, source)
        conn.execute(
            "UPDATE canon_revision.projection_targets SET attempts=11,fence=11 WHERE generation_id=%s",
            (target.generation_id,),
        )
        assert journal(conn, "claim", Jsonb(asdict(target)), 60) == 12
        conn.execute(
            "UPDATE canon_revision.projection_targets SET lease_until=clock_timestamp() WHERE generation_id=%s",
            (target.generation_id,),
        )
        runtime(conn, role)
        assert journal(conn, "claim", Jsonb(asdict(target)), 60) is None
        assert journal(conn, "lookup", "tenant", "docs", target.operation_id)["state"] == "failed"
