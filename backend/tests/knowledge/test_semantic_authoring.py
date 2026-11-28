# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Governed semantic publication against disposable PostgreSQL and process roles."""

import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from test_legacy_glossary_writes import glossary_column as glossary_column
from test_legacy_glossary_writes import glossary_database as glossary_database
from test_legacy_glossary_writes import source_database as source_database

from koinon.web.legacy_security import LegacyOperationPolicies


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["metric", "dimension"])
async def test_semantic_publication_replay_and_history_are_atomic(glossary_database, glossary_column, kind):
    from flyquery.core.services.metadata_provenance import (
        MetadataAuthoring,
        MetadataManifest,
        MetadataMutation,
        TableSnapshot,
    )
    from flyquery.core.services.semantic.authored import SemanticWriteScope, publish_authored
    from flyquery.data import workspace_scope
    from pyfly.data.transaction import infrastructure_unit
    from sqlalchemy import text

    registry, workspaces, roles = glossary_database
    source = registry.get("structured")
    _, workspace = workspaces[0]
    pin = glossary_column
    descriptor = MetadataAuthoring(
        "retained",
        workspace,
        "author",
        "manual",
        uuid4(),
        (MetadataMutation(kind, "create", None, None, None, {"name": "revenue"}),),
        MetadataManifest((TableSnapshot(pin.dataset, pin.table, pin.snapshot),)),
    )
    fields = dict(
        dataset_id=pin.dataset,
        name="revenue",
        label="Revenue",
        description=None,
        definition_yaml="definition",
        compiled_sql_template=None,
        metadata_json={},
        status="DRAFT",
        **{f"{kind}_type": "SIMPLE" if kind == "metric" else "categorical"},
    )
    with workspace_scope("retained", workspace):
        async with infrastructure_unit(source, read_only=True) as session:
            assert (
                await session.execute(
                    text("SELECT current_user,rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user")
                )
            ).one() == (roles[1], False, False)
        scope = SemanticWriteScope(descriptor)
        first = await publish_authored(source.sessionmaker, scope, fields)
        restarted = await publish_authored(source.sessionmaker, SemanticWriteScope(descriptor), fields)
        assert first == restarted
        async with infrastructure_unit(source, read_only=True) as session:
            histories = (
                await session.execute(
                    text(
                        "SELECT version,source_provenance_id FROM flyquery_semantic_versions WHERE "
                        "parent_id=:id"
                    ),
                    {"id": first["id"]},
                )
            ).all()
            assert histories == [(1, descriptor.provenance_id(0))]
        manifest = MetadataManifest.combine(parents=((descriptor.provenance_id(0), descriptor.manifest),))
        update = MetadataAuthoring(
            "retained",
            workspace,
            "author",
            "manual",
            uuid4(),
            (
                MetadataMutation(
                    kind,
                    "update",
                    first["id"],
                    descriptor.provenance_id(0),
                    first["updated_at"].isoformat(),
                    {"label": "Changed"},
                ),
            ),
            manifest,
        )
        changed = await publish_authored(
            source.sessionmaker, SemanticWriteScope(update), {"label": "Changed"}
        )
        assert changed["label"] == "Changed" and changed["current_version"] == 2
        # Every retry returns the originally committed response, including timestamps.
        assert await publish_authored(source.sessionmaker, scope, fields) == first
        same = MetadataAuthoring(
            "retained",
            workspace,
            "author",
            "manual",
            uuid4(),
            (
                MetadataMutation(
                    kind,
                    "update",
                    first["id"],
                    update.provenance_id(0),
                    changed["updated_at"].isoformat(),
                    {"label": "Changed"},
                ),
            ),
            MetadataManifest.combine(parents=((update.provenance_id(0), update.manifest),)),
        )
        assert (
            await publish_authored(source.sessionmaker, SemanticWriteScope(same), {"label": "Changed"})
            == changed
        )
        assert await publish_authored(source.sessionmaker, SemanticWriteScope(same), {}) == changed
        async with infrastructure_unit(source, read_only=True) as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT version,source_provenance_id FROM flyquery_semantic_versions WHERE "
                        "parent_id=:id ORDER BY version"
                    ),
                    {"id": first["id"]},
                )
            ).all()
            assert rows == [(1, descriptor.provenance_id(0)), (2, update.provenance_id(0))]


