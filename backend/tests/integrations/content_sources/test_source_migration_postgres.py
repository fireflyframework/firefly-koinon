# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Upgrade real primary history without altering retained organizational data."""

import importlib.util
import os
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.script import ScriptDirectory
from psycopg import sql
from sqlalchemy.engine import make_url

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[4]
TABLES = (
    "koinon_content_connections",
    "koinon_content_authorizations",
    "koinon_content_mappings",
    "koinon_content_objects",
    "koinon_content_imports",
    "koinon_content_publication_baselines",
    "koinon_content_publication_targets",
)


def load(filename):
    spec = importlib.util.spec_from_file_location(Path(filename).stem, ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def source_database(record_property):
    uri = os.environ.get("KOINON_CONTENT_SOURCES_TEST_PG_URL")
    if not uri:
        pytest.skip("Requires an explicitly owned content-source PostgreSQL fixture")
    base = make_url(uri)
    assert base.host == "127.0.0.1" and base.port not in (None, 18783)
    suffix = uuid4().hex[:12]
    database, role = "source_schema_" + suffix, "source_runtime_" + suffix
    with psycopg.connect(uri, autocommit=True) as admin, ExitStack() as cleanup:
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS").format(
                sql.Identifier(role)
            )
        )
        cleanup.callback(admin.execute, sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
        admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(sql.Identifier(database))
        )
        cleanup.callback(
            admin.execute, sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database))
        )
        target = base.set(database=database)
        record_property("owned_database", database)
        record_property("owned_runtime_role", role)
        engine = sa.create_engine(target.set(drivername="postgresql+psycopg"))
        cleanup.callback(engine.dispose)
        with engine.connect() as connection:
            config = load("deploy/migrate.py").history_config(
                "native", ROOT / "deploy/migrations/native_versions", connection
            )
            command.upgrade(config, "koinon_0044_knowledge_modes")
            connection.commit()
            connection.exec_driver_sql(
                "INSERT INTO lattice_tenants(id,name,created_at) VALUES('retained','Retained',now())"
            )
            connection.commit()
        yield target, role, engine


@contextmanager
def process_role_urls(target, tmp_path, monkeypatch, *, native_ack=False):
    """Provision the deployed grants on all histories in an owned test database."""
    from uuid import uuid4

    import psycopg
    from psycopg import sql
    from sqlalchemy.engine import make_url

    load("deploy/migrate.py").migrate(target.render_as_string(hide_password=False))
    generated = load("deploy/generate_local_configuration.py").generate(tmp_path / "private-processes")
    values = dict(line.split("=", 1) for line in (generated / "migration.env").read_text().splitlines())
    suffix = uuid4().hex[:10]
    urls = {}
    for key, value in values.items():
        if key == "KOINON_MIGRATION_DATABASE_URL":
            continue
        parsed = make_url(value)
        url = parsed.set(
            username=parsed.username + "_" + suffix,
            host=target.host,
            port=target.port,
            database=target.database,
        )
        urls[key] = url
        monkeypatch.setenv(key, url.render_as_string(hide_password=False))
    monkeypatch.setenv("KOINON_MIGRATION_DATABASE_URL", target.render_as_string(hide_password=False))
    monkeypatch.setenv("KOINON_CLAIMED_DATABASE_ROLE", urls["KOINON_CLAIMED_DATABASE_URL"].username)
    ack_owner = f"source_ack_{suffix}" if native_ack else None
    try:
        load("deploy/provision_roles.py").provision(grants=True, native_ack_role=ack_owner)
        yield urls
    finally:
        # These unique roles were created by this test; preexisting databases remain untouched.
        with psycopg.connect(target.render_as_string(hide_password=False), autocommit=True) as administrator:
            if (
                ack_owner
                and administrator.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (ack_owner,)).fetchone()
            ):
                owner = sql.Identifier(ack_owner)
                administrator.execute(sql.SQL("REASSIGN OWNED BY {} TO CURRENT_USER").format(owner))
                administrator.execute(sql.SQL("DROP OWNED BY {}").format(owner))
                administrator.execute(sql.SQL("DROP ROLE {}").format(owner))
            for url in urls.values():
                exists = administrator.execute(
                    "SELECT EXISTS(SELECT FROM pg_roles WHERE rolname=%s)",
                    (url.username,),
                ).fetchone()[0]
                if exists:
                    administrator.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(url.username)))
                    administrator.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(url.username)))


