# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Canon promotion receipts under actual PostgreSQL writers and transaction locks."""

import os
import runpy
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from psycopg import sql
from psycopg.types.json import Json
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[4]
PREVIOUS = "0023_source_publication_baseline"
SOURCE = """INSERT INTO public.canon_sources
    (id, tenant_id, workspace_id, kind, status, content_sha256, content_bytes, n_chunks, metadata_json)
    VALUES (%s, 'tenant', 'docs', 'text', 'ingested', %s, 4, 0, '{}')"""
HOLD = """SELECT canon_revision.hold_promotion('tenant','docs',%s,%s,%s,%s,%s,%s)"""


def seed(conn, root):
    conn.execute(SOURCE, (root, "b" * 64))
    conn.execute(
        """INSERT INTO public.canon_source_heads(tenant_id,workspace_id,source_id,logical_key)
        VALUES('tenant','docs',%s,%s)""",
        (root, root),
    )
    return promote(conn, root)


def promote(conn, root, *, split_commit=False):
    version, artifact, extraction, operation, attempt = (str(uuid4()) for _ in range(5))
    descriptor = "c" * 64
    conn.execute(
        """INSERT INTO public.canon_source_artifacts
        (id,tenant_id,workspace_id,source_id,role,sha256,bytes,object_key)
        VALUES (%s,'tenant','docs',%s,'original',%s,4,%s)""",
        (artifact, root, "b" * 64, artifact),
    )
    binding = {
        "schema": "koinon.source-publication-binding.v1",
        "attempt_id": attempt,
        "descriptor_sha256": descriptor,
    }
    conn.execute(
        """INSERT INTO public.canon_source_versions
        (id,tenant_id,workspace_id,source_id,artifact_id,logical_key,operation_id,source_publication_json)
        VALUES (%s,'tenant','docs',%s,%s,%s,%s,%s)""",
        (version, root, artifact, root, operation, Json(binding)),
    )
    conn.execute(
        """INSERT INTO public.canon_source_extractions
        (id,tenant_id,workspace_id,source_id,version_id,purpose,normalized_artifact_id,implementation,
         coverage,projection) VALUES (%s,'tenant','docs',%s,%s,'ingestion',%s,'{}','file_section','{}')""",
        (extraction, root, version, artifact),
    )
    conn.execute(
        "UPDATE public.canon_source_heads SET version_id=%s,extraction_id=%s WHERE source_id=%s",
        (version, extraction, root),
    )
    if split_commit:
        conn.commit()
    conn.execute(
        """INSERT INTO public.canon_source_lineage_events
        (id,tenant_id,workspace_id,source_id,version_id,extraction_id,status)
        VALUES(%s,'tenant','docs',%s,%s,%s,'committed')""",
        (str(uuid4()), root, version, extraction),
    )
    return root, operation, attempt, descriptor, version, extraction


@pytest.fixture(scope="module")
def database():
    uri = os.environ.get("KOINON_CONTENT_SOURCES_TEST_PG_URL")
    if not uri:
        pytest.skip("Requires an explicitly owned PostgreSQL instance")
    url = make_url(uri)
    assert url.host == "127.0.0.1" and url.port not in (None, 18783)
    name = "canon_guard_" + uuid4().hex
    role = "canon_runtime_" + uuid4().hex
    target = url.set(database=name)
    engine = create_engine(target.set(drivername="postgresql+psycopg"))
    db = target.render_as_string(hide_password=False)
    configure = runpy.run_path(str(ROOT / "deploy/migrate.py"))["history_config"]
    versions = ROOT / "packages/canon/migrations/versions"
    with psycopg.connect(uri, autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(sql.Identifier(name))
        )
        try:
            admin.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
            with engine.begin() as conn:
                command.upgrade(configure("canon", versions, conn), PREVIOUS)
            legacy = str(uuid4())
            with psycopg.connect(db) as conn:
                legacy_receipt = seed(conn, legacy)
            with engine.connect() as conn:
                command.upgrade(configure("canon", versions, conn), "head")
            yield db, role, legacy_receipt
        finally:
            engine.dispose()
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
            admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))


