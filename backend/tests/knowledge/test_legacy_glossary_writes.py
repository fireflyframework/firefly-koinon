# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
import json
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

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

NATIVE_WORKSPACE = "00000000-0000-0000-0000-000000000001"


def request(method="POST", payload=None, revision=None):
    body = json.dumps(payload or {}).encode()
    receive = AsyncMock(return_value={"type": "http.request", "body": body, "more_body": False})
    headers = [] if revision is None else [(b"if-match", revision.encode())]
    headers.append((b"idempotency-key", str(uuid4()).encode()))
    value = Request(
        {"type": "http", "method": method, "path": "/", "headers": headers, "query_string": b"", "state": {}},
        receive,
    )
    return value, receive


async def prepared(context):
    facade, _, _, tree, _ = context
    context[2].ensure_workspace.return_value = NATIVE_WORKSPACE
    await upload(context, "dataset")
    reader, _ = admission(facade)
    policies = LegacyOperationPolicies()
    guard = LegacyGlossaryWriteAdmission(
        reader, policies, SimpleNamespace(domains={"structured": {"registered": True}})
    )
    guard._operation = AsyncMock(return_value=None)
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
    context[2].ensure_workspace.return_value = NATIVE_WORKSPACE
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
    guard = LegacyGlossaryWriteAdmission(
        read, policies, SimpleNamespace(domains={"structured": {"registered": True}})
    )
    guard._operation = AsyncMock(return_value=None)
    policy, parameters = policies.resolve("POST", "/api/v1/structured/glossary")
    incoming, _ = request(payload={"term": "Revenue", "definition": "Sales"})
    await policy.verifier(incoming, SimpleNamespace(subject="issuer|admin"), "north", workspace, parameters)
    assert checked == [("issuer|admin", "north", (workspace,))]
    assert incoming.state.verified_native_workspace_id == NATIVE_WORKSPACE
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
            await guard.verify(value, actor, "north", tree["workspace"].id, {"term_id": str(uuid4())})


async def test_caller_cannot_supply_provenance_authority(context):
    from flyquery.core.services.glossary.errors import GlossaryPayloadInvalid

    guard, _, _, tree = await prepared(context)
    value, _ = request(
        payload={"term": "Revenue", "definition": "Sales", "source_provenance_id": str(uuid4())}
    )
    with pytest.raises(GlossaryPayloadInvalid):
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


@pytest.fixture
async def glossary_column(glossary_database, source_database):
    from uuid import uuid4

    from flyquery.data import workspace_scope
    from flyquery.models.entities import Dataset, SchemaObject, SchemaSnapshot, Table
    from pyfly.data.transaction import infrastructure_unit

    from koinon.catalog.entities import CatalogEntry
    from koinon.knowledge.entities import DomainBinding
    from tests.web.http_fixtures import ISSUER

    registry, workspaces, _ = glossary_database
    (catalog_workspace, workspace), _ = workspaces
    dataset, table, snapshot, column = (uuid4() for _ in range(4))
    source = registry.get("structured")
    with workspace_scope("retained", workspace):
        async with infrastructure_unit(source) as session:
            await session.execute(
                Dataset.__table__.insert(),
                dict(id=dataset, tenant_id="retained", workspace_id=workspace, name="Revenue"),
            )
            await session.execute(
                Table.__table__.insert(),
                dict(
                    id=table,
                    tenant_id="retained",
                    workspace_id=workspace,
                    dataset_id=dataset,
                    name="sales",
                    qualified_name="sales",
                    current_snapshot_id=snapshot,
                ),
            )
            await session.execute(
                SchemaSnapshot.__table__.insert(),
                dict(
                    id=snapshot,
                    tenant_id="retained",
                    workspace_id=workspace,
                    dataset_id=dataset,
                    table_id=table,
                    snapshot_hash="a" * 64,
                    n_columns=1,
                    status="READY",
                    triggered_by="USER",
                    created_by="author",
                ),
            )
            await session.execute(
                SchemaObject.__table__.insert(),
                dict(
                    id=column,
                    tenant_id="retained",
                    workspace_id=workspace,
                    table_id=table,
                    snapshot_id=snapshot,
                    kind="COLUMN",
                    qualified_name="sales.amount",
                    source_hash="a" * 64,
                    description="Protected description must not enter identity resolution",
                ),
            )
    project, collection, catalog_source, asset = (str(uuid4()) for _ in range(4))
    with source_database[2].begin() as owner:
        for identity, kind, parent in (
            (project, "project", catalog_workspace),
            (collection, "collection", project),
            (catalog_source, "source", collection),
            (asset, "dataset", catalog_source),
        ):
            owner.execute(
                CatalogEntry.__table__.insert(),
                dict(
                    id=identity,
                    tenant_id="retained",
                    workspace_id=catalog_workspace,
                    project_id=project,
                    parent_id=parent,
                    kind=kind,
                    name=identity,
                    created_by=f"{ISSUER}|author",
                ),
            )
        owner.execute(
            DomainBinding.__table__.insert(),
            dict(
                id=str(uuid4()),
                tenant_id="retained",
                workspace_id=catalog_workspace,
                catalog_id=asset,
                domain="structured",
                entity_kind="dataset",
                native_id=str(dataset),
                native_workspace_id=str(workspace),
                created_by=f"{ISSUER}|author",
            ),
        )
    return SimpleNamespace(
        dataset=dataset,
        table=table,
        snapshot=snapshot,
        column=column,
        workspace=workspace,
        catalog_asset=asset,
    )


