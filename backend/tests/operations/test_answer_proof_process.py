# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Release attestation credentials are specific to one process boundary."""

import pytest

from koinon.operations.process import process_configuration


def configuration(role, database_role):
    return {
        "koinon": {
            "process": {"role": role},
            "answers": {
                "release_proofs": {
                    "enabled": True,
                    "api_role": "catalog_api",
                    "publisher_role": "answer_worker",
                }
            },
        },
        "pyfly": {
            "data": {
                "relational": {
                    "url": f"postgresql+asyncpg://{database_role}@127.0.0.1/koinon",
                }
            }
        },
    }


@pytest.mark.parametrize("role,wrong_role", [("api", "answer_worker"), ("worker", "catalog_api")])
def test_enabled_proof_publication_rejects_a_cross_process_primary_role(role, wrong_role):
    with pytest.raises(ValueError, match="proof.*role"):
        process_configuration(configuration(role, wrong_role), role=role)


@pytest.mark.parametrize("role,database_role", [("api", "catalog_api"), ("worker", "answer_worker")])
def test_enabled_proof_publication_preserves_the_matching_primary_connection(role, database_role):
    supplied = configuration(role, database_role)
    actual = process_configuration(supplied, role=role)
    assert actual["pyfly"]["data"]["relational"]["url"] == supplied["pyfly"]["data"]["relational"]["url"]
    assert actual["pyfly"]["scheduling"]["enabled"] is (role == "worker")


def test_disabled_rollout_preserves_existing_local_process_configuration():
    actual = process_configuration({"koinon": {"process": {"role": "worker"}}}, role="worker")
    assert actual["pyfly"]["scheduling"]["enabled"] is True


def test_operator_aliases_enable_proof_publication_with_explicit_process_identities(monkeypatch):
    from koinon.operations.configuration import environment_configuration

    monkeypatch.setenv("KOINON_DATABASE_URL", "postgresql+asyncpg://catalog_api@127.0.0.1/koinon")
    monkeypatch.setenv("KOINON_OIDC_ISSUER", "https://identity.example.test/realms/koinon")
    monkeypatch.delenv("PYFLY_DATA_RELATIONAL_URL", raising=False)
    monkeypatch.setenv("KOINON_ANSWER_PROOFS_ENABLED", "true")
    monkeypatch.setenv("KOINON_ANSWER_PROOFS_API_ROLE", "catalog_api")
    monkeypatch.setenv("KOINON_ANSWER_PROOFS_PUBLISHER_ROLE", "answer_worker")
    monkeypatch.setenv("KOINON_PROCESS_ROLE", "worker")
    actual = environment_configuration()
    assert actual["koinon"]["process"]["role"] == "worker"
    assert actual["koinon"]["answers"]["release_proofs"] == {
        "enabled": True,
        "api_role": "catalog_api",
        "publisher_role": "answer_worker",
    }


@pytest.mark.parametrize("role", ["api", "worker"])
def test_enabled_composition_installs_mandatory_role_readiness_and_publisher(role):
    from test_role_composition import config

    from koinon.answers.configuration import AnswerProofReadiness
    from koinon.answers.release_proofs import AnswerReleaseProofPublisher
    from koinon.app import create_application

    values = config(False)
    values.update(configuration(role, "answer_worker" if role == "worker" else "catalog_api"))
    values["koinon"].update(config(False)["koinon"])
    application = create_application(values, role=role)
    assert application.state.context.container.contains_type(AnswerProofReadiness)
    assert application.state.context.container.contains_type(AnswerReleaseProofPublisher)


@pytest.mark.parametrize("role", ["api", "worker"])
@pytest.mark.parametrize("enabled", [True, False])
def test_source_composition_honors_activation_and_process_boundaries(role, enabled):
    import base64
    import secrets

    from test_role_composition import config

    from koinon.app import create_application
    from koinon.integrations.content_sources.mapping_api import SourceMappingController
    from koinon.integrations.content_sources.process_readiness import SourceProcessReadiness
    from koinon.integrations.content_sources.sync_worker import SourceSyncWorker

    values = config(False)
    values.update(configuration(role, "answer_worker" if role == "worker" else "catalog_api"))
    values["koinon"].update(config(False)["koinon"])
    values["koinon"]["answers"]["release_proofs"]["enabled"] = False
    values["koinon"]["content_sources"] = {
        "enabled": True,
        "synchronization_enabled": enabled,
        "master_key": base64.b64encode(secrets.token_bytes(32)).decode(),
    }
    application = create_application(values, role=role)
    container = application.state.context.container
    assert container.contains_type(SourceProcessReadiness) is enabled
    assert container.contains_type(SourceSyncWorker) is (enabled and role == "worker")
    assert container.contains_type(SourceMappingController) is (enabled and role == "api")
    if role == "worker":
        assert not hasattr(application, "router")