def test_promotion_stops_matching_after_head_changes_and_returns(database):
    db, _, legacy = database
    root = str(uuid4())
    with psycopg.connect(db) as conn:
        receipt = seed(conn, root)
        assert conn.execute(HOLD, receipt).fetchone() == (True,)
        assert conn.execute(HOLD, legacy).fetchone() == (False,)
        conn.commit()
        second = promote(conn, root)
        assert conn.execute(HOLD, second).fetchone() == (True,)
        conn.execute(
            "UPDATE canon_source_heads SET version_id=%s,extraction_id=%s WHERE source_id=%s",
            (receipt[4], receipt[5], root),
        )
        assert conn.execute(HOLD, receipt).fetchone() == (False,)
        assert conn.execute(HOLD, second).fetchone() == (False,)


def test_deleted_and_recreated_source_cannot_reuse_first_incarnation(database):
    db, _, _ = database
    root = str(uuid4())
    with psycopg.connect(db) as conn:
        receipt = seed(conn, root)
        original = conn.execute(
            "SELECT incarnation FROM canon_revision.source_roots WHERE source_id=%s", (root,)
        ).fetchone()[0]
        conn.execute("DELETE FROM canon_sources WHERE id=%s", (root,))
        conn.execute(SOURCE, (root, "b" * 64))
        revised = conn.execute(
            "SELECT incarnation FROM canon_revision.source_roots WHERE source_id=%s", (root,)
        ).fetchone()[0]
        assert revised > original
        assert conn.execute(HOLD, receipt).fetchone() == (False,)


def test_guard_holds_only_its_scoped_root_through_owning_transaction(database):
    db, _, _ = database
    root, other = str(uuid4()), str(uuid4())
    with psycopg.connect(db) as owning, psycopg.connect(db) as opposing:
        receipt = seed(owning, root)
        seed(owning, other)
        owning.commit()
        assert owning.execute(HOLD.replace("'tenant'", "'other'"), receipt).fetchone() == (False,)
        assert owning.execute(HOLD.replace("'docs'", "'other'"), receipt).fetchone() == (False,)
        assert owning.execute(HOLD, receipt).fetchone() == (True,)
        opposing.execute("SET LOCAL lock_timeout = '250ms'")
        opposing.execute("UPDATE canon_sources SET filename='new-name' WHERE id=%s", (other,))
        opposing.commit()
        opposing.execute("SET LOCAL lock_timeout = '250ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            opposing.execute("UPDATE canon_sources SET filename='new-name' WHERE id=%s", (root,))
        opposing.rollback()
        owning.commit()
        opposing.execute("SET LOCAL lock_timeout = '250ms'")
        opposing.execute("UPDATE canon_sources SET filename='new-name' WHERE id=%s", (root,))
        opposing.commit()
        assert owning.execute(HOLD, receipt).fetchone() == (False,)


def test_runtime_reprovision_preserves_private_guard_and_evidence(database):
    db, role, _ = database
    grant = runpy.run_path(str(ROOT / "deploy/provision_roles.py"))["grant_table"]
    root = str(uuid4())
    with psycopg.connect(db) as conn:
        for _ in range(2):
            for (relation,) in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' AND starts_with(tablename,'canon_')"
            ).fetchall():
                grant(conn, relation, role)
        conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
        conn.execute(
            "SELECT set_config('app.tenant_id','tenant',true),set_config('app.workspace_id','docs',true)"
        )
        receipt = seed(conn, root)
        assert conn.execute(
            "SELECT has_schema_privilege(current_user,'canon_revision','USAGE')"
        ).fetchone() == (False,)
        conn.execute("RESET ROLE")
        assert conn.execute(HOLD, receipt).fetchone() == (True,)


def test_late_event_cannot_mint_evidence_for_an_earlier_native_commit(database):
    db, _, _ = database
    with psycopg.connect(db) as conn:
        root = str(uuid4())
        seed(conn, root)
        conn.commit()
        with pytest.raises(psycopg.errors.CheckViolation):
            promote(conn, root, split_commit=True)


def test_guarded_source_writer_declares_all_roots_before_writing(database):
    db, _, _ = database
    first, second = str(uuid4()), str(uuid4())
    with psycopg.connect(db) as conn:
        first_receipt = seed(conn, first)
        seed(conn, second)
        # Exercise the preceding migration too, where the write is still accepted.
        if conn.execute("SELECT to_regprocedure('canon_revision.enforce_writers(boolean)')").fetchone()[0]:
            conn.execute("SELECT canon_revision.enforce_writers(true)")
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState), conn.transaction():
            conn.execute("UPDATE canon_sources SET filename='unguarded' WHERE id=%s", (first,))
        assert conn.execute(HOLD, first_receipt).fetchone() == (False,)
        conn.execute(
            "SELECT set_config('app.tenant_id','tenant',true),set_config('app.workspace_id','docs',true)"
        )
        conn.execute("SELECT public.canon_claim_source_writes('tenant','docs',%s)", ([first],))
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState), conn.transaction():
            conn.execute("UPDATE canon_sources SET filename='wrong root' WHERE id=%s", (second,))
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState), conn.transaction():
            conn.execute("SELECT public.canon_claim_source_writes('tenant','docs',%s)", ([second],))
        conn.execute("UPDATE canon_sources SET filename='guarded' WHERE id=%s", (first,))
        current = promote(conn, first)
        assert conn.execute(HOLD, current).fetchone() == (True,)
        conn.rollback()