@pytest.mark.integration
async def test_glossary_inputs_resolve_exact_current_column_identity_without_text(
    glossary_database,
    glossary_column,
):
    from flyquery.data import workspace_scope
    from flyquery.models.entities import Table
    from pyfly.data.transaction import infrastructure_unit

    from koinon.catalog.errors import AccessDenied
    from koinon.knowledge.metadata_authoring import StructuredMetadataInputs

    registry, workspaces, _ = glossary_database
    (_, workspace), (_, other) = workspaces
    dataset, table, snapshot, column = (
        getattr(glossary_column, field) for field in ("dataset", "table", "snapshot", "column")
    )
    source = registry.get("structured")
    resolver = StructuredMetadataInputs(registry, "retained", str(workspace), "author")
    manifest = await resolver.glossary(("sales.amount",), ())
    assert manifest.document()["tables"] == [
        {
            "dataset_id": str(dataset),
            "table_id": str(table),
            "snapshot_id": str(snapshot),
        }
    ]
    assert "Protected description" not in repr(manifest)
    assert await resolver.glossary((str(column),), ()) == manifest
    for foreign in (
        StructuredMetadataInputs(registry, "retained", str(other), "author"),
        StructuredMetadataInputs(registry, "unknown", str(workspace), "author"),
    ):
        with pytest.raises(AccessDenied):
            await foreign.glossary(("sales.amount",), ())
    with workspace_scope("retained", workspace):
        async with infrastructure_unit(source) as session:
            await session.execute(Table.__table__.update().where(Table.id == table).values(is_active=False))
    with pytest.raises(AccessDenied):
        await resolver.glossary(("sales.amount",), ())


