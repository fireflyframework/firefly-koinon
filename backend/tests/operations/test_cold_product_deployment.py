# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise the deployment CLI with three independent histories and a real session lock."""

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.integration


@pytest.fixture
def empty_database():
    admin_url = os.environ.get("KOINON_CONTENT_SOURCES_TEST_PG_URL")
    if not admin_url:
        pytest.skip("Requires an owned local PostgreSQL instance with the vector extension")
    base = make_url(admin_url)
    assert base.host == "127.0.0.1" and base.port not in (None, 18783)
    database = "product_migration_" + uuid4().hex
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(database)))
        try:
            yield base.set(database=database).render_as_string(hide_password=False)
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))


def test_full_deploy_preserves_lock_through_all_histories_and_read_only_checks(empty_database):
    def deploy(*flags):
        env = {**os.environ, "KOINON_MIGRATION_DATABASE_URL": empty_database}
        if "--check" in flags:
            env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        return subprocess.run(
            [sys.executable, str(ROOT / "deploy/migrate.py"), *flags],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

    before = deploy("--check")
    assert before.returncode != 0 and "native migration revision is not current" in before.stderr
    with psycopg.connect(empty_database) as connection:
        assert connection.execute("SELECT to_regclass('koinon_native_version')").fetchone() == (None,)
        connection.execute("""
            CREATE FUNCTION verify_deployment_lock() RETURNS event_trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()
                    AND classid = (hashtext('koinon-schema-migrations')::bigint >> 32)::integer::oid
                    AND objid = hashtext('koinon-schema-migrations')::oid AND objsubid = 1
                    AND granted AND mode = 'ExclusiveLock'
                ) THEN
                    RAISE EXCEPTION 'Missing deployment lock at index creation';
                END IF;
            END $$;
        """)
        connection.execute("""
            CREATE EVENT TRIGGER verify_deployment_lock ON ddl_command_start
            WHEN TAG IN ('CREATE INDEX') EXECUTE FUNCTION verify_deployment_lock()
        """)
    first = deploy()
    assert first.returncode == 0, first.stderr
    heads = dict(line.split(": ", 1) for line in first.stdout.splitlines())
    assert set(heads) == {"native", "canon", "structured"}
    with psycopg.connect(empty_database) as connection:
        # The Structured history creates this index outside its surrounding migration transaction.
        assert connection.execute(
            "SELECT indisvalid AND indisready FROM pg_index "
            "WHERE indexrelid = to_regclass('ix_flyquery_relations_source_provenance')"
        ).fetchone() == (True,)
        for history, revision in heads.items():
            table = sql.Identifier(f"koinon_{history}_version")
            assert connection.execute(sql.SQL("SELECT version_num FROM {}").format(table)).fetchall() == [
                (revision,)
            ]
    for result in (deploy(), deploy("--check")):
        assert result.returncode == 0, result.stderr
        assert result.stdout == first.stdout
