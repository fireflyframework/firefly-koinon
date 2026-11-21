# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Independent native index writers and the promotion receipt held by Koinon."""

from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.types.json import Jsonb

from .test_source_head_revision import HOLD, promote, seed
from .test_source_head_revision import database as database


@pytest.fixture
def indexed(database):
    db, role, _ = database
    active, other = str(uuid4()), str(uuid4())
    roots = [str(uuid4()), str(uuid4())]
    chunks = [str(uuid4()), str(uuid4())]
    with psycopg.connect(db) as conn:
        conn.execute(
            "INSERT INTO canon_workspaces(id,tenant_id,name,status,active_embedding_set_id) "
            "VALUES('docs','tenant','Documents','active',%s) ON CONFLICT (id) DO UPDATE "
            "SET active_embedding_set_id=excluded.active_embedding_set_id",
            (active,),
        )
        for identifier in (active, other):
            conn.execute(
                "INSERT INTO canon_embedding_sets(id,tenant_id,workspace_id,provider,model,dimensions,status,"
                "config_fingerprint) VALUES(%s,'tenant','docs','local','fixed',64,'active','fixture')",
                (identifier,),
            )
        for root, chunk in zip(roots, chunks, strict=True):
            seed(conn, root)
            conn.execute(
                "INSERT INTO canon_chunks(id,source_id,index_in_source,total_chunks,content,char_start,char_end,"
                "tenant_id,workspace_id) VALUES (%s,%s,0,1,'sample',0,6,'tenant','docs')",
                (chunk, root),
            )
            for identifier in (active, other):
                conn.execute(
                    "INSERT INTO canon_chunk_vectors(id,set_id,namespace,embedding,dim,model,text,metadata) "
                    "VALUES(%s,%s,'t/tenant/w/docs',%s,64,'local:fixed','sample',%s)",
                    (chunk, identifier, str([1] + [0] * 63), Jsonb({"source_id": root, "doc_id": root})),
                )
        conn.execute("UPDATE canon_sources SET n_chunks=1 WHERE id=ANY(%s)", (roots,))
        receipt = promote(conn, roots[0])
        for statement in (
            "GRANT SELECT,UPDATE ON canon_chunk_vectors TO {}",
            "GRANT SELECT ON canon_embedding_sets TO {}",
        ):
            conn.execute(sql.SQL(statement).format(sql.Identifier(role)))
    return db, role, active, other, chunks, receipt


def refresh(conn, role, chunk, identifier):
    conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
    conn.execute(
        "SELECT set_config('app.tenant_id','tenant',true),set_config('app.workspace_id','docs',true),"
        "set_config('app.scope_namespace','t/tenant/w/docs',true)"
    )
    conn.execute("SET LOCAL lock_timeout='300ms'")
    assert (
        conn.execute(
            "UPDATE canon_chunk_vectors SET embedding=%s WHERE id=%s AND set_id=%s",
            (str([0, 1] + [0] * 62), chunk, identifier),
        ).rowcount
        == 1
    )


def test_active_vector_refresh_serializes_on_its_source_and_set(indexed):
    db, role, active, other, chunks, receipt = indexed
    with psycopg.connect(db) as reader, psycopg.connect(db) as writer:
        assert reader.execute(HOLD, receipt).fetchone() == (True,)
        for chunk, identifier in ((chunks[0], other), (chunks[1], active)):
            with writer.transaction():
                refresh(writer, role, chunk, identifier)
        with pytest.raises(psycopg.errors.LockNotAvailable), writer.transaction():
            refresh(writer, role, chunks[0], active)
        reader.commit()
        with writer.transaction(force_rollback=True):
            refresh(writer, role, chunks[0], active)
        assert reader.execute(HOLD, receipt).fetchone() == (True,)
        reader.commit()
        with writer.transaction():
            refresh(writer, role, chunks[0], active)
        assert reader.execute(HOLD, receipt).fetchone() == (False,)


def test_active_set_switch_cannot_revalidate_an_earlier_promotion(indexed):
    db, _, active, alternate, _, receipt = indexed
    with psycopg.connect(db) as reader, psycopg.connect(db) as writer:
        assert reader.execute(HOLD, receipt).fetchone() == (True,)
        switch = "UPDATE canon_workspaces SET active_embedding_set_id=%s WHERE id='docs'"
        with pytest.raises(psycopg.errors.LockNotAvailable), writer.transaction():
            writer.execute("SET LOCAL lock_timeout='300ms'")
            writer.execute(switch, (alternate,))
        reader.commit()
        with writer.transaction():
            writer.execute(switch, (alternate,))
            writer.execute(switch, (active,))
        assert reader.execute(HOLD, receipt).fetchone() == (False,)


def test_moved_chunk_invalidates_both_source_memberships(indexed):
    db, _, _, _, chunks, receipt = indexed
    with psycopg.connect(db) as owner:
        other_source = owner.execute(
            "SELECT source_id FROM canon_chunks WHERE id=%s", (chunks[1],)
        ).fetchone()[0]
        other_receipt = promote(owner, other_source)
        owner.commit()
        owner.execute(
            "UPDATE canon_chunks SET source_id=%s,index_in_source=1 WHERE id=%s", (other_source, chunks[0])
        )
        owner.commit()
        assert owner.execute(HOLD, receipt).fetchone() == (False,)
        assert owner.execute(HOLD, other_receipt).fetchone() == (False,)


def test_in_flight_vector_writer_blocks_validation_until_its_outcome(indexed):
    db, role, active, _, chunks, receipt = indexed
    with psycopg.connect(db) as reader, psycopg.connect(db) as writer:
        with writer.transaction(force_rollback=True):
            refresh(writer, role, chunks[0], active)
            with pytest.raises(psycopg.errors.LockNotAvailable), reader.transaction():
                reader.execute("SET LOCAL lock_timeout='300ms'")
                reader.execute(HOLD, receipt)
        assert reader.execute(HOLD, receipt).fetchone() == (True,)


def test_promotion_cannot_attest_an_indexed_source_with_a_missing_active_vector(indexed):
    db, _, active, _, chunks, original = indexed
    with psycopg.connect(db) as owner:
        source_id = original[0]
        owner.execute("UPDATE canon_sources SET n_chunks=1 WHERE id=%s", (source_id,))
        owner.execute("DELETE FROM canon_chunk_vectors WHERE set_id=%s AND id=%s", (active, chunks[0]))
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="Incomplete source vector projection"),
            owner.transaction(),
        ):
            promote(owner, source_id)
        assert owner.execute(
            "SELECT version_id FROM canon_source_heads WHERE source_id=%s", (source_id,)
        ).fetchone() == (original[4],)
