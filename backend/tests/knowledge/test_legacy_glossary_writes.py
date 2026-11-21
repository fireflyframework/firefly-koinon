# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request
from test_facade import context as context
from test_facade import upload
from test_legacy_read import admission

from koinon.knowledge.glossary_writes import GLOSSARY_WRITES, LegacyGlossaryWriteAdmission
from koinon.web.legacy_security import LegacyOperationPolicies
from tests.integrations.content_sources.test_source_migration_postgres import process_role_urls
from tests.integrations.content_sources.test_source_migration_postgres import (
    source_database as source_database,
)


def request(method="POST", payload=None, revision=None):
    body = json.dumps(payload or {}).encode()
    receive = AsyncMock(return_value={"type": "http.request", "body": body, "more_body": False})
    headers = [] if revision is None else [(b"if-match", revision.encode())]
    value = Request(
        {"type": "http", "method": method, "path": "/", "headers": headers, "query_string": b"", "state": {}},
        receive,
    )
    return value, receive


async def prepared(context):
    facade, _, _, tree, _ = context
    await upload(context, "dataset")
    reader, _ = admission(facade)
    policies = LegacyOperationPolicies()
    guard = LegacyGlossaryWriteAdmission(
        reader, policies, SimpleNamespace(domains={"structured": {"registered": True}})
    )
    facade.source_reader = SimpleNamespace(
        get=lambda: SimpleNamespace(entries=AsyncMock(return_value=object()))
    )
    guard._term = AsyncMock(
        return_value={
            "tenant_id": "north",
            "workspace_id": "native-workspace",
            "updated_at": datetime(2026, 10, 27, tzinfo=UTC),
            "source_provenance_id": "manual-receipt",
            "related_columns_json": [],
            "related_metrics_json": [],
        }
    )
    return guard, policies, facade, tree


async def test_reference_free_create_uses_workspace_source_authority(context):
    facade, _, _, tree, _ = context
    await upload(context, "dataset")
    workspace = tree["workspace"].id
    operation = object()
    checked = []

    class Reader:
        async def entries(self, actor, tenant, identifiers):
            checked.append((actor, tenant, tuple(identifiers)))
            return operation

    facade.source_reader = SimpleNamespace(get=Reader)
    read, policies = admission(facade)
    LegacyGlossaryWriteAdmission(
        read, policies, SimpleNamespace(domains={"structured": {"registered": True}})
    )
    policy, parameters = policies.resolve("POST", "/api/v1/structured/glossary")
    incoming, _ = request(payload={"term": "Revenue", "definition": "Sales"})
    await policy.verifier(incoming, SimpleNamespace(subject="issuer|admin"), "north", workspace, parameters)
    assert checked == [("issuer|admin", "north", (workspace,))]
    assert incoming.state.verified_native_workspace_id == "native-workspace"
    assert incoming.state.legacy_source_read_operation is operation


async def test_exact_six_writes_are_registered_and_agent_scopes_never_wildcard(context):
    _, policies, _, _ = await prepared(context)
    assert len(policies.operations) == len(GLOSSARY_WRITES) == 6
    assert policies.resolve("POST", "/api/v1/structured/glossary")
    policy, _ = policies.resolve("PUT", "/api/v1/structured/agent/glossary/id")
    assert policy.agent_scopes == ("flyquery.semantic:author",)
    assert policies.resolve("POST", "/api/v1/structured/semantic/metrics") is None


async def test_readonly_membership_denies_before_body_or_native_lookup(context):
    from koinon.catalog.errors import AccessDenied

    guard, _, _, tree = await prepared(context)
    value, receive = request(payload={"term": "Revenue", "definition": "Sales"})
    with pytest.raises(AccessDenied):
        await guard.verify(value, SimpleNamespace(subject="issuer|reader"), "north", tree["workspace"].id, {})
    receive.assert_not_awaited()
    guard._term.assert_not_awaited()


