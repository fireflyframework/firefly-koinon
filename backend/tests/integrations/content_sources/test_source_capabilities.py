# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Installation capabilities stay available independently from personal grants."""

import httpx
import pytest
from pyfly.context import ApplicationContext
from pyfly.core import Config
from pyfly.kernel import PyFlyException
from pyfly.security.context import SecurityContext
from pyfly.web.adapters.starlette.app import create_app
from pyfly.web.adapters.starlette.errors import global_exception_handler
from starlette.middleware.base import BaseHTTPMiddleware
from test_connection_lifecycle import lifecycle as lifecycle
from test_source_migration_postgres import source_database as source_database

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_capabilities_http_reports_configuration_without_exposing_grants(lifecycle, enabled):
    _, settings, _, context = lifecycle
    settings.enabled = enabled
    settings.synchronization_enabled = enabled
    settings.sync_min_interval_seconds = 1800
    settings.sync_max_interval_seconds = 7200
    settings.sync_max_scan_items = 200
    settings.sync_validation_max_active_per_owner = 1
    settings.sync_validation_max_active_per_tenant = 3
    settings.sync_validation_max_records_per_tenant = 17
    settings.sync_validation_max_retained_bytes_per_tenant = 32 * 1024 * 1024
    app = create_app(context=context, actuator_enabled=False)
    app.add_exception_handler(PyFlyException, global_exception_handler)

    async def identity(request, next_handler):
        request.state.security_context = SecurityContext(
            user_id="alice", attributes={"iss": "issuer", "sub": "alice"}
        )
        return await next_handler(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=identity)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        result = await client.get("/api/v1/tenants/tenant/content-sources/capabilities")
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["accounts_available"] is enabled
        assert body["inbound_only"] is True
        assert body["synchronization_available"] is enabled
        providers = {provider["provider"]: provider for provider in body["providers"]}
        assert providers["google_drive"]["consent_available"] is enabled
        assert providers["google_drive"]["display_name"] == "Google Drive"
        assert providers["onedrive"]["unavailable_reason"] == ("not_configured" if enabled else "disabled")
        assert body["schedule"]["min_interval_seconds"] == 1800
        assert body["schedule"]["max_interval_seconds"] == 7200
        assert body["validation_limits"] == {
            "max_scan_items": 200,
            "max_active_per_owner": 1,
            "max_active_per_tenant": 3,
            "max_records_per_tenant": 17,
            "max_retained_bytes_per_tenant": 32 * 1024 * 1024,
            "max_lifetime_seconds": 8 * 60 * 60,
            "lifetime_limited_by_session": True,
        }
        assert {"extension": ".txt", "mode": "document"} in body["formats"]
        assert not any(
            secret in result.text
            for secret in ("synthetic-secret", "source-client", "redirect_uri", "authorization_url")
        )
        assert (await client.get("/api/v1/tenants/other/content-sources/capabilities")).status_code == 403
        schema = (await client.get("/openapi.json")).json()
        assert "SourceCapabilitiesOutput" in schema["components"]["schemas"]


def test_api_exposes_synchronization_controls_with_a_separate_worker():
    from koinon.integrations.content_sources.configuration import register_source_synchronization
    from koinon.integrations.content_sources.presentation import SourcePresentation
    from koinon.integrations.content_sources.settings import ContentSourceSettings

    config = Config(
        {
            "koinon": {"process": {"role": "api"}},
            "pyfly": {"data": {"relational": {"url": "postgresql://koinon_catalog@localhost/koinon"}}},
        }
    )
    context = ApplicationContext(config)
    settings = ContentSourceSettings(enabled=True, synchronization_enabled=True)
    context.container.register_instance(ContentSourceSettings, settings)
    presentation = SourcePresentation(context.container, settings, None)
    assert not presentation.synchronization_available()
    register_source_synchronization(context, controllers=True)
    assert not context.container.contains("content_sources.worker")
    assert presentation.synchronization_available()
    settings.synchronization_enabled = False
    assert not presentation.synchronization_available()


def test_disabled_registration_exposes_capabilities_without_credential_services():
    from koinon.integrations.content_sources.configuration import register_source_accounts
    from koinon.integrations.content_sources.controllers import SourceCapabilitiesController
    from koinon.integrations.content_sources.credentials import SourceCredentialVault
    from koinon.integrations.content_sources.lifecycle import SourceConnectionService

    context = ApplicationContext(Config({}))
    register_source_accounts(context, {}, controllers=True)
    assert context.container.contains_type(SourceCapabilitiesController)
    assert not context.container.contains_type(SourceCredentialVault)
    assert not context.container.contains_type(SourceConnectionService)