@pytest.mark.integration
@pytest.mark.parametrize("complete", [True, False])
async def test_native_metadata_publication_group_commits_all_members_or_none(glossary_database, complete):
    from contextlib import nullcontext

    from flyquery.core.services.metadata_provenance import (
        MetadataAuthoring,
        MetadataManifest,
        MetadataMutation,
        issue_metadata,
        lookup_metadata_operation,
    )
    from flyquery.data import workspace_scope
    from pyfly.data.transaction import infrastructure_unit
    from pyfly.kernel.exceptions import DataIntegrityException
    from sqlalchemy import text

    registry, workspaces, _ = glossary_database
    (_, workspace), _ = workspaces
    source = registry.get("structured")
    descriptor = MetadataAuthoring(
        "retained",
        workspace,
        "author",
        "manual",
        uuid4(),
        tuple(
            MetadataMutation("glossary", "create", None, None, None, {"term": term, "definition": term})
            for term in ("Sales", "Revenue")
        ),
        MetadataManifest(),
    )
    with workspace_scope("retained", workspace):
        # The native deferred guard must reject a missing effect at transaction commit.
        with nullcontext() if complete else pytest.raises(DataIntegrityException) as rejected:
            async with infrastructure_unit(source) as session:
                for ordinal, member in enumerate(descriptor.members):
                    values = member.document()["changes"]
                    await session.execute(
                        text("""
                        INSERT INTO flyquery_glossary_terms(id,tenant_id,workspace_id,term,definition)
                        VALUES(:id,'retained',:workspace,:term,:definition)
                    """),
                        {"id": descriptor.entity_id(ordinal), "workspace": workspace, **values},
                    )
                    if complete or ordinal == 0:
                        receipt = await issue_metadata(session, descriptor, ordinal, {})
                        await session.execute(
                            text("""
                            UPDATE flyquery_glossary_terms SET source_provenance_id=:receipt WHERE id=:id
                        """),
                            {"id": descriptor.entity_id(ordinal), "receipt": receipt},
                        )
        if not complete:
            cause = rejected.value
            while cause.__cause__ is not None:
                cause = cause.__cause__
            assert "group must commit completely" in str(cause)
        async with infrastructure_unit(source, read_only=True) as session:
            assert (
                await session.execute(text("SELECT count(*) FROM flyquery_glossary_terms"))
            ).scalar_one() == (2 if complete else 0)
            recovered = await lookup_metadata_operation(
                session,
                "retained",
                workspace,
                "author",
                "manual",
                descriptor.operation,
                [member.command() for member in descriptor.members],
            )
            assert (recovered.request_document() if recovered else None) == (
                descriptor.request_document() if complete else None
            )


@pytest.mark.integration
@pytest.mark.parametrize("recovery", ["create", "update", "noop"])
async def test_glossary_command_recovers_original_result_after_later_edit(glossary_database, recovery):
    from flyquery.core.services.glossary.authored import GlossaryWriteScope
    from flyquery.core.services.glossary.glossary_repository import GlossaryRepository
    from flyquery.core.services.metadata_provenance import (
        MetadataAuthoring,
        MetadataManifest,
        MetadataMutation,
    )
    from flyquery.data import workspace_scope
    from pyfly.data.transaction import infrastructure_unit
    from sqlalchemy import text

    registry, workspaces, _ = glossary_database
    (_, workspace), _ = workspaces
    source = registry.get("structured")
    repository = GlossaryRepository(source.sessionmaker)
    fields = {
        "term": "Revenue",
        "definition": "Original definition",
        "synonyms_json": [],
        "tags_json": [],
        "related_columns_json": [],
        "related_metrics_json": [],
    }

    def scoped(member, manifest):
        descriptor = MetadataAuthoring(
            "retained", workspace, "author", "manual", uuid4(), (member,), manifest
        )
        return GlossaryWriteScope("retained", str(workspace), "author", member.prior_provenance, descriptor)

    async def update_scope(previous, changes):
        async with infrastructure_unit(source, read_only=True) as session:
            row = (
                await session.execute(
                    text("""
                        SELECT p.id,p.manifest_json FROM flyquery_metadata_provenance p
                        JOIN flyquery_glossary_terms t ON t.source_provenance_id=p.id
                        WHERE t.id=:id
                    """),
                    {"id": previous["id"]},
                )
            ).one()
        return scoped(
            MetadataMutation(
                "glossary",
                "update",
                previous["id"],
                row.id,
                previous["updated_at"].isoformat(),
                changes,
            ),
            MetadataManifest.combine(parents=((row.id, MetadataManifest.parse(row.manifest_json)),)),
        )

    with workspace_scope("retained", workspace):
        creation = scoped(
            MetadataMutation("glossary", "create", None, None, None, fields), MetadataManifest()
        )
        original = await repository.create(
            tenant_id="retained", workspace_id=workspace, authoring=creation, **fields
        )
        first_changes = {"definition": "Original definition" if recovery == "noop" else "First edit"}
        first_scope = await update_scope(original, first_changes)
        first = await repository.update(
            original["id"], expected_updated_at=original["updated_at"], authoring=first_scope, **first_changes
        )
        if recovery == "noop":
            assert first == original
            async with infrastructure_unit(source, read_only=True) as session:
                assert (
                    await session.execute(text("SELECT count(*) FROM flyquery_metadata_provenance"))
                ).scalar_one() == 1
        later_changes = {"definition": "Later edit"}
        later_scope = await update_scope(first, later_changes)
        later = await repository.update(
            first["id"], expected_updated_at=first["updated_at"], authoring=later_scope, **later_changes
        )
        if recovery == "create":
            recovered = await repository.create(
                tenant_id="retained", workspace_id=workspace, authoring=creation, **fields
            )
            assert recovered == original
        else:
            recovered = await repository.update(
                original["id"],
                expected_updated_at=original["updated_at"],
                authoring=first_scope,
                **first_changes,
            )
            assert recovered == first
        assert await repository.get(original["id"]) == later