async def test_body_is_bounded_and_cached_for_native_parser_and_scope_fields_are_rejected(context):
    from flyquery.core.services.glossary.errors import GlossaryPayloadInvalid
    from pyfly.kernel import PayloadTooLargeException

    guard, _, _, tree = await prepared(context)
    actor = SimpleNamespace(subject="issuer|admin")
    value, _ = request(payload={"term": "Revenue", "definition": "Sales"})
    await guard.verify(value, actor, "north", tree["workspace"].id, {})
    assert json.loads(value.scope["pyfly.request_body"])["term"] == "Revenue"
    for payload, exception in [
        ({"term": "Revenue", "definition": "Sales", "tenant_id": "foreign"}, GlossaryPayloadInvalid),
        ({"term": "Revenue", "definition": "x" * 70000}, PayloadTooLargeException),
    ]:
        value, _ = request(payload=payload)
        with pytest.raises(exception):
            await guard.verify(value, actor, "north", tree["workspace"].id, {})


async def test_mutation_requires_exact_current_revision_before_native_call(context):
    from flyquery.core.services.glossary.errors import GlossaryRevisionConflict, GlossaryRevisionRequired

    guard, _, _, tree = await prepared(context)
    actor = SimpleNamespace(subject="issuer|admin")
    for revision, exception in [
        (None, GlossaryRevisionRequired),
        ('"2020-01-01T00:00:00Z"', GlossaryRevisionConflict),
    ]:
        value, _ = request("PUT", {"definition": "Updated"}, revision)
        with pytest.raises(exception):
            await guard.verify(value, actor, "north", tree["workspace"].id, {"term_id": "term"})


async def test_source_backed_references_require_complete_ownership(context):
    from koinon.catalog.errors import AccessDenied

    guard, _, _, tree = await prepared(context)
    value, _ = request(
        payload={"term": "Revenue", "definition": "Sales", "related_columns": ["foreign.column"]}
    )
    with pytest.raises(AccessDenied):
        await guard.verify(value, SimpleNamespace(subject="issuer|admin"), "north", tree["workspace"].id, {})


async def test_exact_asset_token_denies_workspace_glossary_before_body_or_native_calls(context):
    from koinon.catalog.errors import AccessDenied

    guard, _, facade, tree = await prepared(context)
    facade.catalog.restriction = SimpleNamespace(
        grant=AsyncMock(
            return_value=SimpleNamespace(
                tenant_id="north",
                workspace_ids=[tree["workspace"].id],
                asset_ids=["selected-asset"],
                scopes=["catalog:write", "catalog:read"],
            )
        ),
        resource=AsyncMock(),
    )
    value, receive = request(payload={"term": "Revenue", "definition": "Sales"})
    with pytest.raises(AccessDenied, match="exact-asset"):
        await guard.verify(value, SimpleNamespace(subject="issuer|admin"), "north", tree["workspace"].id, {})
    receive.assert_not_awaited()
    guard._term.assert_not_awaited()


async def test_archived_workspace_denies_even_valid_current_term_before_native_calls(context):
    from koinon.catalog.errors import AccessDenied

    guard, _, facade, tree = await prepared(context)
    await facade.catalog.archive("issuer|admin", "north", tree["workspace"].id)
    value, receive = request("PUT", {"definition": "Updated"}, "2026-10-27T00:00:00Z")
    with pytest.raises(AccessDenied, match="archived"):
        await guard.verify(
            value, SimpleNamespace(subject="issuer|admin"), "north", tree["workspace"].id, {"term_id": "term"}
        )
    receive.assert_not_awaited()
    guard._term.assert_not_awaited()


