# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
import pytest
from flycanon.core.services.sources.async_ingest_service import AsyncIngestService
from flyquery.core.services.ingestion.workers import IngestWorker

from koinon.app import create_application


def config(enabled=True):
    return {
        "koinon": {
            "knowledge": {"enabled": enabled},
            "mcp": {"enabled": False},
            "security": {
                "issuer": "https://identity.invalid",
                "jwks_uri": "https://identity.invalid/keys",
                "client_id": "browser",
                "api_audience": "api",
                "authorization_uri": "https://identity.invalid/authorize",
                "token_uri": "https://identity.invalid/token",
                "redirect_uri": "http://127.0.0.1/callback",
                "cookie_secure": False,
            },
        }
    }


@pytest.mark.parametrize("with_environment", [False, True])
def test_default_omits_compatibility_routes_and_keeps_native_ingestion(monkeypatch, with_environment):
    from koinon.operations.configuration import environment_configuration

    if with_environment:
        monkeypatch.delenv("KOINON_CONFIG_FILE", raising=False)
        monkeypatch.delenv("KOINON_LEGACY_ENABLED", raising=False)
        monkeypatch.setenv("KOINON_OIDC_ISSUER", "https://identity.invalid/realm")
        monkeypatch.setenv("KOINON_DATABASE_URL", "postgresql+asyncpg://runtime@localhost/knowledge")
    application = create_application(environment_configuration() if with_environment else config())
    context = application.state.context
    assert context.container.contains_type(AsyncIngestService)
    assert context.container.contains_type(IngestWorker)
    paths = {route.path for route in application.routes}
    for prefix in ("/api/v1/", "/bff/api/v1/"):
        for domain in ("canon", "structured"):
            root = prefix + domain
            assert root not in paths and not any(path.startswith(root + "/") for path in paths)
        assert any(path.startswith(prefix + "tenants/{tenant_id}/content-sources") for path in paths)


def test_explicit_compatibility_flag_mounts_both_api_projections():
    values = config()
    values["koinon"]["legacy"] = {"enabled": True}
    paths = {route.path for route in create_application(values).routes}
    for prefix in ("/api/v1/", "/bff/api/v1/"):
        for domain in ("canon", "structured"):
            assert any(path.startswith(prefix + domain + "/") for path in paths)


def test_worker_has_native_core_without_any_registered_controller_or_http_application():
    application = create_application(config(), role="worker")
    context = application.state.context
    assert context.container.contains_type(AsyncIngestService) and context.container.contains_type(
        IngestWorker
    )
    assert not any(
        getattr(kind, "__pyfly_stereotype__", "") in {"controller", "rest_controller"}
        for kind in context.container.registered_types()
    )
    assert not hasattr(application, "router")


def test_explicit_knowledge_disable_leaves_native_core_and_capability_absent():
    application = create_application(config(False))
    assert not application.state.context.container.contains_type(AsyncIngestService)
    assert not application.state.context.container.contains_type(IngestWorker)
    assert all(not value["registered"] for value in application.state.capability_registry.domains.values())


def test_complete_worker_never_enables_shared_http_mcp_session_storage():
    values = config()
    values["koinon"]["mcp"] = {"enabled": True, "public_url": "https://knowledge.example.test/mcp"}
    application = create_application(values, role="worker")
    assert application.state.context.config.get("pyfly.mcp.sessions.enabled") is False
    assert not hasattr(application, "router")
