# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""One native context for catalog, security, jobs and retained knowledge domains."""

import importlib.util
from contextlib import AsyncExitStack, asynccontextmanager
from copy import deepcopy
from json import JSONDecodeError
from types import SimpleNamespace

from pydantic import ValidationError
from pyfly.config.properties.data import parse_bool
from pyfly.context import ApplicationContext
from pyfly.core import Config, pyfly_application
from pyfly.kernel.exceptions import PyFlyException
from pyfly.web.adapters.fastapi.app import create_app
from pyfly.web.adapters.starlette.errors import global_exception_handler

from koinon import __version__
from koinon.api.controllers.audit import AuditController
from koinon.api.controllers.catalog import CatalogController
from koinon.api.controllers.catalog_hierarchy import CatalogHierarchyController
from koinon.api.controllers.catalog_reads import CatalogReadController
from koinon.api.controllers.context import ContextController
from koinon.api.controllers.jobs import JobController
from koinon.api.controllers.memberships import MembershipController
from koinon.configuration import ApplicationConfiguration
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.read_errors import source_problem
from koinon.mcp.connection import McpConnectionService
from koinon.mcp.controllers import McpConnectionController
from koinon.mcp.endpoints import resolve_mcp_configuration
from koinon.mcp.http import McpHttpBoundary
from koinon.mcp.private_reviews import file_upload_preparer, private_review_reader
from koinon.mcp.read_capture import native_read_capture
from koinon.mcp.server import create_mcp_server
from koinon.mcp.settings import McpSettings
from koinon.mcp.transport_identity import session_principal
from koinon.operations.process import ProcessRole, process_configuration
from koinon.organization_branding.dtos import BrandingValues
from koinon.security.configuration import SecurityConfiguration, native_security_defaults
from koinon.security.controllers import AuthController
from koinon.security.settings import OidcSettings
from koinon.web.capabilities import CapabilitiesController, CapabilityRegistry, HealthController
from koinon.web.domain_errors import register_domain_problems
from koinon.web.legacy_security import LegacyMembershipFilter, LegacyOperationPolicies
from koinon.web.projection import register_controller, register_optional_domain, register_product_package


@pyfly_application(name="firefly koinon", version=__version__, scan_packages=["koinon.catalog"])
class KoinonApplication:
    """Compatibility bootstrap for native Data slices."""


def merge_configuration(base: dict, overlay: dict) -> dict:
    result = deepcopy(base)
    for key, value in overlay.items():
        result[key] = (
            merge_configuration(result[key], value)
            if isinstance(result.get(key), dict) and isinstance(value, dict)
            else deepcopy(value)
        )
    return result


