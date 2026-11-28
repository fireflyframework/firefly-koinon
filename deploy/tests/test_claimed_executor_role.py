# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise the installed worker permissions as a real ordinary PostgreSQL login."""

import runpy
import secrets
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
import sqlalchemy as sa
from alembic import command
from psycopg import sql

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.integration


def test_executor_upgrade_and_role_boundary(monkeypatch):
    from contextlib import ExitStack

    owned = runpy.run_path(str(ROOT / "backend/tests/private_postgres_socket.py"))[
        "owned_bulk_database"
    ]
    migrations = runpy.run_path(str(ROOT / "deploy/migrate.py"))
    roles = runpy.run_path(str(ROOT / "deploy/provision_roles.py"))
    with owned("executor_acl_") as url, ExitStack() as cleanup:
        pg = url.set(drivername="postgresql")
        admin_uri = pg.render_as_string(hide_password=False)
        admin = cleanup.enter_context(psycopg.connect(admin_uri, autocommit=True))
        engine = sa.create_engine(pg.set(drivername="postgresql+psycopg"))
        cleanup.callback(engine.dispose)
        with engine.connect() as connection:
            config = migrations["history_config"](
                "native", ROOT / "deploy/migrations/native_versions", connection
            )
            command.upgrade(config, "koinon_0083_adopted_outcomes")
            connection.commit()
        admin.execute(
            "INSERT INTO lattice_tenants(id,name,created_at) VALUES ('acl-tenant','Before upgrade',now())"
        )
        heap = admin.execute(
            "SELECT pg_relation_filenode('lattice_tenants')"
        ).fetchone()[0]
        migrations["migrate"](admin_uri)
        migrations["migrate"](admin_uri, check=True)
        assert admin.execute(
            "SELECT pg_relation_filenode('lattice_tenants'),name,executor_row_lock "
            "FROM lattice_tenants WHERE id='acl-tenant'"
        ).fetchone() == (heap, "Before upgrade", None)

        suffix = uuid4().hex[:12]
        monkeypatch.setenv("KOINON_MIGRATION_DATABASE_URL", admin_uri)

        def remove(role):
            if admin.execute(
                "SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)
            ).fetchone():
                admin.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
                admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))

        keys = [key for key, _, _ in roles["ROLES"]]
        keys.extend(
            (
                "KOINON_ANSWER_PUBLISHER_DATABASE_URL",
                "KOINON_ANSWER_MAINTENANCE_DATABASE_URL",
                "KOINON_CLAIMED_DATABASE_URL",
            )
        )
        logins = {}
        for index, key in enumerate(keys):
            name = f"executor_acl_{suffix}_{index}"
            logins[key] = pg.set(username=name, password=secrets.token_urlsafe(24))
            monkeypatch.setenv(key, logins[key].render_as_string(hide_password=False))
            cleanup.callback(remove, name)
        executor = logins["KOINON_CLAIMED_DATABASE_URL"]
        publisher = logins["KOINON_ANSWER_PUBLISHER_DATABASE_URL"].username
        monkeypatch.setenv("KOINON_CLAIMED_DATABASE_ROLE", executor.username)
        roles["provision"]()
        roles["provision"](grants=True)
        roles["provision"](grants=True)
        roles["provision"](check=True)
        admin.execute(
            "INSERT INTO koinon_content_connections "
            "(id,tenant_id,owner,provider,status,revision,config_fingerprint,scopes,"
            "secret_ciphertext,created_at,updated_at) VALUES "
            "('owned-source','acl-tenant','alice','google_drive','connected',1,'fixture','[]',%s,now(),now()),"
            "('empty-source','acl-tenant','alice','google_drive','pending',1,'fixture','[]',NULL,now(),now())",
            (secrets.token_bytes(24),),
        )
        with psycopg.connect(
            executor.render_as_string(hide_password=False), autocommit=True
        ) as worker:
            assert worker.execute("SELECT current_user,session_user").fetchone() == (
                executor.username,
                executor.username,
            )
            assert worker.execute(
                "SELECT id FROM lattice_tenants FOR UPDATE"
            ).fetchone() == ("acl-tenant",)
            for connection_id, tenant, owner, expected in (
                ("owned-source", "acl-tenant", "alice", True),
                ("owned-source", "other-tenant", "alice", False),
                ("owned-source", "acl-tenant", "bob", False),
                ("empty-source", "acl-tenant", "alice", False),
            ):
                assert worker.execute(
                    "SELECT public.koinon_source_credential_present(%s,%s,%s)",
                    (connection_id, tenant, owner),
                ).fetchone() == (expected,)
            for table in ("koinon_bulk_items", "koinon_query_batch_items"):
                worker.execute(
                    sql.SQL("UPDATE {} SET error_code=NULL WHERE false").format(
                        sql.Identifier(table)
                    )
                )
            for statement in (
                "UPDATE lattice_tenants SET name='invalid' WHERE false",
                "UPDATE lattice_memberships SET role='admin' WHERE false",
                "UPDATE koinon_personal_tokens SET revoked_at=NULL WHERE false",
                "UPDATE koinon_providers SET enabled=true WHERE false",
                "UPDATE koinon_content_connections SET status='active' WHERE false",
                "SELECT secret_ciphertext FROM koinon_identity_providers WHERE false",
                "SELECT secret_ciphertext FROM koinon_content_connections WHERE false",
                "SELECT * FROM lattice_audit WHERE false",
                "INSERT INTO koinon_answer_release_proofs DEFAULT VALUES",
                "SELECT koinon_publish_release_proof('a','b','c',1)",
                "SELECT koinon_backfill_release_proof('a','b','c','d',1)",
                sql.SQL("SET ROLE {}").format(sql.Identifier(publisher)),
                sql.SQL("GRANT {} TO {}").format(
                    sql.Identifier(publisher), sql.Identifier(executor.username)
                ),
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    worker.execute(statement)
            with pytest.raises(psycopg.errors.CheckViolation):
                worker.execute(
                    "UPDATE lattice_tenants SET executor_row_lock=true WHERE id='acl-tenant'"
                )

        target = sql.Identifier(executor.username)
        admin.execute(
            sql.SQL("GRANT UPDATE(role) ON lattice_memberships TO {}").format(target)
        )
        with pytest.raises(
            RuntimeError, match="update columns differ on lattice_memberships"
        ):
            roles["grant_claimed_executor_role"](admin, executor.username, check=True)
        admin.execute(
            sql.SQL("REVOKE UPDATE(role) ON lattice_memberships FROM {}").format(target)
        )
        admin.execute(
            sql.SQL("GRANT SELECT ON koinon_chat_messages TO {}").format(target)
        )
        with pytest.raises(
            RuntimeError, match="unexpected access to koinon_chat_messages"
        ):
            roles["grant_claimed_executor_role"](admin, executor.username, check=True)