@pytest.mark.parametrize("login", ["catalog_api", "answer_worker", "different"])
def test_claimed_process_rejects_shared_and_wrong_primary_credentials(login):
    with pytest.raises(ValueError, match="database identity"):
        process_configuration(configuration("claimed", login), role="claimed")


def test_claimed_process_only_installs_execution_resources_and_authenticates_its_login():
    from test_role_composition import config

    from koinon.answers.configuration import AnswerProofProcess, AnswerProofReadiness
    from koinon.answers.release_proofs import AnswerReleaseProofPublisher
    from koinon.app import create_application
    from koinon.integrations.content_sources.sync_worker import SourceSyncWorker
    from koinon.knowledge.bulk.execution import BulkExecutor
    from koinon.knowledge.bulk_queries.execution import QueryBatchExecutor

    values = configuration("claimed", "koinon_bulk_executor")
    values["koinon"].update(config()["koinon"])
    values["koinon"]["content_sources"] = {"enabled": True, "synchronization_enabled": True}
    application = create_application(values, role="claimed")
    context = application.state.context
    assert context.get_bean(AnswerProofProcess).username == "koinon_bulk_executor"
    assert context.container.contains_type(AnswerProofReadiness)
    assert not context.container.contains_type(AnswerReleaseProofPublisher)
    assert all(context.container.contains_type(kind) for kind in (BulkExecutor, QueryBatchExecutor))
    from koinon.integrations.content_sources.configuration import (
        SourceConnectionService,
        SourceCredentialVault,
    )
    from koinon.integrations.content_sources.folder_readiness_worker import FolderReadinessObserver

    assert not any(
        context.container.contains_type(kind)
        for kind in (
            SourceSyncWorker,
            FolderReadinessObserver,
            SourceConnectionService,
            SourceCredentialVault,
        )
    )
    assert not context.config.get("pyfly.scheduling.enabled")
    assert not context.config.get("pyfly.mcp.sessions.enabled")
    assert not hasattr(application, "router")


@pytest.fixture(scope="module")
def claimed_login_database():
    import runpy
    from pathlib import Path
    from uuid import uuid4

    import psycopg
    from psycopg import sql

    from tests.private_postgres_socket import owned_bulk_database

    with owned_bulk_database("claimed_start_") as url:
        root = Path(__file__).resolve().parents[3]
        admin_url = url.set(drivername="postgresql").render_as_string(hide_password=False)
        runpy.run_path(str(root / "deploy/migrate.py"))["migrate"](admin_url)
        login = "executor_" + uuid4().hex[:16]
        name = sql.Identifier(login)
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOINHERIT").format(name))
            try:
                admin.execute(
                    sql.SQL("GRANT SELECT ON koinon_bulk_items,koinon_query_batch_items TO {}").format(name)
                )
                yield url.set(username=login).render_as_string(hide_password=False), login, admin
            finally:
                admin.execute(sql.SQL("DROP OWNED BY {}").format(name))
                admin.execute(sql.SQL("DROP ROLE {}").format(name))