@pytest.fixture
def semantic_column(glossary_column):
    return glossary_column


@pytest.fixture
async def semantic_http(glossary_database):

    import httpx
    import jwt
    from flyquery.core.services.semantic.semantic_dimensions_repository import SemanticDimensionsRepository
    from flyquery.core.services.semantic.semantic_dimensions_service import SemanticDimensionsService
    from flyquery.core.services.semantic.semantic_repository import SemanticRepository
    from flyquery.core.services.semantic.semantic_service import SemanticService
    from flyquery.web.controllers.agent.semantic_dimensions_controller import (
        AgentSemanticDimensionsController,
    )
    from flyquery.web.controllers.agent.semantic_metrics_controller import AgentSemanticMetricsController
    from flyquery.web.controllers.semantic_dimensions_controller import SemanticDimensionsController
    from flyquery.web.controllers.semantic_metrics_controller import SemanticMetricsController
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
    from koinon.knowledge.semantic_writes import LegacySemanticAdmission

    LegacySemanticAdmission(admission, policies, capabilities)
    filter_ = LegacyMembershipFilter(catalog, policies)
    dimensions = SemanticDimensionsRepository(source.sessionmaker)
    metric_service = SemanticService(SemanticRepository(source.sessionmaker), dimensions)
    dimension_service = SemanticDimensionsService(dimensions)

    http = ApplicationContext(Config({}))
    for cls, service in (
        (SemanticMetricsController, metric_service),
        (AgentSemanticMetricsController, metric_service),
        (SemanticDimensionsController, dimension_service),
        (AgentSemanticDimensionsController, dimension_service),
    ):
        for projected in register_controller(http, cls, "structured"):
            controller = (
                projected(service, None)
                if cls in (AgentSemanticMetricsController, AgentSemanticDimensionsController)
                else projected(service)
            )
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
    app.add_middleware(
        WebFilterChainMiddleware, filters=[TransactionIdFilter(), ApiBearerFilter(validator), filter_]
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client, workspace, native_workspace, reader, facade


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["metric", "dimension"])
@pytest.mark.parametrize("agent", [False, True])
async def test_public_semantic_lifecycle_source_admission_and_history(
    semantic_http, semantic_column, kind, agent
):
    from tests.web.http_fixtures import bearer

    client, workspace, native, reader, facade = semantic_http
    base = "/api/v1/structured" + ("/agent" if agent else "") + f"/semantic/{kind}s"
    headers = {
        **bearer("author"),
        "X-Tenant-ID": "retained",
        "X-Workspace-ID": workspace,
        "Idempotency-Key": str(uuid4()),
    }
    definition = (
        "metric:\n  name: revenue\n  type: simple\n  type_params:\n    measure:\n"
        "      name: revenue\n      agg: sum\n      expr: sales.amount\n"
        if kind == "metric"
        else "dimension:\n  name: revenue\n  type: categorical\n  expr: sales.amount\n"
    )
    payload = dict(dataset_id=str(semantic_column.dataset), name="revenue", definition_yaml=definition)
    forbidden = await client.post(base, headers={**headers, **bearer("observer")}, json=payload)
    assert forbidden.status_code == 403, forbidden.text
    malformed = await client.post(
        base,
        headers={**headers, "Idempotency-Key": str(uuid4())},
        json={**payload, "definition_yaml": "invalid"},
    )
    assert malformed.status_code == 422, malformed.text
    response = await client.post(base, headers=headers, json=payload)
    assert response.status_code == 201, response.text
    initial = response.json()
    duplicate = await client.post(base, headers={**headers, "Idempotency-Key": str(uuid4())}, json=payload)
    assert duplicate.status_code == 409, duplicate.text

    retry = await client.post(base, headers=headers, json=payload)
    assert retry.status_code == 201 and retry.json() == initial, retry.text
    conflict = await client.post(base, headers=headers, json={**payload, "label": "Different"})
    assert conflict.status_code == 409, conflict.text
    path = base + "/" + initial["id"]
    detail = await client.get(path, headers=headers)
    assert detail.status_code == 200 and detail.json() == initial, detail.text
    listed = await client.get(base, headers=headers)
    assert listed.status_code == 200 and listed.json()["total"] == 1, listed.text
    publish_headers = {**headers, "Idempotency-Key": str(uuid4()), "If-Match": initial["updated_at"]}
    published = await client.post(path + ":publish", headers=publish_headers)
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "PUBLISHED" and published.json()["current_version"] == 2
    replay = await client.post(path + ":publish", headers=publish_headers)
    assert replay.status_code == 200 and replay.json() == published.json(), replay.text
    stale = await client.put(
        path, headers={**publish_headers, "Idempotency-Key": str(uuid4())}, json={"label": "Stale"}
    )
    assert stale.status_code == 409, stale.text
    history = await client.get(path + "/history", headers=headers)
    assert history.status_code == 200 and history.json()["total"] == 2, history.text
    second = await client.get(path + "/history", headers=headers, params={"limit": 1, "offset": 1})
    assert second.status_code == 200, second.text
    assert [item["version_number"] for item in second.json()["items"]] == [2]
    assert second.json()["total"] is None
    empty_page = await client.get(path + "/history", headers=headers, params={"limit": 1, "offset": 9})
    assert empty_page.status_code == 200 and not empty_page.json()["items"], empty_page.text
    invalid_page = await client.get(base, headers=headers, params={"limit": 501})
    assert invalid_page.status_code == 400, invalid_page.text
    changed = await client.put(
        path,
        headers={**headers, "Idempotency-Key": str(uuid4()), "If-Match": published.json()["updated_at"]},
        json={"label": "Changed"},
    )
    assert changed.status_code == 200 and changed.json()["current_version"] == 3, changed.text
    same_headers = {**headers, "Idempotency-Key": str(uuid4()), "If-Match": changed.json()["updated_at"]}
    same = await client.put(path, headers=same_headers, json={"label": "Changed"})
    assert same.status_code == 200 and same.json() == changed.json(), same.text
    empty = await client.put(
        path,
        headers={**headers, "Idempotency-Key": str(uuid4()), "If-Match": changed.json()["updated_at"]},
        json={},
    )
    assert empty.status_code == 422, empty.text
    spoofed = await client.post(
        base,
        headers={**headers, "Idempotency-Key": str(uuid4())},
        json={**payload, "source_provenance_id": str(uuid4())},
    )
    assert spoofed.status_code == 422, spoofed.text
    retired = await client.post(
        path + ":retire",
        headers={**headers, "Idempotency-Key": str(uuid4()), "If-Match": changed.json()["updated_at"]},
    )
    assert (
        retired.status_code == 200
        and retired.json()["status"] == "RETIRED"
        and retired.json()["current_version"] == 4
    ), retired.text
    original_again = await client.post(base, headers=headers, json=payload)
    assert original_again.status_code == 201 and original_again.json() == initial, original_again.text
    same_again = await client.put(path, headers=same_headers, json={"label": "Changed"})
    assert same_again.status_code == 200 and same_again.json() == changed.json(), same_again.text
    current = await client.get(path, headers=headers)
    assert current.json() == retired.json()
    # A read-only identity cannot acquire writes, and an unrelated workspace cannot hydrate a known ID.
    from unittest.mock import AsyncMock

    from koinon.integrations.content_sources.errors import SourceError

    original = reader.sources
    reader.sources = AsyncMock(side_effect=SourceError("access_denied"))
    try:
        revoked = await client.get(path, headers=headers)
        assert revoked.status_code == 403 and "definition_yaml" not in revoked.text, revoked.text
        revoked_history = await client.get(path + "/history", headers=headers, params={"offset": 999})
        assert revoked_history.status_code == 403 and "definition_yaml" not in revoked_history.text
        revoked_retry = await client.post(base, headers=headers, json=payload)
        assert revoked_retry.status_code == 403, revoked_retry.text
        revoked_noop = await client.put(path, headers=same_headers, json={"label": "Changed"})
        assert revoked_noop.status_code == 403 and "definition_yaml" not in revoked_noop.text
    finally:
        reader.sources = original

    from tests.web.http_fixtures import ISSUER

    await facade.catalog.archive(f"{ISSUER}|author", "retained", semantic_column.catalog_asset)
    archived = await client.post(base, headers=headers, json=payload)
    assert archived.status_code == 403 and "definition_yaml" not in archived.text, archived.text


