# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
import asyncio
import contextvars
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from koinon.knowledge.bulk.settings import BulkSettings
from koinon.knowledge.bulk.worker import BulkWorker
from koinon.knowledge.bulk_queries.worker import QueryWorker
from koinon.workers.admission import WorkAdmission, WorkAdmissionSettings


@pytest.mark.parametrize("kind", [BulkWorker, QueryWorker])
async def test_bulk_claim_waits_for_shared_permit_and_keeps_it_until_child_cleanup(kind):
    admission = WorkAdmission(WorkAdmissionSettings(worker_capacity=1))
    settings = BulkSettings(worker_enabled=True, query_worker_enabled=True)
    lease = SimpleNamespace(item_id="item")
    entered, drained = asyncio.Event(), asyncio.Event()
    queue = SimpleNamespace(claim=AsyncMock(return_value=lease))
    worker = kind(queue, settings, admission)

    async def execute(value):
        assert admission.worker_active == 1
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            assert admission.worker_active == 1
            await asyncio.sleep(0.01)
            drained.set()

    worker.supervise = execute
    async with admission.hold("structured"):
        task = asyncio.create_task(worker.tick(), context=contextvars.Context())
        await asyncio.sleep(0.01)
        queue.claim.assert_not_awaited()
    await asyncio.wait_for(entered.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert drained.is_set() and admission.worker_active == 0
    queue.claim.assert_awaited_once()


def test_api_forces_bulk_off_and_worker_retains_explicit_optin():
    from koinon.operations.process import process_configuration

    enabled = {"koinon": {"knowledge": {"bulk": {"worker_enabled": True, "query_worker_enabled": True}}}}
    api = process_configuration(enabled, role="api")
    assert not api["koinon"]["knowledge"]["bulk"]["worker_enabled"]
    assert not api["koinon"]["knowledge"]["bulk"]["query_worker_enabled"]
    worker = process_configuration(enabled, role="worker")
    assert worker["koinon"]["knowledge"]["bulk"]["worker_enabled"]
    assert worker["koinon"]["knowledge"]["bulk"]["query_worker_enabled"]
    assert not process_configuration({}, role="worker")["koinon"]["knowledge"]["bulk"]["worker_enabled"]


def test_claimed_child_is_resource_only_despite_inherited_worker_configuration(monkeypatch):
    from koinon.knowledge.bulk.worker import claimed_child_configuration, claimed_child_environment

    monkeypatch.setenv("PYFLY_KOINON_PROCESS_ROLE", "worker")
    monkeypatch.setenv("PYFLY_KOINON_KNOWLEDGE_BULK_WORKER_ENABLED", "true")
    monkeypatch.setenv("PYFLY_KOINON_KNOWLEDGE_BULK_QUERY_WORKER_ENABLED", "true")
    monkeypatch.setenv("PYFLY_SCHEDULING_ENABLED", "true")
    values = {
        "koinon": {
            "process": {"role": "worker"},
            "knowledge": {"bulk": {"worker_enabled": True, "query_worker_enabled": True}},
        },
        "pyfly": {"scheduling": {"enabled": True}},
    }
    monkeypatch.setenv("KOINON_DATABASE_URL", "postgresql+asyncpg://publisher@localhost/koinon")
    monkeypatch.setenv(
        "KOINON_CLAIMED_DATABASE_URL", "postgresql+asyncpg://koinon_bulk_executor@localhost/koinon"
    )
    monkeypatch.setenv("KOINON_OIDC_CLIENT_SECRET", "browser-only")
    monkeypatch.setenv("KOINON_MCP_OAUTH_ENCRYPTION_KEY", "browser-only")
    monkeypatch.setenv("PYFLY_KOINON_CONTENT_SOURCES_MASTER_KEY", "source-vault-only")
    monkeypatch.setenv("PYFLY_KOINON_CONTENT_SOURCES_PROVIDERS", "source-client-only")
    monkeypatch.setenv("UNRELATED_TOKEN", "unrelated")
    child = claimed_child_configuration(values)
    environment = claimed_child_environment()
    assert child["koinon"]["process"]["role"] == "claimed"
    assert child["pyfly"]["scheduling"]["enabled"] is False
    assert child["koinon"]["knowledge"]["bulk"] == {"worker_enabled": False, "query_worker_enabled": False}
    assert environment["PYFLY_KOINON_PROCESS_ROLE"] == "claimed"
    assert environment["KOINON_DATABASE_URL"] == "postgresql+asyncpg://koinon_bulk_executor@localhost/koinon"
    assert "KOINON_OIDC_CLIENT_SECRET" not in environment
    assert "KOINON_MCP_OAUTH_ENCRYPTION_KEY" not in environment
    assert "PYFLY_KOINON_CONTENT_SOURCES_MASTER_KEY" not in environment
    assert "PYFLY_KOINON_CONTENT_SOURCES_PROVIDERS" not in environment
    assert "UNRELATED_TOKEN" not in environment
    assert all(
        environment[key] == "false"
        for key in (
            "PYFLY_SCHEDULING_ENABLED",
            "PYFLY_KOINON_KNOWLEDGE_BULK_WORKER_ENABLED",
            "PYFLY_KOINON_KNOWLEDGE_BULK_QUERY_WORKER_ENABLED",
        )
    )
    assert values["koinon"]["process"]["role"] == "worker"


def test_worker_file_passes_only_its_dedicated_child_profile_and_expected_roles(tmp_path, monkeypatch):
    from koinon.knowledge.bulk.worker import claimed_child_environment

    profile = tmp_path / "executor.yml"
    profile.write_text(
        "pyfly:\n  data:\n    relational:\n      url: postgresql+asyncpg://scoped@localhost/knowledge\n"
    )
    parent = tmp_path / "worker.yml"
    parent.write_text(
        "koinon:\n"
        f"  process:\n    claimed_config_file: {profile}\n"
        "  answers:\n    release_proofs:\n      enabled: true\n      executor_role: scoped\n"
        "  security:\n    client_secret: only-for-browser\n"
        "pyfly:\n  data:\n    relational:\n      url: postgresql+asyncpg://publisher@localhost/knowledge\n"
    )
    monkeypatch.setenv("KOINON_CONFIG_FILE", str(parent))
    monkeypatch.delenv("KOINON_CLAIMED_CONFIG_FILE", raising=False)
    monkeypatch.delenv("KOINON_CLAIMED_DATABASE_URL", raising=False)
    monkeypatch.delenv("KOINON_CLAIMED_DATABASE_ROLE", raising=False)
    monkeypatch.delenv("KOINON_ANSWER_PROOFS_ENABLED", raising=False)
    actual = claimed_child_environment()
    assert actual["KOINON_CONFIG_FILE"] == str(profile)
    assert actual["KOINON_CLAIMED_DATABASE_ROLE"] == "scoped"
    assert actual["KOINON_ANSWER_PROOFS_ENABLED"] == "true"
    assert str(parent) not in actual.values()
    assert "KOINON_DATABASE_URL" not in actual
    monkeypatch.setenv("KOINON_CLAIMED_CONFIG_FILE", str(parent))
    with pytest.raises(ValueError, match="separate"):
        claimed_child_environment()


async def test_incomplete_child_identity_fails_before_taking_a_lease(monkeypatch):
    monkeypatch.setenv("KOINON_ANSWER_PROOFS_ENABLED", "true")
    for key in ("KOINON_CONFIG_FILE", "KOINON_CLAIMED_CONFIG_FILE", "KOINON_CLAIMED_DATABASE_URL"):
        monkeypatch.delenv(key, raising=False)
    queue = SimpleNamespace(claim=AsyncMock(return_value=None))
    worker = BulkWorker(queue, BulkSettings(worker_enabled=True), WorkAdmission(WorkAdmissionSettings()))
    with pytest.raises(ValueError, match="isolated claimed"):
        await worker.tick()
    queue.claim.assert_not_awaited()


@pytest.mark.parametrize("native_alias", ["KOINON_CANON_DATABASE_URL", "FLYQUERY_DATABASE_URL"])
def test_sealing_credentials_cannot_be_forwarded_under_a_native_datasource_alias(monkeypatch, native_alias):
    from koinon.knowledge.bulk.worker import claimed_child_environment

    monkeypatch.setenv("KOINON_ANSWER_PROOFS_ENABLED", "true")
    monkeypatch.setenv(
        "KOINON_CLAIMED_DATABASE_URL", "postgresql+asyncpg://koinon_bulk_executor@localhost/koinon"
    )
    monkeypatch.setenv(native_alias, "postgresql+asyncpg://koinon_answer_publisher@localhost/koinon")
    with pytest.raises(ValueError, match="native datasource"):
        claimed_child_environment()


@pytest.mark.parametrize(
    "section,entry",
    [
        ("content_sources", "master_key: source-vault-only"),
        ("content-sources", "master-key: source-vault-only"),
        ("content_sources", "providers: {drive: {secret: source-only}}"),
    ],
)
def test_claimed_profile_refuses_source_vault_credentials(tmp_path, monkeypatch, section, entry):
    from koinon.knowledge.bulk.worker import claimed_child_environment

    profile = tmp_path / "executor.yml"
    profile.write_text(f"koinon:\n  {section}:\n    {entry}\n")
    monkeypatch.setenv("KOINON_CLAIMED_CONFIG_FILE", str(profile))
    with pytest.raises(ValueError, match="credentials for a different process"):
        claimed_child_environment()