@pytest.mark.integration
@pytest.mark.parametrize(
    "module,profile,excess_grant,message",
    [
        ("koinon.knowledge.bulk.worker", "environment", False, "Bulk worker lost its claimed item"),
        ("koinon.knowledge.bulk_queries.worker", "file", False, "Query lease unavailable"),
        ("koinon.knowledge.bulk.worker", "environment", True, "privileges do not match this process"),
    ],
)
def test_real_claimed_entrypoint_reaches_exact_lease_with_restricted_login(
    module,
    profile,
    excess_grant,
    message,
    claimed_login_database,
    monkeypatch,
    tmp_path,
):
    import subprocess
    import sys
    from datetime import UTC, datetime, timedelta

    import yaml
    from psycopg import sql

    from koinon.knowledge.bulk.worker import claimed_child_environment

    url, login, admin = claimed_login_database
    issuer = "https://identity.example.test/realms/koinon"
    if profile == "file":
        child = tmp_path / "executor.yml"
        child.write_text(
            yaml.safe_dump(
                {
                    "pyfly": {
                        "data": {
                            "relational": {
                                "url": url,
                                "ddl-auto": "none",
                                "datasources": {domain: {"url": url} for domain in ("canon", "structured")},
                            }
                        }
                    },
                    "koinon": {
                        "security": {"issuer": issuer},
                        "storage": {
                            "structured": {"root": str(tmp_path / "tables")},
                            "documents": {"root": str(tmp_path / "documents")},
                        },
                    },
                }
            )
        )
        parent = tmp_path / "supervisor.yml"
        parent.write_text(
            yaml.safe_dump(
                {
                    "koinon": {
                        "answers": {"release_proofs": {"enabled": True, "executor_role": login}},
                        "process": {"claimed_config_file": str(child)},
                    }
                }
            )
        )
        monkeypatch.setenv("KOINON_CONFIG_FILE", str(parent))
    else:
        monkeypatch.setenv("KOINON_CLAIMED_DATABASE_URL", url)
        monkeypatch.setenv("KOINON_CANON_DATABASE_URL", url)
        monkeypatch.setenv("KOINON_STRUCTURED_DATABASE_URL", url)
        monkeypatch.setenv("KOINON_CLAIMED_DATABASE_ROLE", login)
        monkeypatch.setenv("KOINON_ANSWER_PROOFS_ENABLED", "true")
        monkeypatch.setenv("KOINON_OIDC_ISSUER", issuer)
        monkeypatch.setenv("KOINON_SCHEMA_POLICY", "none")
        monkeypatch.setenv("KOINON_STRUCTURED_STORAGE_ROOT", str(tmp_path / "tables"))
        monkeypatch.setenv("KOINON_DOCUMENT_STORAGE_ROOT", str(tmp_path / "documents"))
    if excess_grant:
        admin.execute(
            sql.SQL(
                "GRANT EXECUTE ON FUNCTION public.koinon_publish_release_proof(text,text,text,integer) TO {}"
            ).format(sql.Identifier(login))
        )
    expiry = datetime.now(UTC) + timedelta(minutes=2)
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-m",
                module,
                "--claimed-item",
                "missing",
                "--worker",
                "owner",
                "--attempt",
                "1",
                "--deadline-seconds",
                "45",
                "--lease-expires-at",
                expiry.isoformat(),
            ],
            env=claimed_child_environment(),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    finally:
        if excess_grant:
            admin.execute(
                sql.SQL(
                    "REVOKE EXECUTE ON FUNCTION public.koinon_publish_release_proof"
                    "(text,text,text,integer) FROM {}"
                ).format(sql.Identifier(login))
            )
    assert result.returncode == 1
    assert message in result.stderr, result.stderr[-2800:]


def test_standalone_supervisor_keeps_worker_identity_without_running_extra_consumers(monkeypatch):
    import asyncio
    import os
    import runpy
    import sys

    from test_role_composition import config

    from koinon.answers.configuration import AnswerProofProcess
    from koinon.app import create_application
    from koinon.knowledge.bulk import worker

    # Simulate the operator invoking either dedicated CLI in a fully enabled worker deployment.
    for key, value in (
        ("PYFLY_KOINON_PROCESS_ROLE", "worker"),
        ("PYFLY_KOINON_KNOWLEDGE_BULK_WORKER_ENABLED", "true"),
        ("PYFLY_KOINON_KNOWLEDGE_BULK_QUERY_WORKER_ENABLED", "true"),
        ("PYFLY_SCHEDULING_ENABLED", "true"),
        ("PYFLY_MCP_SESSIONS_ENABLED", "true"),
    ):
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(sys, "argv", ["bulk-worker"])
    monkeypatch.setattr(asyncio, "run", lambda supervisor: supervisor.close())
    runpy.run_path(worker.__file__, run_name="__main__")
    assert os.environ["PYFLY_SCHEDULING_ENABLED"] == "false"
    values = configuration("worker", "answer_worker")
    values["koinon"].update(config()["koinon"])
    application = create_application(
        worker.claimed_child_configuration(values, role="supervisor"), role="supervisor"
    )
    ctx = application.state.context
    assert ctx.get_bean(AnswerProofProcess).username == "answer_worker"
    assert ctx.config.get("pyfly.scheduling.enabled") in (False, "false")
    assert ctx.config.get("pyfly.session.enabled") is False
    assert not hasattr(application, "router")
    assert ctx.config.get("koinon.process.role") == "supervisor"