@pytest.fixture
async def glossary_database(source_database, tmp_path, monkeypatch):
    from uuid import uuid4

    from flyquery.data import TenantGucCustomizer
    from flyquery.models.entities import Workspace
    from pyfly.context import ApplicationContext
    from pyfly.core import Config
    from pyfly.data.relational.datasource_registry import DataSourceRegistry

    from koinon.catalog.entities import CatalogEntry, Membership
    from koinon.knowledge.entities import DomainBinding
    from tests.web.http_fixtures import ISSUER

    target, _, engine = source_database
    with process_role_urls(target, tmp_path, monkeypatch) as urls:
        workspaces = []
        with engine.begin() as owner:
            owner.execute(
                Membership.__table__.insert(),
                {"id": "author", "subject": f"{ISSUER}|author", "tenant_id": "retained", "role": "admin"},
            )
            for name in ("Finance", "Operations"):
                workspace, native_id = str(uuid4()), uuid4()
                owner.execute(
                    CatalogEntry.__table__.insert(),
                    dict(
                        id=workspace,
                        tenant_id="retained",
                        workspace_id=workspace,
                        kind="workspace",
                        name=name,
                        created_by=f"{ISSUER}|author",
                    ),
                )
                owner.execute(
                    Workspace.__table__.insert(),
                    dict(id=native_id, tenant_id="retained", slug=name.lower(), name=name),
                )
                owner.execute(
                    DomainBinding.__table__.insert(),
                    dict(
                        id=str(uuid4()),
                        tenant_id="retained",
                        workspace_id=workspace,
                        catalog_id=workspace,
                        domain="structured",
                        entity_kind="workspace",
                        native_id=str(native_id),
                        native_workspace_id=str(native_id),
                        created_by=f"{ISSUER}|author",
                    ),
                )
                workspaces.append((workspace, native_id))

        primary = urls["KOINON_DATABASE_URL"].set(drivername="postgresql+asyncpg")
        structured = urls["KOINON_STRUCTURED_DATABASE_URL"].set(drivername="postgresql+asyncpg")
        relational = {
            "enabled": True,
            "ddl-auto": "none",
            "url": primary.render_as_string(hide_password=False),
            "datasources": {
                "structured": {"url": structured.render_as_string(hide_password=False), "ddl-auto": "none"}
            },
        }
        context = ApplicationContext(Config({"pyfly": {"data": {"relational": relational}}}))
        await context.start()
        try:
            registry = context.get_bean(DataSourceRegistry)
            registry.add_customizer(TenantGucCustomizer("structured"), datasource="structured")
            yield registry, workspaces, (primary.username, structured.username)
        finally:
            await context.stop()


