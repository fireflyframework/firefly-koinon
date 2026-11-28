# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Upgrade the native schema one historical boundary at a time in cold deployment processes."""

import os
import subprocess
import sys

import psycopg
import pytest
import sqlalchemy as sa
from test_source_migration_postgres import ROOT
from test_source_migration_postgres import source_database as source_database

pytestmark = pytest.mark.integration

# Deployments can upgrade one revision per process without importing application entities.
UPGRADE = """
import os
import sys
from alembic import command
from sqlalchemy import create_engine
from deploy.migrate import HISTORIES, history_config

engine = create_engine(os.environ['KOINON_MIGRATION_DATABASE_URL'])
with engine.connect() as connection:
    command.upgrade(history_config(*HISTORIES[0], connection), sys.argv[1])
    connection.commit()
"""


def test_cold_upgrades_preserve_revision_boundaries_and_existing_rows(source_database):
    target, _, engine = source_database
    env = {
        **os.environ,
        "KOINON_MIGRATION_DATABASE_URL": target.set(drivername="postgresql+psycopg").render_as_string(
            hide_password=False
        ),
    }

    def upgrade(revision, *, check=True):
        result = subprocess.run(
            [sys.executable, "-c", UPGRADE, revision],
            cwd=ROOT,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            timeout=90,
        )
        if check:
            assert result.returncode == 0, result.stderr
        return result

    tenants = "SELECT to_jsonb(t) FROM lattice_tenants t ORDER BY id"
    with engine.connect() as connection:
        before = connection.exec_driver_sql(tenants).scalars().all()
    upgrade("koinon_0063_sync_operational")
    evidence = "koinon_content_sync_completion_evidence"
    resolution = "koinon_content_file_processing_resolutions"
    folder_columns = {"evidence_version", "processing_resolution_id", "resolution_sha256"}
    inspector = sa.inspect(engine)
    historical = {column["name"]: column for column in inspector.get_columns(evidence)}
    assert folder_columns.isdisjoint(historical)
    assert historical["attempt_id"]["type"].length == 64
    assert any(
        key["constrained_columns"] == ["attempt_id"] and key["referred_table"] == "koinon_content_imports"
        for key in inspector.get_foreign_keys(evidence)
    )
    assert not inspector.has_table(resolution)

    from test_sync_schema_postgres import job_and_run, seed_operational_mapping, work_and_observation

    with psycopg.connect(target.render_as_string(hide_password=False)) as writer:
        seed_operational_mapping(writer)
        job_and_run(writer, "operational", processing_revision="a" * 64)
        writer.execute("""INSERT INTO koinon_content_objects
            (id,tenant_id,mapping_id,item_id,generation,mapping_revision,remote_version,
             remote_name,remote_kind,state,updated_at)
            VALUES ('origin','retained','mapping','file-1',1,1,'v1','Guide.pdf','file','pending',now())""")
        work_and_observation(writer, run="operational")
        writer.execute("UPDATE koinon_content_sync_runs SET page_sequence=1 WHERE id='operational'")
        receipt = writer.execute("""INSERT INTO koinon_content_sync_completion_evidence AS e
            (tenant_id,mapping_id,run_id,work_id,object_id,generation,outcome,changed)
            VALUES ('retained','mapping','operational','work','origin',1,'skipped',false)
            RETURNING to_jsonb(e)""").fetchone()[0]

    # Reproduce a lost revision stamp after PostgreSQL has committed the expansion.
    with engine.begin() as connection:
        connection.exec_driver_sql("""
            CREATE FUNCTION interrupt_folder_stamp() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'simulated interruption before the folder revision stamp';
            END $$""")
        connection.exec_driver_sql("""
            CREATE TRIGGER interrupt_folder_stamp BEFORE UPDATE ON koinon_native_version
            FOR EACH ROW WHEN (NEW.version_num = 'koinon_0064_folder_processing')
            EXECUTE FUNCTION interrupt_folder_stamp()""")
    interrupted = upgrade("koinon_0064_folder_processing", check=False)
    assert interrupted.returncode != 0
    assert "simulated interruption before the folder revision stamp" in interrupted.stderr
    assert sa.inspect(engine).has_table(resolution)
    with engine.begin() as connection:
        assert connection.exec_driver_sql("SELECT version_num FROM koinon_native_version").scalar_one() == (
            "koinon_0063_sync_operational"
        )
        connection.exec_driver_sql("DROP TRIGGER interrupt_folder_stamp ON koinon_native_version")
        connection.exec_driver_sql("DROP FUNCTION interrupt_folder_stamp()")
    upgrade("koinon_0064_folder_processing")
    inspector = sa.inspect(engine)
    assert inspector.has_table(resolution)
    assert {
        column["name"] for column in inspector.get_columns(evidence)
    } == historical.keys() | folder_columns
    assert any(key["referred_table"] == resolution for key in inspector.get_foreign_keys(evidence))

    upgrade("head")
    with engine.connect() as connection:
        assert connection.exec_driver_sql(tenants).scalars().all() == [
            {**tenant, "executor_row_lock": None} for tenant in before
        ]
        assert connection.exec_driver_sql(
            "SELECT to_jsonb(e) FROM koinon_content_sync_completion_evidence e"
        ).scalar_one() == {
            **receipt,
            "evidence_version": 1,
            "processing_resolution_id": None,
            "resolution_sha256": None,
            "publication_adoption_id": None,
            "adoption_sha256": None,
        }
