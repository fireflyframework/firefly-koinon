# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Verify the installed intake interfaces using isolated PostgreSQL credentials."""

import json
import os
import runpy
import secrets
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy/provision_roles.py"
pytestmark = pytest.mark.integration


@pytest.fixture
def installation():
    owned = runpy.run_path(str(ROOT / "backend/tests/private_postgres_socket.py"))["owned_bulk_database"]
    with owned("intake_acl_") as url:
        pg = url.set(drivername="postgresql")
        runpy.run_path(str(ROOT / "deploy/migrate.py"))["migrate"](pg.render_as_string(hide_password=False))
        yield pg


def cli(url, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("KOINON_")}
    env["KOINON_MIGRATION_DATABASE_URL"] = url.render_as_string(hide_password=False)
    return subprocess.run([sys.executable, str(SCRIPT), *args], env=env, text=True, capture_output=True)


def test_operator_limit_audit_and_status(installation):
    def invoke(*args):
        result = cli(installation, *args)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    status = {"tenant": "acme", "charged_batches": 0, "retained_items": 0,
              "retained_item_limit": 100000, "reserved_bytes": 17}
    with psycopg.connect(installation.render_as_string(hide_password=False), autocommit=True) as admin:
        admin.execute(
            "INSERT INTO koinon_bulk_quotas(id,reserved_bytes,active_uploads) VALUES ('tenant:acme',17,0)"
        )
        assert invoke("--intake-capacity-status", "acme") == status
        for prior in (100000, 9):
            assert invoke("--intake-retained-item-limit", "9", "--reason", "Approved test budget") == {
                "previous_limit": prior, "retained_item_limit": 9,
            }
        assert invoke("--intake-capacity-status", "acme") == {**status, "retained_item_limit": 9}
        for args in (
            ("--intake-retained-item-limit", "4"),
            ("--intake-retained-item-limit", "4", "--reason", "   "),
            ("--intake-retained-item-limit", "0", "--reason", "change"),
            ("--intake-capacity-status", "acme", "--grant"),
            ("--intake-capacity-status", "acme", "--intake-retained-item-limit", "2", "--reason", "change"),
        ):
            assert cli(installation, *args).returncode != 0
        assert admin.execute(
            "SELECT principal=session_user, previous_limit,new_limit,reason FROM intake_capacity.policy_audit"
        ).fetchall() == [(True, 100000, 9, "Approved test budget")]


def test_provisioned_capacity_privileges_and_ownership(installation, monkeypatch):
    provisioner = runpy.run_path(str(SCRIPT))
    uri = installation.render_as_string(hide_password=False)
    monkeypatch.setenv("KOINON_MIGRATION_DATABASE_URL", uri)
    scope = [key for key, _, _ in provisioner["ROLES"]] + [
        "KOINON_ANSWER_PUBLISHER_DATABASE_URL", "KOINON_ANSWER_MAINTENANCE_DATABASE_URL",
        "KOINON_CLAIMED_DATABASE_URL", "KOINON_FOLDER_VERIFIER_DATABASE_URL",
        "KOINON_FOLDER_VERIFIER_CANON_DATABASE_URL", "KOINON_PROVIDER_OBSERVATION_DATABASE_URL",
    ]
    suffix = uuid4().hex[:12]
    with psycopg.connect(uri, autocommit=True) as admin, ExitStack() as cleanup:
        ack = f"intake_ack_{suffix}"

        def drop(role):
            if admin.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone():
                if role == ack:
                    admin.execute(
                        sql.SQL("REASSIGN OWNED BY {} TO CURRENT_USER").format(sql.Identifier(role))
                    )
                admin.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
                admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))

        logins = {}
        for i, key in enumerate(scope):
            role = f"intake_{suffix}_{i}"
            logins[key] = installation.set(username=role, password=secrets.token_urlsafe(24))
            monkeypatch.setenv(key, logins[key].render_as_string(hide_password=False))
            cleanup.callback(drop, role)
        executor = logins["KOINON_CLAIMED_DATABASE_URL"].username
        for key in scope[-4:]:
            monkeypatch.setenv(key.removesuffix("URL") + "ROLE", logins[key].username)
        monkeypatch.delenv("KOINON_OIDC_ISSUER", raising=False)
        cleanup.callback(drop, ack)
        provisioner["provision_native_acknowledgement"](admin, ack)
        ownership = (
            "SELECT 'relation',oid,relowner FROM pg_class WHERE relnamespace IN "
            "('public'::regnamespace,'intake_capacity'::regnamespace) "
            "UNION ALL SELECT 'function',oid,proowner FROM pg_proc WHERE pronamespace IN "
            "('public'::regnamespace,'intake_capacity'::regnamespace) ORDER BY 1,2"
        )
        before = admin.execute(ownership).fetchall()
        provision = provisioner["provision"]
        provision(grants=True, native_ack_role=ack)
        provision(check=True, native_ack_role=ack)
        assert admin.execute(ownership).fetchall() == before
        assert admin.execute(
            "SELECT has_schema_privilege(%s,'intake_capacity','USAGE'),"
            "EXISTS(SELECT FROM pg_proc WHERE pronamespace='intake_capacity'::regnamespace "
            "AND has_function_privilege(%s,oid,'EXECUTE'))", (ack, ack),
        ).fetchone() == (False, False)
        for key, url in logins.items():
            writer = key in {"KOINON_DATABASE_URL", "KOINON_ANSWER_PUBLISHER_DATABASE_URL"}
            settles = writer or url.username == executor
            with psycopg.connect(url.render_as_string(hide_password=False), autocommit=True) as db:
                assert db.execute(
                    "SELECT has_schema_privilege(current_user,'intake_capacity','USAGE')"
                ).fetchone() == (settles,)
                actual = db.execute(
                    "SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                    "WHERE n.nspname='intake_capacity' "
                    "AND has_function_privilege(current_user,p.oid,'EXECUTE')"
                ).fetchall()
                expected = {"settle_source_batch"} if settles else set()
                if writer:
                    expected.update(("charge_batch", "usage"))
                assert {name for name, in actual} == expected
                for query in (
                    "SELECT intake_capacity.configure_retained_item_limit(1,'unapproved')",
                    "SELECT * FROM intake_capacity.inspect_usage('acme')",
                    "UPDATE intake_capacity.tenant_usage SET retained_items=0",
                ):
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        db.execute(query)
        for statement in (
            "GRANT pg_read_all_data TO {}",
            "GRANT SELECT (retained_items) ON intake_capacity.tenant_usage TO PUBLIC",
            "GRANT EXECUTE ON FUNCTION intake_capacity.guard_charge() TO PUBLIC",
            "GRANT EXECUTE ON FUNCTION intake_capacity.charge_batch(text,text) TO {}",
            "REVOKE EXECUTE ON FUNCTION intake_capacity.settle_source_batch(text,text,text,text) FROM {}",
        ):
            with admin.transaction(force_rollback=True):
                admin.execute(sql.SQL(statement).format(sql.Identifier(executor)))
                with pytest.raises(RuntimeError, match="Intake capacity"):
                    provisioner["provision_intake_capacity"](
                        admin, logins["KOINON_DATABASE_URL"].username,
                        logins["KOINON_ANSWER_PUBLISHER_DATABASE_URL"].username, executor,
                        configured_roles=[url.username for url in logins.values()], check=True,
                    )