@pytest.fixture
async def glossary_constant_metric(glossary_database, glossary_column):
    from flyquery.core.services.metadata_provenance import (
        MetadataAuthoring,
        MetadataManifest,
        MetadataMutation,
    )
    from flyquery.core.services.semantic.authored import SemanticWriteScope, publish_authored
    from flyquery.data import workspace_scope

    registry, workspaces, _ = glossary_database
    _, workspace = workspaces[0]
    fields = {
        "dataset_id": glossary_column.dataset,
        "name": "fixed_value",
        "metric_type": "SIMPLE",
        "definition_yaml": "metric:\n  name: fixed_value\n  type: simple\n"
        "  type_params:\n    measure:\n      name: fixed_value\n      agg: sum\n      expr: '1'\n",
        "compiled_sql_template": "SELECT 1 AS fixed_value",
    }
    descriptor = MetadataAuthoring(
        "retained",
        workspace,
        "author",
        "manual",
        uuid4(),
        (MetadataMutation("metric", "create", None, None, None, {"name": "fixed_value"}),),
        MetadataManifest(),
    )
    with workspace_scope("retained", workspace):
        row = await publish_authored(
            registry.get("structured").sessionmaker, SemanticWriteScope(descriptor), fields
        )
    return SimpleNamespace(id=row["id"], receipt=descriptor.provenance_id(0))


@asynccontextmanager
async def glossary_clients(app, validator, membership, route_prefix, workspace):
    from urllib.parse import unquote

    import httpx
    from pyfly.security.oauth2.session_security_filter import OAuth2SessionSecurityFilter
    from pyfly.session.adapters.memory import InMemorySessionStore
    from pyfly.session.filter import SessionFilter
    from pyfly.web.adapters.starlette.filter_chain import WebFilterChainMiddleware
    from pyfly.web.adapters.starlette.filters.csrf_filter import CsrfFilter
    from pyfly.web.adapters.starlette.filters.transaction_id_filter import TransactionIdFilter

    from koinon.security.oidc import ApiBearerFilter
    from tests.web.http_fixtures import bearer

    session_store = InMemorySessionStore() if route_prefix.startswith("/bff/") else None
    security = (
        [SessionFilter(session_store), OAuth2SessionSecurityFilter(), CsrfFilter()]
        if session_store is not None
        else [ApiBearerFilter(validator)]
    )
    app.add_middleware(WebFilterChainMiddleware, filters=[TransactionIdFilter(), *security, membership])
    async with AsyncExitStack() as stack:
        clients = {}
        for subject in ("author", "observer"):
            client = await stack.enter_async_context(
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://koinon.test")
            )
            identity = bearer(subject)
            if session_store is None:
                client.headers.update(identity)
            else:
                session_id = uuid4().hex
                token = identity["Authorization"].removeprefix("Bearer ")
                await session_store.save(
                    session_id, {"SECURITY_CONTEXT": validator.to_security_context(token)}, 600
                )
                client.cookies.set("PYFLY_SESSION", session_id, domain="koinon.test", path="/")
                await client.get(
                    route_prefix + "/glossary",
                    headers={"X-Tenant-ID": "retained", "X-Workspace-ID": workspace},
                )
                client.headers["X-XSRF-TOKEN"] = unquote(client.cookies["XSRF-TOKEN"])
            clients[subject] = client
        yield clients["author"], clients["observer"]


