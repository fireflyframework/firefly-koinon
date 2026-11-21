# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Mounted compatibility reads must not bypass immutable imported-source authority."""

import json
from dataclasses import asdict
from time import time
from types import SimpleNamespace
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from flycanon.core.services.sources.get_source_handler import GetSourceHandler
from flycanon.data import TenantGucCustomizer
from flycanon.models.repositories import SourceRepository
from flycanon.web.controllers.agent.sources_controller import AgentSourcesController
from flycanon.web.controllers.sources_controller import SourcesController
from pyfly.container.scanner import scan_package
from pyfly.context import ApplicationContext
from pyfly.core import Config
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.transaction import infrastructure_unit
from pyfly.security.oauth2.session_security_filter import OAuth2SessionSecurityFilter
from pyfly.session.filter import SessionFilter
from pyfly.session.ports.outbound import SessionStore
from pyfly.web.adapters.starlette.controller import ControllerRegistrar
from pyfly.web.adapters.starlette.filter_chain import WebFilterChainMiddleware
from sqlalchemy import delete, text, update
from starlette.applications import Starlette
from test_connection_lifecycle import lifecycle as lifecycle
from test_folder_sync_execution_postgres import document_pipeline
from test_mapping_policy_service import empty_listing as empty_listing
from test_mapping_review import review as review
from test_source_migration_postgres import process_role_urls
from test_source_migration_postgres import source_database as source_database
from test_sync_publication_service import claimed_source_file as claimed_source_file
from test_sync_publication_service import producer as producer
from test_sync_publication_service import source_files as source_files

from koinon.catalog.entities import CatalogEntry
from koinon.catalog.service import CatalogService
from koinon.integrations.content_sources.configuration import register_source_accounts
from koinon.integrations.content_sources.entities import PersonalSourceConnection
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.provider_ports import ContentSourceFactory
from koinon.integrations.content_sources.read_dtos import ReaderSelectionInput, ReaderSourceSelection
from koinon.integrations.content_sources.read_service import SourceReader
from koinon.integrations.content_sources.reader_selection_service import SourceReaderSelections
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.knowledge.entities import DomainBinding
from koinon.knowledge.legacy_read import LegacyReadAdmission
from koinon.knowledge.repositories import DomainBindingRepository
from koinon.knowledge.service import KnowledgeFacade, KnowledgeSettings
from koinon.security.oidc import ApiBearerFilter, IdentityTokenValidator
from koinon.web.legacy_security import LegacyMembershipFilter, LegacyOperationPolicies
from koinon.web.projection import register_controller

pytestmark = pytest.mark.integration


@pytest.fixture
def deployed_roles(source_database, tmp_path, monkeypatch):
    target, _, _ = source_database
    with process_role_urls(target, tmp_path, monkeypatch) as roles:
        yield roles


@pytest.fixture
async def published_sources(deployed_roles, claimed_source_file, tmp_path):
    current = claimed_source_file
    lease = current.lease
    setup_registry = current.producer.review.context.get_bean(DataSourceRegistry)
    canon = setup_registry.register(
        "canon", deployed_roles["KOINON_CANON_DATABASE_URL"].set(drivername="postgresql+asyncpg")
    )
    setup_registry.add_customizer(TenantGucCustomizer("canon"), datasource="canon")
    port, _, _ = await document_pipeline(current, canon, tmp_path, create_schema=False)
    retained = current.managed_originals()
    port.retained = SimpleNamespace(get=lambda: retained)
    receipt = await port.execute(lease, current.content)
    assert (await port.inspect_committed(lease)).receipt == receipt
    await port.acknowledge(lease, receipt)

    local = await port.facade().domains.ingest_document(
        tenant_id=lease.tenant_id,
        workspace_id=current.native_workspace,
        actor=lease.subject,
        source_catalog_id="local-source",
        content=b"local document",
        filename="Local filename.txt",
    )
    return receipt, local["source_id"]


