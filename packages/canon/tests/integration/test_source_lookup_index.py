# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise the bounded document-ownership lookup on populated Canon history."""

import os
import runpy
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from psycopg import sql
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[4]
PREVIOUS = "0025_source_writer_participation"
SOURCE = "4b2944df-ea61-be81-4911-110c21ddd974"  # Fixture source 8191.
LOOKUP = """SELECT id, logical_key, source_publication_json FROM public.canon_source_versions
    WHERE tenant_id = %s AND workspace_id = %s AND source_id = %s ORDER BY id LIMIT 1001"""


@pytest.fixture
def database():
    uri = os.environ.get("KOINON_CONTENT_SOURCES_TEST_PG_URL")
    if not uri:
        pytest.skip("Requires an explicitly owned PostgreSQL instance")
    url = make_url(uri)
    assert url.host == "127.0.0.1" and url.port not in (None, 18783)
    suffix = uuid4().hex
    name, reader = "canon_lookup_" + suffix, "canon_reader_" + suffix
    target = url.set(database=name)
    with psycopg.connect(uri, autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(sql.Identifier(name))
        )
        try:
            admin.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(reader)))
            yield target, reader
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
            admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(reader)))


def upgrade(target, revision):
    config = runpy.run_path(str(ROOT / "deploy/migrate.py"))["history_config"]
    engine = create_engine(target.set(drivername="postgresql+psycopg"))
    try:
        with engine.connect() as connection:
            command.upgrade(
                config("canon", ROOT / "packages/canon/migrations/versions", connection), revision
            )
    finally:
        engine.dispose()


def seed(conn, reader):
    conn.execute("""INSERT INTO public.canon_sources
        (id, tenant_id, workspace_id, kind, status, content_sha256, content_bytes, n_chunks, metadata_json)
        SELECT md5(n::text)::uuid::text, 'tenant', 'docs', 'text', 'ingested',
               repeat(md5(n::text),2), 4, 0, '{}'
        FROM generate_series(1, 8192) n""")
    conn.execute("""INSERT INTO public.canon_source_artifacts
        (id, tenant_id, workspace_id, source_id, role, sha256, bytes, object_key)
        SELECT gen_random_uuid()::text, tenant_id, workspace_id, id, 'original', content_sha256, 4, id
        FROM public.canon_sources""")
    conn.execute("""INSERT INTO public.canon_source_versions
        (id, tenant_id, workspace_id, source_id, artifact_id, logical_key, operation_id)
        SELECT gen_random_uuid()::text, tenant_id, workspace_id, source_id, id, source_id,
               gen_random_uuid()::text
        FROM public.canon_source_artifacts CROSS JOIN generate_series(1, 2) v""")
    conn.execute("ANALYZE public.canon_source_versions")
    conn.execute(sql.SQL("GRANT SELECT ON public.canon_source_versions TO {}").format(sql.Identifier(reader)))


def lookup_plan(conn, reader):
    conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(reader)))
    conn.execute("SET LOCAL app.tenant_id = 'tenant'")
    conn.execute("SET LOCAL app.workspace_id = 'docs'")
    parameters = ("tenant", "docs", SOURCE)
    rows = conn.execute(LOOKUP, parameters).fetchall()
    assert [row[1:] for row in rows] == [(SOURCE, None), (SOURCE, None)]
    assert rows[0][0] < rows[1][0]
    return conn.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + LOOKUP, parameters).fetchone()[0][0][
        "Plan"
    ]


def plan_nodes(plan):
    yield plan
    for child in plan.get("Plans", ()):
        yield from plan_nodes(child)


def test_populated_source_lookup_uses_scoped_index(database):
    target, reader = database
    uri = target.render_as_string(hide_password=False)
    upgrade(target, PREVIOUS)
    with psycopg.connect(uri) as conn:
        seed(conn, reader)
        before = lookup_plan(conn, reader)
    upgrade(target, "head")
    with psycopg.connect(uri) as conn:
        after = lookup_plan(conn, reader)

    assert any(
        all(key in node.get("Index Cond", "") for key in ("tenant_id", "workspace_id", "source_id"))
        for node in plan_nodes(after)
    ), after
    assert (
        after["Shared Hit Blocks"] + after["Shared Read Blocks"]
        < (before["Shared Hit Blocks"] + before["Shared Read Blocks"]) / 4
    )


def test_interrupted_concurrent_build_can_resume(database):
    target, _ = database
    uri = target.render_as_string(hide_password=False)
    upgrade(target, PREVIOUS)
    index = "ix_canon_source_versions_source_lookup"
    status_query = """SELECT indisvalid FROM pg_index WHERE indexrelid=to_regclass(%s)"""
    with psycopg.connect(uri, autocommit=True) as builder:
        # The build creates its catalog entry before waiting for this open writer.
        with psycopg.connect(uri) as writer:
            writer.execute("LOCK TABLE public.canon_source_versions IN ROW EXCLUSIVE MODE")
            builder.execute("SET lock_timeout = '300ms'")
            with pytest.raises(psycopg.errors.LockNotAvailable):
                builder.execute(
                    sql.SQL(
                        "CREATE INDEX CONCURRENTLY {} ON public.canon_source_versions "
                        "(source_id, tenant_id, workspace_id, id)"
                    ).format(sql.Identifier(index))
                )
            assert builder.execute(status_query, ("public." + index,)).fetchone() == (False,)
        upgrade(target, "head")
        assert builder.execute(status_query, ("public." + index,)).fetchone() == (True,)