def test_runtime_cannot_reuse_another_transaction_or_acquire_a_held_root(database):
    db, role, _ = database
    first, second = str(uuid4()), str(uuid4())
    grant = runpy.run_path(str(ROOT / "deploy/provision_roles.py"))["grant_table"]
    with psycopg.connect(db) as owning, psycopg.connect(db) as opposing:
        seed(owning, first)
        seed(owning, second)
        grant(owning, "canon_sources", role)
        owning.execute(
            sql.SQL(
                "GRANT EXECUTE ON FUNCTION public.canon_claim_source_writes(text,text,text[]) TO {}"
            ).format(sql.Identifier(role))
        )
        owning.execute("SELECT canon_revision.enforce_writers(true)")
        owning.commit()
        try:
            for conn in (owning, opposing):
                conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
                conn.execute(
                    "SELECT set_config('app.tenant_id','tenant',true),set_config('app.workspace_id','docs',true)"
                )
            claim = "SELECT public.canon_claim_source_writes('tenant','docs',%s)"
            owning.execute(claim, ([first],))
            opposing.execute("SET LOCAL lock_timeout='150ms'")
            with pytest.raises(psycopg.errors.LockNotAvailable), opposing.transaction():
                opposing.execute(claim, ([first],))
            opposing.execute(claim, ([second],))
            assert opposing.execute(
                "UPDATE canon_sources SET filename='disjoint' WHERE id=%s RETURNING filename", (second,)
            ).fetchone() == ("disjoint",)
            opposing.commit()
            owning.commit()
            with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState), owning.transaction():
                owning.execute("UPDATE canon_sources SET filename='expired' WHERE id=%s", (first,))
            with pytest.raises(psycopg.errors.InsufficientPrivilege), owning.transaction():
                owning.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
                owning.execute("SELECT public.canon_claim_source_writes('other','docs',%s)", ([first],))
        finally:
            owning.rollback()
            opposing.rollback()
            owning.execute("SELECT canon_revision.enforce_writers(false)")
            owning.commit()


def test_predeclared_root_lookup_uses_its_scoped_index(database):
    db, _, _ = database
    with psycopg.connect(db) as conn:
        conn.execute("""
            INSERT INTO canon_revision.source_roots(tenant_id,workspace_id,source_id,incarnation,revision)
            SELECT 'load-test','docs',n::text,1,1 FROM generate_series(1,12000) n
        """)
        conn.execute("ANALYZE canon_revision.source_roots")
        plan = conn.execute("""
            EXPLAIN (ANALYZE, FORMAT JSON) SELECT 1 FROM canon_revision.source_roots
            WHERE (tenant_id,workspace_id,source_id)=('load-test','docs','7112') FOR UPDATE
        """).fetchone()[0][0]["Plan"]
        assert plan["Actual Rows"] == 1
        scan = plan["Plans"][0]
        assert scan["Index Name"] == "source_roots_pkey"
        assert scan["Actual Rows"] == 1
        conn.rollback()


def test_writer_epoch_cutover_waits_for_accepted_promotion(database):
    db, _, _ = database
    with psycopg.connect(db) as holder, psycopg.connect(db) as operator:
        receipt = seed(holder, str(uuid4()))
        holder.commit()
        assert holder.execute(HOLD, receipt).fetchone() == (True,)
        with pytest.raises(psycopg.errors.LockNotAvailable), operator.transaction(force_rollback=True):
            operator.execute("SET LOCAL statement_timeout='2s'")
            operator.execute("SELECT canon_revision.enforce_writers(true)")
        holder.commit()
        with operator.transaction(force_rollback=True):
            operator.execute("SELECT canon_revision.enforce_writers(true)")
            assert operator.execute(HOLD, receipt).fetchone() == (False,)