def upgrade_sources(engine, revision="head"):
    with engine.connect() as connection:
        config = load("deploy/migrate.py").history_config(
            "native", ROOT / "deploy/migrations/native_versions", connection
        )
        command.upgrade(config, revision)
        connection.commit()


def test_source_migration_preserves_retained_rows_and_matches_entity_contracts(source_database):
    _, _, engine = source_database
    with engine.connect() as connection:
        tenants = "SELECT to_jsonb(t) FROM lattice_tenants t ORDER BY id"
        before = connection.exec_driver_sql(tenants).scalars().all()
    upgrade_sources(engine)
    with engine.connect() as connection:
        inspector = sa.inspect(connection)
        assert set(TABLES) <= set(inspector.get_table_names())
        assert connection.exec_driver_sql(tenants).scalars().all() == [
            {**tenant, "executor_row_lock": None} for tenant in before
        ]
        config = load("deploy/migrate.py").history_config(
            "native", ROOT / "deploy/migrations/native_versions", connection
        )
        assert connection.exec_driver_sql("SELECT version_num FROM koinon_native_version").scalar_one() == (
            ScriptDirectory.from_config(config).get_current_head()
        )
        from koinon.integrations.content_sources.entities import (
            PersonalSourceConnection,
            SourceAuthorizationChallenge,
        )
        from koinon.integrations.content_sources.import_entities import SourceImportAttempt
        from koinon.integrations.content_sources.mapping_entities import SourceMapping, SourceObject
        from koinon.integrations.content_sources.publication_entities import (
            SourcePublicationBaseline,
            SourcePublicationTarget,
            SourcePublicationTransaction,
        )

        for entity in (
            PersonalSourceConnection,
            SourceAuthorizationChallenge,
            SourceMapping,
            SourceObject,
            SourceImportAttempt,
            SourcePublicationBaseline,
            SourcePublicationTarget,
            SourcePublicationTransaction,
        ):
            actual = {column["name"]: column for column in inspector.get_columns(entity.__tablename__)}
            assert set(actual) == set(entity.__table__.columns.keys())
            for column in entity.__table__.columns:
                assert actual[column.name]["nullable"] == column.nullable
            actual_indexes = {index["name"] for index in inspector.get_indexes(entity.__tablename__)}
            assert {index.name for index in entity.__table__.indexes} <= actual_indexes
            expected_foreign = {tuple(fk.column_keys) for fk in entity.__table__.foreign_key_constraints}
            actual_foreign = {
                tuple(fk["constrained_columns"]) for fk in inspector.get_foreign_keys(entity.__tablename__)
            }
            assert expected_foreign <= actual_foreign
            expected_checks = {
                check.name for check in entity.__table__.constraints if isinstance(check, sa.CheckConstraint)
            }
            assert expected_checks <= {
                check["name"] for check in inspector.get_check_constraints(entity.__tablename__)
            }


def test_runtime_grants_keep_origin_bindings_and_receipts_protected(source_database):
    target, role, engine = source_database
    upgrade_sources(engine)
    uri = target.set(drivername="postgresql").render_as_string(hide_password=False)
    roles = load("deploy/provision_roles.py")
    with psycopg.connect(uri) as owner:
        owner.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(role)))
        for table in TABLES:
            roles.grant_table(owner, table, role)
    with psycopg.connect(uri) as owner:
        for table in TABLES:
            assert owner.execute(
                "SELECT has_table_privilege(%s,%s,'SELECT'),has_table_privilege(%s,%s,'INSERT'),"
                "has_table_privilege(%s,%s,'DELETE'),has_table_privilege(%s,%s,'TRUNCATE')",
                (role, table) * 4,
            ).fetchone() == (True, True, False, False)
        assert owner.execute(
            "SELECT has_column_privilege(%s,'koinon_content_imports','remote_version','UPDATE'),"
            "has_column_privilege(%s,'koinon_content_imports','receipt_json','UPDATE')",
            (role, role),
        ).fetchone() == (False, True)