def create_application(config: dict, *, role: ProcessRole = "api"):
    from koinon.knowledge.ingestion_profile import resolve_ingestion_profile

    config = process_configuration(resolve_ingestion_profile(config), role=role)
    internal = role in {"claimed", "supervisor"}
    defaults = {
        "koinon": {"knowledge": {"require_connections": True}},
        "pyfly": {
            "session": {"ttl": 28800},
            "cqrs": {"enabled": True},
            "agentic": {"enabled": True},
            "cache": {"enabled": True, "provider": "postgres", "postgres": {"datasource": "primary"}},
            "eda": {"provider": "memory"},
            "aop": {"enabled": True},
            "web": {"actuator": {"enabled": False}, "problem-details": {"enabled": True}},
        },
    }
    if internal:
        values = merge_configuration(defaults, config)
        values = merge_configuration(
            values,
            {
                "koinon": {"mcp": {"enabled": False, "oauth": {"enabled": False}}},
                "pyfly": {
                    "session": {"enabled": False},
                    "security": {"oauth2": {"login": {"enabled": False}}},
                },
            },
        )
    else:
        native_defaults = native_security_defaults(Config(config).bind(OidcSettings))
        values = merge_configuration(merge_configuration(defaults, native_defaults), config)
        mandatory = deepcopy(native_defaults)
        mandatory["pyfly"]["session"].pop("store")
        mandatory["pyfly"]["session"].pop("postgres")
        mandatory["pyfly"]["session"].pop("concurrency")
        values = merge_configuration(values, mandatory)
        values = resolve_mcp_configuration(values)
    if role == "api" and Config(values).get("koinon.mcp.enabled", False):
        values = merge_configuration(
            values,
            {
                "pyfly": {
                    "mcp": {
                        "sessions": {
                            "enabled": True,
                            "store": "sql",
                            "datasource": "primary",
                        }
                    }
                }
            },
        )
    context = ApplicationContext(Config(values))
    if internal:
        from koinon.security.identity import RequestAuthorization

        context.container.register_instance(OidcSettings, context.config.bind(OidcSettings))
        context.register_bean(RequestAuthorization)
    mcp_settings = Config(values).bind(McpSettings)
    context.container.register_instance(McpSettings, mcp_settings)
    registry = CapabilityRegistry()
    context.container.register_instance(CapabilityRegistry, registry)
    context.container.register_instance(LegacyOperationPolicies, LegacyOperationPolicies())
    for package in (
        "koinon.catalog",
        "koinon.bootstrap",
        "koinon.activity",
        "koinon.platform",
        "koinon.jobs",
        "koinon.assistants",
        "koinon.organization_chat",
        "koinon.organization_knowledge",
        "koinon.organization_branding",
        "koinon.organization_people",
        "koinon.corporate_profiles",
        "koinon.profiles",
        "koinon.tokens",
        "koinon.authorized_applications",
        "koinon.mcp_auth",
        "koinon.mcp_applications",
        "koinon.operations",
        "koinon.corporate_identity",
        "koinon.evidence",
        "koinon.exports",
        "koinon.sharing",
        "koinon.storage",
        "koinon.workers",
        "koinon.communications",
    ):
        register_product_package(context, package, controllers=role == "api")
    for cls in (
        ApplicationConfiguration,
        SecurityConfiguration,
        McpConnectionService,
        AuthController,
        HealthController,
        LegacyMembershipFilter,
    ):
        if internal and cls in (SecurityConfiguration, McpConnectionService):
            continue
        if role == "api" or cls not in (AuthController, HealthController, LegacyMembershipFilter):
            context.register_bean(cls)
    from koinon.integrations.content_sources.configuration import (
        register_source_accounts,
        register_source_synchronization,
    )
    from koinon.integrations.content_sources.settings import ContentSourceSettings

    register_source_accounts(context, values, controllers=role == "api")
    if context.get_bean(ContentSourceSettings).synchronization_enabled:
        register_source_synchronization(context, controllers=role == "api")
    from koinon.answers.configuration import register_release_proofs

    register_release_proofs(context, values)
    for cls in (
        ContextController,
        McpConnectionController,
        CatalogController,
        CatalogReadController,
        CatalogHierarchyController,
        MembershipController,
        AuditController,
        JobController,
        CapabilitiesController,
    ):
        if role == "api":
            register_controller(context, cls)
    if (
        Config(values).get("koinon.knowledge.enabled", True)
        and importlib.util.find_spec("koinon.knowledge") is not None
    ):
        register_product_package(context, "koinon.knowledge", controllers=role == "api")
        for cls in list(context.container.registered_types()):
            if (
                role == "api"
                and cls.__module__.startswith("koinon.knowledge")
                and getattr(cls, "__pyfly_stereotype__", "")
                in (
                    "controller",
                    "rest_controller",
                )
            ):
                register_controller(context, cls)
    for cls in list(context.container.registered_types()):
        if (
            role == "api"
            and cls.__module__.startswith(
                (
                    "koinon.assistants",
                    "koinon.organization_chat",
                    "koinon.organization_knowledge",
                    "koinon.organization_branding",
                    "koinon.organization_people",
                    "koinon.corporate_profiles",
                    "koinon.profiles",
                    "koinon.tokens",
                    "koinon.authorized_applications",
                    "koinon.mcp_applications",
                    "koinon.corporate_identity",
                    "koinon.evidence",
                    "koinon.exports",
                    "koinon.sharing",
                    "koinon.communications",
                    "koinon.activity",
                    "koinon.platform",
                )
            )
            and getattr(cls, "__pyfly_stereotype__", "") in ("controller", "rest_controller")
        ):
            register_controller(context, cls)
    legacy_enabled = parse_bool(Config(values).get("koinon.legacy.enabled", False), "koinon.legacy.enabled")
    for package, domain in (("flycanon", "canon"), ("flyquery", "structured")):
        registry.domains[domain] = (
            register_optional_domain(context, package, domain, controllers=legacy_enabled and role == "api")
            if Config(values).get("koinon.knowledge.enabled", True)
            else {
                "installed": importlib.util.find_spec(package) is not None,
                "registered": False,
                "reason": "Knowledge domain is disabled",
            }
        )

    if role != "api":
        return SimpleNamespace(state=SimpleNamespace(context=context, capability_registry=registry))

    @asynccontextmanager
    async def lifespan(app):
        await context.start()
        try:
            async with AsyncExitStack() as stack:
                if mcp_settings.enabled:
                    await stack.enter_async_context(app.state.mcp_transport.lifespan())
                yield
        finally:
            await context.stop()

    app = create_app(
        title="firefly koinon",
        version=__version__,
        context=context,
        lifespan=lifespan,
        docs_enabled=False,
        actuator_enabled=False,
    )
    from koinon.integrations.content_sources.read_requests import private_reader_problem

    for exception in (PyFlyException, ValidationError, JSONDecodeError):
        app.add_exception_handler(
            exception, private_reader_problem if role == "api" else global_exception_handler
        )
    app.add_exception_handler(SourceError, source_problem)
    register_domain_problems(app)
    from koinon.communications.http import install_communications

    install_communications(app, context)
    if mcp_settings.enabled:
        from koinon.mcp.platform_tools import platform_authorization
        from koinon.mcp_auth.http import install_oauth
        from koinon.mcp_auth.service import McpOAuthService

        async def canonical_bearer(raw):
            return await context.get_bean(McpOAuthService).canonical_bearer(raw)

        async def can_request_scopes(raw, scopes):
            return await context.get_bean(McpOAuthService).can_request_scopes(raw, scopes)

        from pyfly.observability.ports import MetricsRecorder

        from koinon.activity.ports import ActivityObservationRecorder

        server = create_mcp_server(
            app,
            mcp_settings,
            canonical_bearer,
            application_context=context,
            platform_authorization=platform_authorization(context),
            installation_branding=BrandingValues.model_validate(Config(values).get("koinon.branding", {})),
            oauth_enabled=Config(values).get("koinon.mcp.oauth.enabled", False),
            can_request_scopes=can_request_scopes,
            activity_recorder=lambda: context.get_bean(ActivityObservationRecorder),
            activity_metrics=lambda: context.get_bean(MetricsRecorder),
            private_review=private_review_reader(context)
            if Config(values).get("koinon.knowledge.enabled", True)
            else None,
            private_file_review=private_review_reader(context, file=True)
            if Config(values).get("koinon.knowledge.enabled", True)
            else None,
            read_capture=native_read_capture(context)
            if Config(values).get("koinon.knowledge.enabled", True)
            else None,
            prepare_file=file_upload_preparer(context)
            if Config(values).get("koinon.knowledge.enabled", True)
            else None,
        )
        from pyfly.mcp import McpSessionStore, McpTransport

        security = mcp_settings.transport_security()
        transport = McpTransport.from_server(
            server.registry,
            session_store=lambda: context.get_bean(McpSessionStore),
            session_principal=lambda request, identity: session_principal(
                request, identity, mcp_settings.public_url
            ),
            allowed_hosts=security.allowed_hosts,
            allowed_origins=security.allowed_origins,
            max_sessions=mcp_settings.max_sessions,
            session_idle_timeout=mcp_settings.session_idle_timeout_seconds,
            max_request_body_size=mcp_settings.max_request_bytes,
        )
        app.router.routes.append(transport.route)
        app.add_middleware(
            McpHttpBoundary,
            settings=mcp_settings,
            activity_recorder=lambda: context.get_bean(ActivityObservationRecorder),
            activity_metrics=lambda: context.get_bean(MetricsRecorder),
        )
        app.state.mcp_server = server
        app.state.mcp_transport = transport
        install_oauth(app, context)
    app.state.context = context
    app.state.capability_registry = registry
    if role == "api":
        from koinon.integrations.content_sources.read_requests import PrivateReaderResponses

        app.add_middleware(PrivateReaderResponses)
    return app