@pytest.fixture
async def mounted_context(published_sources, claimed_source_file, deployed_roles):
    setup = claimed_source_file.producer.review.context
    primary, canon = (
        deployed_roles[key].set(drivername="postgresql+asyncpg")
        for key in ("KOINON_DATABASE_URL", "KOINON_CANON_DATABASE_URL")
    )
    config = {
        "pyfly": {
            "banner": {"mode": "off"},
            "eda": {"provider": "memory"},
            "data": {
                "relational": {
                    "enabled": True,
                    "ddl-auto": "none",
                    "url": primary.render_as_string(hide_password=False),
                    "datasources": {
                        "canon": {"url": canon.render_as_string(hide_password=False), "ddl-auto": "none"}
                    },
                }
            },
        },
        "koinon": {
            "process": {"role": "api"},
            "content_sources": {**asdict(setup.get_bean(ContentSourceSettings)), "enabled": True},
        },
    }
    context = ApplicationContext(Config(config))
    for cls in (SessionStore, ContentSourceFactory):
        context.container.register_instance(cls, setup.get_bean(cls))
    scan_package("koinon.catalog", context.container)
    register_source_accounts(context, config, controllers=False)
    await context.start()
    try:
        registry = context.get_bean(DataSourceRegistry)
        registry.add_customizer(TenantGucCustomizer("canon"), datasource="canon")
        for datasource, role in (
            (registry.primary, primary.username),
            (registry.get("canon"), canon.username),
        ):
            async with infrastructure_unit(datasource, read_only=True) as session:
                result = await session.execute(
                    text(
                        "SELECT current_user, rolsuper, rolbypassrls "
                        "FROM pg_roles WHERE rolname = current_user"
                    )
                )
                assert result.one() == (role, False, False)
        yield context
    finally:
        await context.stop()


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize(
    "prefix, agent",
    [("/api/v1", False), ("/bff/api/v1", False), ("/api/v1", True), ("/bff/api/v1", True)],
    ids=["api", "browser", "agent-api", "agent-browser"],
)
@pytest.mark.parametrize("case", ["local", "connected", "disconnected", "missing_binding", "local_alias"])
async def test_imported_legacy_source_read_checks_origin_before_native_hydration(
    mounted_context, published_sources, claimed_source_file, case, prefix, agent
):
    imported = case != "local"
    denied = case not in {"local", "connected"}
    current = claimed_source_file
    value, lease = current.producer, current.lease
    receipt, local_id = published_sources
    context = mounted_context
    catalog = context.get_bean(CatalogService)
    registry = context.get_bean(DataSourceRegistry)
    workspace = lease.destination.workspace_id
    selections = context.get_bean(SourceReaderSelections)
    await selections.replace(
        "issuer|alice",
        "tenant",
        ReaderSelectionInput(
            expected_revision=0,
            operation_id=uuid4(),
            connections=[
                ReaderSourceSelection(provider="google_drive", connection_id=value.review.connection.id)
            ]
            if imported
            else [],
        ),
    )
    setup_registry = value.review.context.get_bean(DataSourceRegistry)
    async with infrastructure_unit(setup_registry.primary) as session:
        if case != "connected":
            await session.execute(
                update(PersonalSourceConnection)
                .where(PersonalSourceConnection.id == value.review.connection.id)
                .values(
                    status="disconnected",
                    revision=PersonalSourceConnection.revision + 1,
                    secret_ciphertext=None,
                )
            )
        for identifier, kind, parent in (
            ("local-source", "source", lease.destination.parent_id),
            ("local-asset", "document", "local-source"),
        ):
            session.add(
                CatalogEntry(
                    id=identifier,
                    tenant_id="tenant",
                    kind=kind,
                    name=identifier,
                    workspace_id=workspace,
                    project_id=lease.destination.project_id,
                    parent_id=parent,
                    created_by="issuer|alice",
                )
            )
            await session.flush()
        session.add(
            DomainBinding(
                id="local-binding",
                tenant_id="tenant",
                catalog_id="local-asset",
                workspace_id=workspace,
                domain="canon",
                entity_kind="document",
                native_id=local_id,
                native_workspace_id=current.native_workspace,
                details_json={},
                created_by="issuer|alice",
            )
        )
    reader = context.get_bean(SourceReader)
    facade = KnowledgeFacade(
        catalog,
        DomainBindingRepository(),
        None,
        KnowledgeSettings(),
        source_reader=SimpleNamespace(get=lambda: reader),
    )
    if denied:
        with pytest.raises(SourceError):
            await facade.authorize_source_entries("issuer|alice", "tenant", (lease.asset_id,))
    else:
        await facade.authorize_source_entries(
            "issuer|alice", "tenant", (lease.asset_id if imported else "local-asset",)
        )
    if case in {"missing_binding", "local_alias"}:
        async with infrastructure_unit(setup_registry.primary) as session:
            await session.execute(
                delete(DomainBinding).where(DomainBinding.catalog_id.in_((lease.source_id, lease.asset_id)))
            )
    if case == "local_alias":
        async with infrastructure_unit(setup_registry.primary) as session:
            await session.execute(
                update(DomainBinding)
                .where(DomainBinding.id == "local-binding")
                .values(native_id=receipt.native_source_id)
            )
    policies = LegacyOperationPolicies()
    LegacyReadAdmission(facade, registry, policies, SimpleNamespace(domains={"canon": {"registered": True}}))
    native = GetSourceHandler(SourceRepository(registry.get("canon").sessionmaker))
    route = "/canon/agent/sources" if agent else "/canon/sources"
    controller_type = AgentSourcesController if agent else SourcesController
    requested_id = receipt.native_source_id if imported else local_id
    native_requests: list[str] = []

    async def read(query):
        native_requests.append(query.source_id)
        return await native.do_handle(query)

    query_bus = SimpleNamespace(query=read)
    http_context = ApplicationContext(Config({}))
    for projected in register_controller(http_context, controller_type, "canon"):
        controller = (
            projected(None, None, query_bus, None, None) if agent else projected(None, query_bus, None, None)
        )
        http_context.container.register_instance(projected, controller)
    app = Starlette(routes=ControllerRegistrar().collect_routes(http_context))
    membership = LegacyMembershipFilter(catalog, policies)
    signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(signing_key.public_key()))
    public_key.update(kid="qualification", alg="RS256", use="sig")
    validator = IdentityTokenValidator(
        "https://identity.example.test/jwks",
        issuer="issuer",
        audiences=["koinon-api"],
        jwks_fetcher=lambda uri, **limits: json.dumps({"keys": [public_key]}).encode(),
    )
    token = jwt.encode(
        {"iss": "issuer", "sub": "alice", "aud": "koinon-api", "exp": int(time()) + 300},
        signing_key,
        algorithm="RS256",
        headers={"kid": "qualification"},
    )
    if prefix == "/api/v1":
        headers = {"Authorization": "Bearer " + token}
        filters = [ApiBearerFilter(validator), membership]
    else:
        store = context.get_bean(SessionStore)
        session_id = uuid4().hex
        await store.save(session_id, {"SECURITY_CONTEXT": validator.to_security_context(token)}, 60)
        headers = {"Cookie": "PYFLY_SESSION=" + session_id}
        filters = [SessionFilter(store), OAuth2SessionSecurityFilter(), membership]
    app.add_middleware(WebFilterChainMiddleware, filters=filters)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            prefix + route + "/" + requested_id,
            headers={
                **headers,
                "X-Tenant-ID": "tenant",
                "X-Workspace-ID": workspace,
                "X-Correlation-ID": "legacy-proof",
            },
        )
    if denied:
        assert response.status_code in (403, 503), response.text
        assert native_requests == []
    else:
        assert response.status_code == 200, response.text
        filename = lease.filename if imported else "Local filename.txt"
        assert response.json()["status"] == "ingested"
        assert response.json()["filename"] == filename
        assert native_requests == [requested_id]