def test_provider_feed_writer_grants_preserve_receipts_and_detect_drift(source_database):
    target, role, engine = source_database
    upgrade_sources(engine)
    roles = load("deploy/provision_roles.py")
    uri = target.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(uri) as owner:
        for suffix in ("states", "pages", "resolutions", "expansions", "usage"):
            roles.grant_table(owner, "koinon_content_feed_" + suffix, role)
        assert owner.execute(
            "SELECT has_table_privilege(%s,'koinon_content_feed_pages','INSERT'),"
            "has_table_privilege(%s,'koinon_content_feed_pages','DELETE'),"
            "has_any_column_privilege(%s,'koinon_content_feed_pages','UPDATE'),"
            "has_column_privilege(%s,'koinon_content_feed_states','revision','UPDATE'),"
            "has_column_privilege(%s,'koinon_content_feed_states','mapping_id','UPDATE')",
            (role,) * 5,
        ).fetchone() == (True, False, False, True, False)
        roles.check_provider_feed_grants(owner, role)
        owner.execute("GRANT SELECT (resume_ciphertext) ON koinon_content_feed_states TO PUBLIC")
        with pytest.raises(RuntimeError, match="feed grants"):
            roles.check_provider_feed_grants(owner, role)
        roles.grant_table(owner, "koinon_content_feed_states", role)
        roles.check_provider_feed_grants(owner, role)
        owner.execute(
            sql.SQL("REVOKE UPDATE (revision) ON koinon_content_feed_states FROM {}").format(
                sql.Identifier(role)
            )
        )
        with pytest.raises(RuntimeError, match="feed grants"):
            roles.check_provider_feed_grants(owner, role)


def test_deployed_provider_feed_roles_isolate_checkpoints(source_database, tmp_path, monkeypatch):
    target, _, _ = source_database
    with process_role_urls(target, tmp_path, monkeypatch, native_ack=True) as urls:
        publisher = urls["KOINON_ANSWER_PUBLISHER_DATABASE_URL"].username
        api = urls["KOINON_DATABASE_URL"].username
        maintenance = urls["KOINON_ANSWER_MAINTENANCE_DATABASE_URL"].username
        with psycopg.connect(target.render_as_string(hide_password=False)) as owner:
            def access(role):
                return owner.execute(
                    "SELECT has_table_privilege(%s,'koinon_content_feed_pages','INSERT'),"
                    "has_column_privilege(%s,'koinon_content_feed_pages','events_ciphertext','SELECT'),"
                    "has_column_privilege(%s,'koinon_content_feed_resolutions','blocks_read','SELECT')",
                    (role,) * 3,
                ).fetchone()
            assert access(publisher) == (True, True, True)
            assert access(api) == (False, False, True)
            executor = urls["KOINON_CLAIMED_DATABASE_URL"]
            assert access(executor.username) == (False, False, False)
            with psycopg.connect(
                executor.set(drivername="postgresql").render_as_string(hide_password=False)
            ) as child:
                assert child.execute(
                    "SELECT item_id FROM koinon_content_feed_resolutions "
                    "WHERE tenant_id=%s AND mapping_id=%s AND state='pending' AND blocks_publication "
                    "AND (object_id=%s OR (affects_descendants AND item_id=%s))",
                    ("tenant", "mapping", "object", "parent"),
                ).fetchall() == []
            for role in (maintenance, "flyquery_admin", "flyquery_app"):
                assert access(role) == (False, False, False)
        # Run the same read-only capability verification that follows --grant at deployment.
        load("deploy/provision_roles.py").provision(check=True)