@pytest.mark.integration
async def test_authored_glossary_lifecycles_keep_the_original_receipt(glossary_database):
    import httpx
    import jwt
    from flyquery.core.services.glossary.glossary_repository import GlossaryRepository
    from flyquery.core.services.glossary.glossary_service import GlossaryService
    from flyquery.data import workspace_scope
    from flyquery.interfaces.glossary import GlossaryTermRead
    from flyquery.web.controllers.agent.glossary_controller import AgentGlossaryController
    from flyquery.web.controllers.glossary_controller import GlossaryController
    from pyfly.context import ApplicationContext
    from pyfly.core import Config
    from pyfly.data.transaction import infrastructure_unit
    from pyfly.web.adapters.starlette.controller import ControllerRegistrar
    from pyfly.web.adapters.starlette.filter_chain import WebFilterChainMiddleware
    from pyfly.web.adapters.starlette.filters.transaction_id_filter import TransactionIdFilter
    from sqlalchemy import text
    from starlette.applications import Starlette

    from koinon.catalog.repositories import (
        AuditRepository,
        CatalogRepository,
        MembershipRepository,
        TenantRepository,
    )
    from koinon.catalog.service import CatalogService
    from koinon.integrations.content_sources.read_authority import SourceReadAuthority
    from koinon.integrations.content_sources.read_repository import SourceReadRepository
    from koinon.integrations.content_sources.read_service import SourceReader
    from koinon.integrations.content_sources.reader_selection_repository import (
        SourceReaderSelectionRepository,
    )
    from koinon.integrations.content_sources.reader_selection_service import SourceReaderSelections
    from koinon.knowledge.legacy_read import LegacyReadAdmission
    from koinon.knowledge.repositories import DomainBindingRepository
    from koinon.knowledge.service import KnowledgeFacade, KnowledgeSettings
    from koinon.security.oidc import ApiBearerFilter, IdentityTokenValidator
    from koinon.web.legacy_security import LegacyMembershipFilter
    from koinon.web.projection import register_controller
    from tests.web.http_fixtures import ISSUER, KEY, bearer

    registry, workspaces, roles = glossary_database
    (workspace, native_workspace), (other, other_native) = workspaces
    assert roles[0] != roles[1]
    source = registry.get("structured")
    for datasource, expected in zip((registry.primary, source), roles, strict=True):
        async with infrastructure_unit(datasource, read_only=True) as session:
            privileges = await session.execute(
                text("SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
            )
            assert privileges.one() == (expected, False, False)
    members = MembershipRepository()
    catalog = CatalogService(TenantRepository(), members, CatalogRepository(), AuditRepository())
    records = SourceReadRepository()
    reader = SourceReader(
        SourceReadAuthority(records, None, catalog),
        SourceReaderSelections(SourceReaderSelectionRepository(), catalog),
        records,
    )
    facade = KnowledgeFacade(
        catalog,
        DomainBindingRepository(),
        None,
        KnowledgeSettings(),
        source_reader=SimpleNamespace(get=lambda: reader),
    )
    policies = LegacyOperationPolicies()
    capabilities = SimpleNamespace(domains={"structured": {"registered": True}})
    admission = LegacyReadAdmission(facade, registry, policies, capabilities)
    LegacyGlossaryWriteAdmission(admission, policies, capabilities)
    filter_ = LegacyMembershipFilter(catalog, policies)
    service = GlossaryService(GlossaryRepository(source.sessionmaker))

    http = ApplicationContext(Config({}))
    for cls in (GlossaryController, AgentGlossaryController):
        for projected in register_controller(http, cls, "structured"):
            controller = projected(service, None) if cls is AgentGlossaryController else projected(service)
            http.container.register_instance(projected, controller)
    app = Starlette(routes=ControllerRegistrar().collect_routes(http))
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
    jwk.update(kid="local-key", alg="RS256", use="sig")
    validator = IdentityTokenValidator(
        ISSUER + "/jwks",
        issuer=ISSUER,
        audiences=["koinon-api"],
        jwks_fetcher=lambda uri, **limits: json.dumps({"keys": [jwk]}).encode(),
    )
    app.add_middleware(
        WebFilterChainMiddleware, filters=[TransactionIdFilter(), ApiBearerFilter(validator), filter_]
    )

    async def mutate(base, selected_workspace, method, payload, term=None):
        path = base if term is None else f"{base}/{term.id}"
        headers = {**bearer("author"), "X-Tenant-ID": "retained", "X-Workspace-ID": selected_workspace}
        if term is not None:
            headers["If-Match"] = term.updated_at.isoformat()
        response = await client.request(
            method, path, headers=headers, json=payload if method != "DELETE" else None
        )
        assert response.status_code == {"POST": 201, "PUT": 200, "DELETE": 204}[method], response.text
        return response if method == "DELETE" else GlossaryTermRead.model_validate(response.json())

    async def provenance(term, native_workspace):
        with workspace_scope("retained", native_workspace):
            async with infrastructure_unit(source, read_only=True) as connection:
                return (
                    await connection.execute(
                        text("""
                            SELECT p.id, p.manifest_json FROM flyquery_metadata_provenance p
                            JOIN flyquery_glossary_terms t ON t.source_provenance_id = p.id
                            WHERE t.id = :term AND t.tenant_id = :tenant AND t.workspace_id = :workspace
                        """),
                        {"term": term.id, "tenant": "retained", "workspace": native_workspace},
                    )
                ).one()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for cls, prefix in ((GlossaryController, ""), (AgentGlossaryController, "/agent")):
            base = "/api/v1/structured" + prefix + "/glossary"
            payload = {"term": cls.__name__, "definition": "Initial"}
            forbidden = await client.post(
                base,
                headers={**bearer("observer"), "X-Tenant-ID": "retained", "X-Workspace-ID": workspace},
                json=payload,
            )
            assert forbidden.status_code == 403, forbidden.text
            isolated = await mutate(base, other, "POST", payload)
            isolated_origin = await provenance(isolated, other_native)
            term = await mutate(base, workspace, "POST", payload)
            root = await provenance(term, native_workspace)
            assert root.manifest_json["provenance_ids"] == []
            assert isolated.id != term.id
            for definition in ("Updated", "Revised"):
                term = await mutate(base, workspace, "PUT", {"definition": definition}, term)
                assert term.definition == definition
                current = await provenance(term, native_workspace)
                assert current.id != root.id
                assert current.manifest_json["provenance_ids"] == [str(root.id)]
            response = await mutate(base, workspace, "DELETE", {}, term)
            assert response.status_code == 204
            with workspace_scope("retained", native_workspace):
                assert await service.get(term.id) is None
            assert await provenance(isolated, other_native) == isolated_origin
            with workspace_scope("retained", other_native):
                assert (await service.get(isolated.id))["definition"] == "Initial"