@pytest.mark.integration
async def test_competing_commands_and_rollback_preserve_one_revision(
    glossary_database, glossary_column, monkeypatch
):
    import asyncio

    from flyquery.core.services.metadata_provenance import (
        MetadataAuthoring,
        MetadataManifest,
        MetadataMutation,
        MetadataOperationConflict,
        TableSnapshot,
    )
    from flyquery.core.services.semantic import authored
    from flyquery.data import workspace_scope
    from pyfly.data.transaction import infrastructure_unit
    from sqlalchemy import text

    registry, workspaces, _ = glossary_database
    source = registry.get("structured")
    _, workspace = workspaces[0]
    pin = glossary_column
    manifest = MetadataManifest((TableSnapshot(pin.dataset, pin.table, pin.snapshot),))
    create = MetadataAuthoring(
        "retained",
        workspace,
        "author",
        "manual",
        uuid4(),
        (MetadataMutation("metric", "create", None, None, None, {"name": "parallel"}),),
        manifest,
    )
    fields = dict(
        dataset_id=pin.dataset,
        name="parallel",
        label=None,
        description=None,
        definition_yaml="manual",
        metric_type="SIMPLE",
        status="DRAFT",
        metadata_json={},
    )

    async def publish(descriptor, patch):
        with workspace_scope("retained", workspace):
            return await authored.publish_authored(
                source.sessionmaker, authored.SemanticWriteScope(descriptor), patch
            )

    first, duplicate = await asyncio.gather(publish(create, fields), publish(create, fields))
    assert first == duplicate
    inherited = MetadataManifest.combine(parents=((create.provenance_id(0), manifest),))

    def update(label):
        return MetadataAuthoring(
            "retained",
            workspace,
            "author",
            "manual",
            uuid4(),
            (
                MetadataMutation(
                    "metric",
                    "update",
                    first["id"],
                    create.provenance_id(0),
                    first["updated_at"].isoformat(),
                    {"label": label},
                ),
            ),
            inherited,
        )

    commands = [update("one"), update("two")]
    results = await asyncio.gather(
        *(
            publish(command, {"label": label})
            for command, label in zip(commands, ["one", "two"], strict=True)
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(result, dict) for result in results) == 1
    assert sum(isinstance(result, MetadataOperationConflict) for result in results) == 1
    failed = MetadataAuthoring(
        "retained",
        workspace,
        "author",
        "manual",
        uuid4(),
        (MetadataMutation("dimension", "create", None, None, None, {"name": "rollback"}),),
        manifest,
    )
    original = authored.issue_metadata

    async def fail_after_receipt(*args, **kwargs):
        await original(*args, **kwargs)
        raise RuntimeError("injected interruption before history")

    monkeypatch.setattr(authored, "issue_metadata", fail_after_receipt)
    with pytest.raises(RuntimeError, match="injected interruption"):
        await publish(
            failed,
            {
                **{k: v for k, v in fields.items() if k != "metric_type"},
                "name": "rollback",
                "dimension_type": "categorical",
            },
        )
    with workspace_scope("retained", workspace):
        async with infrastructure_unit(source, read_only=True) as session:
            assert (
                await session.execute(
                    text(
                        "SELECT count(*) FROM flyquery_metadata_provenance WHERE "
                        "producer_operation_id=:operation"
                    ),
                    {"operation": failed.operation},
                )
            ).scalar() == 0
            assert (
                await session.execute(
                    text("SELECT count(*) FROM flyquery_semantic_dimensions WHERE id=:id"),
                    {"id": failed.entity_id(0)},
                )
            ).scalar() == 0
            assert (
                await session.execute(
                    text("SELECT count(*) FROM flyquery_semantic_versions WHERE parent_id=:id"),
                    {"id": first["id"]},
                )
            ).scalar() == 2
    monkeypatch.setattr(authored, "issue_metadata", original)
    recovered = await publish(
        failed,
        {
            **{k: v for k, v in fields.items() if k != "metric_type"},
            "name": "rollback",
            "dimension_type": "categorical",
        },
    )
    assert recovered["current_version"] == 1


@pytest.mark.integration
async def test_dimension_inheritance_and_workspace_isolation(
    semantic_http, semantic_column, glossary_database
):
    from flyquery.data import workspace_scope
    from pyfly.data.transaction import infrastructure_unit
    from sqlalchemy import text

    from tests.web.http_fixtures import bearer

    client, workspace, native, _, _ = semantic_http
    registry, workspaces, _ = glossary_database
    headers = {**bearer("author"), "X-Tenant-ID": "retained", "X-Workspace-ID": workspace}

    async def create(kind, name, definition):
        response = await client.post(
            f"/api/v1/structured/semantic/{kind}s",
            headers={**headers, "Idempotency-Key": str(uuid4())},
            json=dict(name=name, dataset_id=str(semantic_column.dataset), definition_yaml=definition),
        )
        assert response.status_code == 201, response.text
        return response.json()

    dimension = await create(
        "dimension",
        "amount_bucket",
        "dimension:\n  name: amount_bucket\n  type: categorical\n  expr: sales.amount\n",
    )
    published = await client.post(
        "/api/v1/structured/semantic/dimensions/" + dimension["id"] + ":publish",
        headers={**headers, "Idempotency-Key": str(uuid4()), "If-Match": dimension["updated_at"]},
    )
    assert published.status_code == 200, published.text
    metric = await create(
        "metric",
        "grouped",
        "metric:\n  name: grouped\n  type: simple\n  group_by: [amount_bucket]\n"
        "  type_params:\n    measure:\n      name: amount\n      expr: sales.amount\n      agg: sum\n",
    )
    with workspace_scope("retained", native):
        async with infrastructure_unit(registry.get("structured"), read_only=True) as session:
            rows = (
                (
                    await session.execute(
                        text(
                            "SELECT entity_id,id,manifest_json FROM flyquery_metadata_provenance "
                            "WHERE entity_id=ANY(:ids)"
                        ),
                        {"ids": [UUID(metric["id"]), UUID(dimension["id"])]},
                    )
                )
                .mappings()
                .all()
            )
            metric_receipt = next(row for row in rows if str(row["entity_id"]) == metric["id"])
            dimension_receipts = [str(row["id"]) for row in rows if str(row["entity_id"]) == dimension["id"]]
            assert set(dimension_receipts) <= set(metric_receipt["manifest_json"]["provenance_ids"])
            history_count = (
                await session.execute(
                    text("SELECT count(*) FROM flyquery_semantic_versions WHERE parent_id=ANY(:ids)"),
                    {"ids": [UUID(metric["id"]), UUID(dimension["id"])]},
                )
            ).scalar()
            assert history_count == 3

    foreign = await client.get(
        "/api/v1/structured/semantic/metrics/" + metric["id"],
        headers={**headers, "X-Workspace-ID": workspaces[1][0]},
    )
    assert foreign.status_code == 403 and "definition_yaml" not in foreign.text, foreign.text
    with workspace_scope("retained", workspaces[1][1]):
        async with infrastructure_unit(registry.get("structured"), read_only=True) as session:
            assert (
                await session.execute(
                    text("SELECT count(*) FROM flyquery_semantic_metrics WHERE id=:id"),
                    {"id": UUID(metric["id"])},
                )
            ).scalar() == 0


@pytest.mark.integration
@pytest.mark.parametrize("agent", [False, True])
async def test_derived_metric_publishes_only_from_the_recorded_parent(
    semantic_http, semantic_column, source_database, agent, monkeypatch
):
    import duckdb
    from flyquery.core.services.semantic.compiler import SemanticCompiler

    from tests.web.http_fixtures import bearer

    client, workspace, _, _, _ = semantic_http
    base = "/api/v1/structured" + ("/agent" if agent else "") + "/semantic/metrics"
    headers = {**bearer("author"), "X-Tenant-ID": "retained", "X-Workspace-ID": workspace}

    async def create(name, definition):
        return await client.post(
            base,
            headers={**headers, "Idempotency-Key": str(uuid4())},
            json=dict(dataset_id=str(semantic_column.dataset), name=name, definition_yaml=definition),
        )

    async def publish(row):
        return await client.post(
            base + "/" + row["id"] + ":publish",
            headers={**headers, "Idempotency-Key": str(uuid4()), "If-Match": row["updated_at"]},
        )

    parent_yaml = (
        "metric:\n  name: revenue\n  type_params:\n"
        "    measure: {name: amount, agg: sum, expr: sales.amount}\n"
    )
    child_yaml = (
        "metric:\n  name: doubled\n  type: derived\n  type_params:\n"
        "    expr: revenue * 2\n    metrics: [{name: revenue}]\n"
    )
    assert (await create("doubled", child_yaml)).status_code == 403
    parent = await create("revenue", parent_yaml)
    assert parent.status_code == 201, parent.text
    ready = await publish(parent.json())
    assert ready.status_code == 200, ready.text
    child = await create("doubled", child_yaml)
    assert child.status_code == 201, child.text
    published = await publish(child.json())
    assert published.status_code == 200, published.text
    with duckdb.connect() as db:
        db.execute("CREATE TABLE sales(amount INTEGER)")
        db.execute("INSERT INTO sales VALUES (7), (14)")
        assert db.execute(SemanticCompiler.bind(published.json()["compiled_sql_template"])).fetchone() == (
            42,
        )

    by_amount = parent_yaml.replace("name: revenue", "name: by_amount").replace(
        "  type_params:", "  group_by: [sales.amount]\n  type_params:"
    )
    grouped_parent = await create("by_amount", by_amount)
    assert grouped_parent.status_code == 201, grouped_parent.text
    assert (await publish(grouped_parent.json())).status_code == 200
    grouped_yaml = (
        child_yaml.replace("doubled", "doubled_by_amount")
        .replace("revenue", "by_amount")
        .replace("  type_params:", "  group_by: [sales.amount]\n  type_params:")
    )
    grouped = await create("doubled_by_amount", grouped_yaml)
    assert grouped.status_code == 201, grouped.text
    compiled_group = await publish(grouped.json())
    assert compiled_group.status_code == 200, compiled_group.text
    with duckdb.connect() as db:
        db.execute("CREATE TABLE sales(amount INTEGER)")
        db.execute("INSERT INTO sales VALUES (7), (7), (14)")
        assert sorted(
            db.execute(SemanticCompiler.bind(compiled_group.json()["compiled_sql_template"])).fetchall()
        ) == [(7, 28), (14, 28)]

    from koinon.knowledge.semantic_writes import LegacySemanticAdmission

    original_prepare = LegacySemanticAdmission.prepare
    revision = ready.json()
    next_yaml = child_yaml.replace("doubled", "next_metric")
    draft = await create("next_metric", next_yaml)
    assert draft.status_code == 201, draft.text

    import asyncio

    compiled, resume = asyncio.Event(), asyncio.Event()

    async def pause_after_compilation(self, kind, fields, old, inputs, descriptor):
        prepared = await original_prepare(self, kind, fields, old, inputs, descriptor)
        if old and old["name"] == "next_metric" and fields.get("status") == "PUBLISHED":
            compiled.set()
            await asyncio.wait_for(resume.wait(), timeout=15)
        return prepared

    monkeypatch.setattr(LegacySemanticAdmission, "prepare", pause_after_compilation)
    pending = asyncio.create_task(publish(draft.json()))
    try:
        await asyncio.wait_for(compiled.wait(), timeout=15)
        changed = await client.put(
            base + "/" + revision["id"],
            headers={**headers, "Idempotency-Key": str(uuid4()), "If-Match": revision["updated_at"]},
            json={"label": "New parent revision"},
        )
        assert changed.status_code == 200, changed.text
    finally:
        resume.set()
        stale = await pending
    assert stale.status_code == 409, stale.text
    unchanged = await client.get(base + "/" + draft.json()["id"], headers=headers)
    assert unchanged.json()["status"] == "DRAFT"

    # The older "doubled" metric captured the previous revenue receipt. Adding the new
    # revenue directly must not silently authorize it through the older operand as well.
    mixed_parents = (
        "metric:\n  name: mixed_versions\n  type: derived\n  type_params:\n"
        "    expr: doubled + revenue\n    metrics: [{name: doubled}, {name: revenue}]\n"
    )
    incompatible = await create("mixed_versions", mixed_parents)
    assert incompatible.status_code == 403 and "definition_yaml" not in incompatible.text, incompatible.text

    # Remove the real product-to-source binding while leaving the workspace grant in place.
    from sqlalchemy import delete

    from koinon.knowledge.entities import DomainBinding

    bindings = DomainBinding.__table__
    from koinon.knowledge.semantic_writes import SemanticInputs

    authorize = SemanticInputs.authorize

    async def detach_after_admission(self, *args, **kwargs):
        await authorize(self, *args, **kwargs)
        with source_database[2].begin() as owner:
            assert (
                owner.execute(
                    delete(bindings).where(
                        bindings.c.domain == "structured",
                        bindings.c.entity_kind == "dataset",
                        bindings.c.native_id == str(semantic_column.dataset),
                    )
                ).rowcount
                == 1
            )
        monkeypatch.setattr(SemanticInputs, "authorize", authorize)

    monkeypatch.setattr(SemanticInputs, "authorize", detach_after_admission)
    for suffix in ("", "/history"):
        denied = await client.get(f"{base}/{published.json()['id']}{suffix}", headers=headers)
        assert denied.status_code == 403 and "compiled_sql_template" not in denied.text
    denied = await publish(draft.json())
    assert denied.status_code == 403 and "definition_yaml" not in denied.text


@pytest.mark.integration
async def test_semantic_pages_admit_only_the_requested_receipts(
    semantic_http, semantic_column, glossary_database, monkeypatch
):
    from flyquery.core.services.metadata_provenance import (
        MetadataAuthoring,
        MetadataManifest,
        MetadataMutation,
        TableSnapshot,
    )
    from flyquery.core.services.semantic.authored import SemanticWriteScope, publish_authored
    from flyquery.data import workspace_scope

    from koinon.catalog.errors import AccessDenied
    from tests.web.http_fixtures import bearer

    client, workspace, native, reader, _ = semantic_http
    source = glossary_database[0].get("structured")
    headers = {**bearer("author"), "X-Tenant-ID": "retained", "X-Workspace-ID": workspace}
    limit = 500
    with workspace_scope("retained", native):
        for i in range(limit + 1):
            name = f"category_{i:03}"
            protected = i == limit
            manifest = (
                MetadataManifest(
                    (TableSnapshot(semantic_column.dataset, semantic_column.table, semantic_column.snapshot),)
                )
                if protected
                else MetadataManifest()
            )
            definition = f"dimension:\n  name: {name}\n  type: categorical\n  expr: " + (
                "sales.amount" if protected else "'one'"
            )
            fields = dict(
                name=name,
                dataset_id=semantic_column.dataset,
                dimension_type="categorical",
                definition_yaml=definition,
            )
            descriptor = MetadataAuthoring(
                "retained",
                native,
                "author",
                "manual",
                uuid4(),
                (MetadataMutation("dimension", "create", None, None, None, {"name": name}),),
                manifest,
            )
            await publish_authored(source.sessionmaker, SemanticWriteScope(descriptor), fields)

    async def revoked(*args, **kwargs):
        raise AccessDenied("Source permission revoked", code="LEGACY_SCOPE_DENIED")

    monkeypatch.setattr(reader, "sources", revoked)
    for prefix in ("", "/agent"):
        base = f"/api/v1/structured{prefix}/semantic/dimensions"
        for offset in (0, limit - 1):
            allowed = await client.get(base, headers=headers, params=dict(limit=1, offset=offset))
            assert allowed.status_code == 200, allowed.text
            assert [row["name"] for row in allowed.json()["items"]] == [f"category_{offset:03}"]
            assert allowed.json()["total"] is None
        denied = await client.get(base, headers=headers, params=dict(limit=1, offset=limit))
        assert denied.status_code == 403
        assert "sales.amount" not in denied.text


@pytest.mark.integration
@pytest.mark.parametrize("agent", [False, True])
async def test_constant_dimension_requires_its_active_dataset_at_admission_and_delivery(
    semantic_http, semantic_column, source_database, agent, monkeypatch
):
    from sqlalchemy import select

    from koinon.catalog.entities import CatalogEntry
    from koinon.knowledge.semantic_writes import SemanticInputs
    from tests.web.http_fixtures import ISSUER, bearer

    client, workspace, _, _, facade = semantic_http
    base = "/api/v1/structured" + ("/agent" if agent else "") + "/semantic/dimensions"
    headers = {**bearer("author"), "X-Tenant-ID": "retained", "X-Workspace-ID": workspace}
    initial_key = {**headers, "Idempotency-Key": str(uuid4())}
    definition = dict(
        dataset_id=str(semantic_column.dataset),
        name="constant_value",
        definition_yaml="dimension:\n  name: constant_value\n  type: categorical\n  expr: '42'",
    )
    initial = await client.post(base, headers=initial_key, json=definition)
    assert initial.status_code == 201, initial.text
    body = initial.json()
    path = base + "/" + body["id"]
    publish_headers = {**headers, "Idempotency-Key": str(uuid4()), "If-Match": body["updated_at"]}
    published = await client.post(path + ":publish", headers=publish_headers)
    assert published.status_code == 200 and published.json()["compiled_sql_template"], published.text
    current = published.json()
    change_headers = {**headers, "Idempotency-Key": str(uuid4()), "If-Match": current["updated_at"]}
    edited = await client.put(path, headers=change_headers, json={"label": "Protected label"})
    assert edited.status_code == 200, edited.text
    current = edited.json()
    noop_headers = {**headers, "Idempotency-Key": str(uuid4()), "If-Match": current["updated_at"]}
    noop = await client.post(path + ":publish", headers=noop_headers)
    assert noop.status_code == 200 and noop.json() == current, noop.text
    subject = f"{ISSUER}|author"
    owner = semantic_column.catalog_asset
    catalog = CatalogEntry.__table__
    with source_database[2].connect() as db:
        ancestor = db.execute(select(catalog.c.parent_id).where(catalog.c.id == owner)).scalar_one()

    async def archives(target):
        await facade.catalog.archive(subject, "retained", target)

    for target in (owner, ancestor):
        await archives(target)
        for response in (
            await client.get(base, headers=headers),
            await client.get(path, headers=headers),
            await client.get(path + "/history", headers=headers),
            await client.get(path + "/history", headers=headers, params={"offset": 8}),
            await client.post(base, headers=initial_key, json=definition),
            await client.put(path, headers=change_headers, json={"label": "Protected label"}),
            await client.post(path + ":publish", headers=publish_headers),
            await client.post(path + ":publish", headers=noop_headers),
        ):
            assert response.status_code == 403 and "definition_yaml" not in response.text, response.text
        await facade.catalog.restore(subject, "retained", target)

    saved_authorize = SemanticInputs.authorize

    async def archive_after_admission(self, *args):
        await saved_authorize(self, *args)
        await archives(ancestor)
        monkeypatch.setattr(SemanticInputs, "authorize", saved_authorize)

    try:
        monkeypatch.setattr(SemanticInputs, "authorize", archive_after_admission)
        read = await client.get(path, headers=headers)
        assert read.status_code == 403 and "definition_yaml" not in read.text, read.text
    finally:
        await facade.catalog.restore(subject, "retained", ancestor)

    monkeypatch.setattr(SemanticInputs, "authorize", archive_after_admission)
    replay = await client.post(base, headers=initial_key, json=definition)
    assert replay.status_code == 403 and "definition_yaml" not in replay.text, replay.text
    await facade.catalog.restore(subject, "retained", ancestor)
    allowed = await client.get(path, headers=headers)
    assert allowed.status_code == 200 and allowed.json() == current

    from contextlib import asynccontextmanager

    from koinon.knowledge.semantic_writes import LegacySemanticAdmission

    saved_fence = LegacySemanticAdmission._write_fence

    @asynccontextmanager
    async def archive_before_commit(self, *args):
        await archives(ancestor)
        async with saved_fence(self, *args):
            yield

    monkeypatch.setattr(LegacySemanticAdmission, "_write_fence", archive_before_commit)
    update_headers = {**headers, "Idempotency-Key": str(uuid4()), "If-Match": current["updated_at"]}
    try:
        denied = await client.put(path, headers=update_headers, json={"label": "Must remain unpublished"})
        assert denied.status_code == 403, denied.text
    finally:
        monkeypatch.setattr(LegacySemanticAdmission, "_write_fence", saved_fence)
        await facade.catalog.restore(subject, "retained", ancestor)
    unchanged = await client.get(path, headers=headers)
    assert unchanged.json() == current