def test_owner_inventory_uses_index_with_ten_thousand_connections(source_database):
    _, _, engine = source_database
    upgrade_sources(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("""
            INSERT INTO koinon_content_connections
                (id,tenant_id,owner,provider,status,revision,config_fingerprint,scopes,created_at,updated_at)
            SELECT 'connection-' || n, 'retained', 'person-' || n, 'google_drive',
                   'pending', 1, '', '[]'::json, now(), now()
            FROM generate_series(1,10000) AS n
        """)
        connection.exec_driver_sql("ANALYZE koinon_content_connections")
        plan = connection.exec_driver_sql("""
            EXPLAIN (ANALYZE, FORMAT JSON)
            SELECT id FROM koinon_content_connections
            WHERE tenant_id='retained' AND owner='person-9800'
        """).scalar_one()[0]["Plan"]
        assert plan["Actual Rows"] == 1
        assert plan["Node Type"] in {"Index Scan", "Bitmap Heap Scan", "Index Only Scan"}
        indexes = [plan, *plan.get("Plans", [])]
        assert any(node.get("Index Name") == "ix_content_connection_owner" for node in indexes)


def test_reprovisioned_retention_role_can_only_append_and_read(source_database):
    target, role, engine = source_database
    upgrade_sources(engine)
    provisioner = load("deploy/provision_roles.py")
    uri = target.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(uri) as connection:
        for table in ("koinon_content_original_reservations", "koinon_content_original_versions"):
            connection.execute(
                sql.SQL("GRANT UPDATE (attempt_id), DELETE, TRUNCATE ON public.{} TO {}").format(
                    sql.Identifier(table), sql.Identifier(role)
                )
            )
            provisioner.grant_table(connection, table, role)
            privileges = connection.execute(
                "SELECT has_table_privilege(%s,%s,'SELECT'), has_table_privilege(%s,%s,'INSERT'),"
                "has_any_column_privilege(%s,%s,'UPDATE'), has_table_privilege(%s,%s,'DELETE'),"
                "has_table_privilege(%s,%s,'TRUNCATE')",
                (role, table) * 5,
            ).fetchone()
            assert privileges == (True, True, False, False, False)


def test_native_acknowledgement_owner_checks_columns_and_membership(source_database):
    target, runtime, _ = source_database
    url = target.set(drivername="postgresql").render_as_string(hide_password=False)
    load("deploy/migrate.py").migrate(url)
    provision = load("deploy/provision_roles.py").provision_native_acknowledgement
    role = runtime + "_ack"
    with psycopg.connect(url) as admin:
        provision(admin, role)
        provision(admin, role, check=True)
        assert admin.execute(
            "SELECT has_function_privilege(%s,'public.koinon_hold_claimed_native_publication()','EXECUTE'),"
            "has_table_privilege(%s,'canon_revision.source_roots','UPDATE'),"
            "has_column_privilege(%s,'canon_revision.source_roots','revision','UPDATE')",
            (runtime, role, role),
        ).fetchone() == (False, False, True)
        admin.execute(
            sql.SQL("REVOKE SELECT (artifact_id) ON public.canon_source_versions FROM {}").format(
                sql.Identifier(role)
            )
        )
        with pytest.raises(RuntimeError, match="Missing native acknowledgement SELECT"):
            provision(admin, role, check=True)
        provision(admin, role)
        admin.execute(
            sql.SQL("GRANT UPDATE ON canon_revision.source_roots TO {}").format(sql.Identifier(role))
        )
        with pytest.raises(RuntimeError, match="Excess native acknowledgement UPDATE"):
            provision(admin, role, check=True)
        admin.execute(
            sql.SQL("REVOKE UPDATE ON canon_revision.source_roots FROM {}").format(sql.Identifier(role))
        )
        provision(admin, role)
        admin.execute("GRANT UPDATE (artifact_id) ON public.canon_source_versions TO PUBLIC")
        with pytest.raises(RuntimeError, match="Excess native acknowledgement UPDATE"):
            provision(admin, role)
        admin.execute("REVOKE UPDATE (artifact_id) ON public.canon_source_versions FROM PUBLIC")
        admin.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(role), sql.Identifier(runtime)))
        with pytest.raises(RuntimeError, match="without memberships"):
            provision(admin, role, check=True)
        admin.rollback()