@pytest.mark.integration
@pytest.mark.parametrize(
    "route_prefix", ["/api/v1/structured", "/bff/api/v1/structured"], ids=["bearer", "session"]
)
@pytest.mark.parametrize("reference_kind", [None, "column", "metric"])
async def test_authored_glossary_lifecycles_keep_the_original_receipt(
    glossary_database,
    glossary_column,
    glossary_constant_metric,
    source_database,
    reference_kind,
    route_prefix,
):
    import asyncio
    from uuid import uuid4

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
    from koinon.security.oidc import IdentityTokenValidator
    from koinon.web.domain_errors import register_domain_problems
    from koinon.web.legacy_security import LegacyMembershipFilter
    from koinon.web.projection import register_controller
    from tests.web.http_fixtures import ISSUER, KEY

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
    write_admission = LegacyGlossaryWriteAdmission(admission, policies, capabilities)
    filter_ = LegacyMembershipFilter(catalog, policies)
    service = GlossaryService(GlossaryRepository(source.sessionmaker))

    http = ApplicationContext(Config({}))
    for cls in (GlossaryController, AgentGlossaryController):
        for projected in register_controller(http, cls, "structured"):
            controller = projected(service, None) if cls is AgentGlossaryController else projected(service)
            http.container.register_instance(projected, controller)
    app = Starlette(routes=ControllerRegistrar().collect_routes(http))
    register_domain_problems(app)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
    jwk.update(kid="local-key", alg="RS256", use="sig")
    validator = IdentityTokenValidator(
        ISSUER + "/jwks",
        issuer=ISSUER,
        audiences=["koinon-api"],
        jwks_fetcher=lambda uri, **limits: json.dumps({"keys": [jwk]}).encode(),
    )

    async def mutate(base, selected_workspace, method, payload, term=None, *, operation=None):
        path = base if term is None else f"{base}/{term.id}"
        headers = {"X-Tenant-ID": "retained", "X-Workspace-ID": selected_workspace}
        headers["Idempotency-Key"] = str(operation or uuid4())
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

    async with glossary_clients(app, validator, filter_, route_prefix, workspace) as (client, observer):
        for cls, prefix in ((GlossaryController, ""), (AgentGlossaryController, "/agent")):
            base = route_prefix + prefix + "/glossary"
            payload = {"term": cls.__name__, "definition": "Initial"}
            if route_prefix.startswith("/bff/"):
                request_without_csrf = client.build_request(
                    "POST",
                    base,
                    headers={
                        "X-Tenant-ID": "retained",
                        "X-Workspace-ID": workspace,
                        "Idempotency-Key": str(uuid4()),
                    },
                    json=payload,
                )
                del request_without_csrf.headers["X-XSRF-TOKEN"]
                rejected = await client.send(request_without_csrf)
                assert rejected.status_code == 403, rejected.text
                assert rejected.json()["error"] == "CSRF token missing"
            forbidden = await observer.post(
                base,
                headers={"X-Tenant-ID": "retained", "X-Workspace-ID": workspace},
                json=payload,
            )
            assert forbidden.status_code == 403, forbidden.text
            create_operation = uuid4()
            isolated = await mutate(base, other, "POST", payload, operation=create_operation)
            isolated_origin = await provenance(isolated, other_native)
            if reference_kind == "column":
                payload = {**payload, "related_columns": ["sales.amount"]}
            elif reference_kind == "metric":
                payload = {**payload, "related_metrics": [str(glossary_constant_metric.id)]}
            term = await mutate(base, workspace, "POST", payload, operation=create_operation)
            created_term = term
            replay = await mutate(base, workspace, "POST", payload, operation=create_operation)
            assert (replay.id, replay.updated_at) == (term.id, term.updated_at)
            conflict = await client.post(
                base,
                json={**payload, "definition": "Changed command"},
                headers={
                    "X-Tenant-ID": "retained",
                    "X-Workspace-ID": workspace,
                    "Idempotency-Key": str(create_operation),
                },
            )
            assert conflict.status_code == 409, conflict.text
            root = await provenance(term, native_workspace)
            assert root.manifest_json["provenance_ids"] == (
                [str(glossary_constant_metric.receipt)] if reference_kind == "metric" else []
            )
            assert root.manifest_json["tables"] == (
                [
                    {
                        "dataset_id": str(glossary_column.dataset),
                        "table_id": str(glossary_column.table),
                        "snapshot_id": str(glossary_column.snapshot),
                    }
                ]
                if reference_kind == "column"
                else []
            )
            assert isolated.id != term.id
            if reference_kind == "metric":
                await catalog.archive(f"{ISSUER}|author", "retained", glossary_column.catalog_asset)
                try:
                    denied = await client.post(
                        base,
                        json=payload,
                        headers={
                            "X-Tenant-ID": "retained",
                            "X-Workspace-ID": workspace,
                            "Idempotency-Key": str(create_operation),
                        },
                    )
                    assert denied.status_code == 403, denied.text
                    assert "Initial" not in denied.text
                    denied_create = await client.post(
                        base,
                        json={**payload, "term": "Unavailable metric owner"},
                        headers={
                            "X-Tenant-ID": "retained",
                            "X-Workspace-ID": workspace,
                            "Idempotency-Key": str(uuid4()),
                        },
                    )
                    assert denied_create.status_code == 403, denied_create.text
                    denied_update = await client.put(
                        f"{base}/{term.id}",
                        json={"definition": "Archived owner update"},
                        headers={
                            "X-Tenant-ID": "retained",
                            "X-Workspace-ID": workspace,
                            "If-Match": term.updated_at.isoformat(),
                            "Idempotency-Key": str(uuid4()),
                        },
                    )
                    assert denied_update.status_code == 403, denied_update.text
                    assert await provenance(term, native_workspace) == root
                finally:
                    await catalog.restore(f"{ISSUER}|author", "retained", glossary_column.catalog_asset)
            if reference_kind:
                original_fence = write_admission._write_fence

                @asynccontextmanager
                async def revoke_before_commit(*args, saved_fence=original_fence):
                    await catalog.archive(f"{ISSUER}|author", "retained", glossary_column.catalog_asset)
                    async with saved_fence(*args):
                        yield

                write_admission._write_fence = revoke_before_commit
                try:
                    denied = await client.put(
                        f"{base}/{term.id}",
                        json={"definition": "Revoked before write"},
                        headers={
                            "X-Tenant-ID": "retained",
                            "X-Workspace-ID": workspace,
                            "If-Match": term.updated_at.isoformat(),
                            "Idempotency-Key": str(uuid4()),
                        },
                    )
                    assert denied.status_code == 403, denied.text
                    assert await provenance(term, native_workspace) == root
                finally:
                    write_admission._write_fence = original_fence
                    await catalog.restore(f"{ISSUER}|author", "retained", glossary_column.catalog_asset)

                from koinon.knowledge.entities import DomainBinding

                with source_database[2].connect() as owner:
                    original_binding = owner.execute(
                        text("SELECT id FROM lattice_domain_bindings WHERE native_id=:dataset"),
                        {"dataset": str(glossary_column.dataset)},
                    ).scalar_one()
                replacement_binding = str(uuid4())

                @asynccontextmanager
                async def replace_binding_before_commit(
                    *args,
                    saved_fence=original_fence,
                    old_binding=original_binding,
                    new_binding=replacement_binding,
                ):
                    with source_database[2].begin() as owner:
                        owner.execute(
                            DomainBinding.__table__.update()
                            .where(DomainBinding.id == old_binding)
                            .values(id=new_binding)
                        )
                    async with saved_fence(*args):
                        yield

                write_admission._write_fence = replace_binding_before_commit
                try:
                    denied = await client.put(
                        f"{base}/{term.id}",
                        json={"definition": "Rebound before write"},
                        headers={
                            "X-Tenant-ID": "retained",
                            "X-Workspace-ID": workspace,
                            "If-Match": term.updated_at.isoformat(),
                            "Idempotency-Key": str(uuid4()),
                        },
                    )
                    assert denied.status_code == 403, denied.text
                    assert await provenance(term, native_workspace) == root
                finally:
                    write_admission._write_fence = original_fence
                    with source_database[2].begin() as owner:
                        owner.execute(
                            DomainBinding.__table__.update()
                            .where(DomainBinding.id == replacement_binding)
                            .values(id=original_binding)
                        )
            unchanged = await client.put(
                f"{base}/{term.id}",
                headers={
                    "X-Tenant-ID": "retained",
                    "X-Workspace-ID": workspace,
                    "If-Match": term.updated_at.isoformat(),
                    "Idempotency-Key": str(uuid4()),
                },
                json={},
            )
            assert unchanged.status_code == 422, unchanged.text
            assert await provenance(term, native_workspace) == root
            ancestry = {str(root.id), *root.manifest_json["provenance_ids"]}
            for definition in ("Updated", "Revised"):
                previous = term
                update_operation = uuid4()
                term = await mutate(
                    base, workspace, "PUT", {"definition": definition}, previous, operation=update_operation
                )
                replay = await mutate(
                    base, workspace, "PUT", {"definition": definition}, previous, operation=update_operation
                )
                assert (replay.id, replay.updated_at) == (term.id, term.updated_at)
                assert term.definition == definition
                current = await provenance(term, native_workspace)
                assert current.id != root.id
                assert current.manifest_json["provenance_ids"] == sorted(ancestry)
                ancestry.add(str(current.id))

            original_replay = await mutate(base, workspace, "POST", payload, operation=create_operation)
            assert original_replay == created_term
            stable = await mutate(base, workspace, "PUT", {"definition": term.definition}, term)
            assert stable == term
            assert await provenance(term, native_workspace) == current
            if reference_kind:
                await catalog.archive(f"{ISSUER}|author", "retained", glossary_column.catalog_asset)
                try:
                    denied = await client.post(
                        base,
                        json=payload,
                        headers={
                            "X-Tenant-ID": "retained",
                            "X-Workspace-ID": workspace,
                            "Idempotency-Key": str(create_operation),
                        },
                    )
                    assert denied.status_code == 403, denied.text
                    assert "Initial" not in denied.text
                finally:
                    await catalog.restore(f"{ISSUER}|author", "retained", glossary_column.catalog_asset)

            async def competing_update(definition, endpoint=base, previous=term):
                return await client.put(
                    f"{endpoint}/{previous.id}",
                    json={"definition": definition},
                    headers={
                        "X-Tenant-ID": "retained",
                        "X-Workspace-ID": workspace,
                        "If-Match": previous.updated_at.isoformat(),
                        "Idempotency-Key": str(uuid4()),
                    },
                )

            competing = await asyncio.gather(
                competing_update("First writer"), competing_update("Second writer")
            )
            assert sorted(response.status_code for response in competing) == [200, 409]
            term = GlossaryTermRead.model_validate(
                next(response for response in competing if response.status_code == 200).json()
            )
            current = await provenance(term, native_workspace)
            assert current.manifest_json["provenance_ids"] == sorted(ancestry)
            delete_operation = uuid4()
            response = await mutate(base, workspace, "DELETE", {}, term, operation=delete_operation)
            assert response.status_code == 204
            assert (
                await mutate(base, workspace, "DELETE", {}, term, operation=delete_operation)
            ).status_code == 204
            changed_delete = await client.delete(
                f"{base}/{term.id}",
                headers={
                    "X-Tenant-ID": "retained",
                    "X-Workspace-ID": workspace,
                    "If-Match": "2020-01-01T00:00:00+00:00",
                    "Idempotency-Key": str(delete_operation),
                },
            )
            assert changed_delete.status_code == 409, changed_delete.text
            foreign_delete = await client.delete(
                f"{base}/{term.id}",
                headers={
                    "X-Tenant-ID": "retained",
                    "X-Workspace-ID": other,
                    "If-Match": term.updated_at.isoformat(),
                    "Idempotency-Key": str(delete_operation),
                },
            )
            assert foreign_delete.status_code == 403, foreign_delete.text
            with workspace_scope("retained", native_workspace):
                assert await service.get(term.id) is None
            assert await provenance(isolated, other_native) == isolated_origin
            with workspace_scope("retained", other_native):
                assert (await service.get(isolated.id))["definition"] == "Initial"