def test_registration_preserves_an_existing_content_source_factory_binding():
    import base64

    from koinon.integrations.content_sources.configuration import register_source_accounts
    from koinon.integrations.content_sources.provider_ports import ContentSourceFactory

    class AlternateFactory:
        pass

    context = ApplicationContext(Config({}))
    context.register_bean(AlternateFactory)
    context.container.bind(ContentSourceFactory, AlternateFactory)
    config = {
        "koinon": {"content_sources": {"enabled": True, "master_key": base64.b64encode(bytes(32)).decode()}}
    }
    register_source_accounts(context, config, controllers=False)
    assert context.get_bean(ContentSourceFactory) is context.get_bean(AlternateFactory)


async def test_worker_uses_the_registered_native_publication_locator():
    from koinon.integrations.content_sources.configuration import register_source_synchronization
    from koinon.integrations.content_sources.source_publication import SourcePublicationWriter
    from koinon.integrations.content_sources.sync_intake import SourceSyncIntake
    from koinon.knowledge.bulk.authority import BulkAuthority
    from koinon.knowledge.bulk.ports import NativePublicationLocations

    class ClosedLocation:
        async def require_shared_database(self):
            raise PermissionError("Publication route is closed")

    class AlternateLocations:
        def locate(self, admission, receipt, domains, structured_operations):
            return ClosedLocation()

    context = worker_context()
    context.container.register_instance(SourceSyncIntake, object())
    context.container.register_instance(BulkAuthority, object())
    context.register_bean(AlternateLocations)
    context.container.bind(NativePublicationLocations, AlternateLocations)
    register_source_synchronization(context, controllers=False)

    writer = context.get_bean(SourcePublicationWriter)
    location = writer.publication_locations.locate(None, None, None, lambda: None)
    with pytest.raises(PermissionError, match="Publication route is closed"):
        await location.require_shared_database()


def worker_context():
    from koinon.integrations.content_sources.settings import ContentSourceSettings

    config = Config(
        {
            "koinon": {"process": {"role": "worker"}},
            "pyfly": {
                "data": {"relational": {"url": "postgresql://koinon_answer_publisher@localhost/koinon"}}
            },
        }
    )
    context = ApplicationContext(config)
    context.container.register_instance(
        ContentSourceSettings, ContentSourceSettings(enabled=True, synchronization_enabled=True)
    )
    return context


async def test_worker_dispatches_to_the_configured_replacement_operation():
    from datetime import UTC, datetime

    from koinon.integrations.content_sources.account_operations import SourceAccountOperations
    from koinon.integrations.content_sources.configuration import register_source_synchronization
    from koinon.integrations.content_sources.credentials import SourceCredentialVault
    from koinon.integrations.content_sources.folder_publication import FolderPublications
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.metadata_publication import SourceMetadata
    from koinon.integrations.content_sources.replacement_operations import (
        ReplacementOperations,
        SourceReplacementResult,
    )
    from koinon.integrations.content_sources.sync_files import SourceFiles
    from koinon.integrations.content_sources.sync_heartbeat import SourceSyncHeartbeat
    from koinon.integrations.content_sources.sync_runs import SourceRunLease
    from koinon.integrations.content_sources.sync_worker import SourceSyncWorker
    from koinon.integrations.content_sources.worker_ports import SourceWorkerOperations
    from koinon.knowledge.bulk.ports import SourceIntakeAdmission, SourceIntakeItem
    from koinon.workers.admission import WorkAdmission

    class AlternateReplacements:
        async def execute(self, admission, execution):
            return SourceReplacementResult("acknowledged", "operation", "held-attempt")

    class ReplacementRoute:
        def __init__(self):
            self.acknowledged = []

        async def dispatch_route(self, admission, execution):
            return "replacement"

        async def require_acknowledgement(self, execution, work_id, attempt_id):
            self.acknowledged.append((execution.run_id, work_id, attempt_id))

    context = worker_context()
    context.register_bean(AlternateReplacements)
    context.container.bind(ReplacementOperations, AlternateReplacements)
    route = ReplacementRoute()
    context.container.register_instance(SourceWorkerOperations, route)
    register_source_synchronization(context, controllers=False)
    for dependency in (
        SourceAccountOperations,
        SourceCredentialVault,
        FolderPublications,
        SourceMappings,
        SourceMetadata,
        SourceFiles,
        SourceSyncHeartbeat,
        WorkAdmission,
    ):
        context.container.register_instance(dependency, object())

    worker = context.get_bean(SourceSyncWorker)
    item = SourceIntakeItem("object", 1, "v2", "observation", "work", 1, 0, "a" * 64)
    admission = SourceIntakeAdmission(
        "tenant", "owner", "mapping", 1, 1, "run", ("workspace", "project", "folder"), (item,)
    )
    lease = SourceRunLease(
        "tenant",
        "owner",
        "mapping",
        "run",
        "job",
        "worker",
        1,
        1,
        1,
        "policy",
        datetime(2030, 1, 1, tzinfo=UTC),
        False,
    )
    assert await worker.dispatch(admission, lease) == "acknowledged"
    assert route.acknowledged == [("run", "work", "held-attempt")]
