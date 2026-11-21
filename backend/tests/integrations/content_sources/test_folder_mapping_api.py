# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Mounted versioned controllers reject ambiguous input before authority work."""

from uuid import uuid4

import httpx
import pytest
from pyfly.context import ApplicationContext
from pyfly.core import Config
from pyfly.kernel import PyFlyException
from pyfly.web.adapters.starlette.app import create_app
from pyfly.web.adapters.starlette.errors import global_exception_handler
from test_folder_mapping_service import folder_source as folder_source
from test_folder_mapping_service import lifecycle as lifecycle
from test_folder_mapping_service import review as review
from test_folder_mapping_service import source_database as source_database
from test_mapping_v2_dtos import proposal

from koinon.integrations.content_sources.mapping_api import SourceMappingController
from koinon.integrations.content_sources.mapping_policies import SourcePolicies
from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.mapping_v2_api import (
    FolderMappingController,
    FolderMappingValidationController,
)
from koinon.integrations.content_sources.mapping_v2_service import (
    FolderMappings,
    FolderMappingValidations,
    FolderPolicies,
)
from koinon.web.projection import register_controller


@pytest.fixture
def mounted():
    context = ApplicationContext(Config({"pyfly": {"banner": {"mode": "off"}}}))
    # These real services deliberately have no infrastructure: invalid inputs and
    # unauthenticated HTTP calls must fail before touching any dependency.
    for kind, instance in (
        (SourceMappings, SourceMappings(None, None, None, None, None, None)),
        (SourcePolicies, SourcePolicies(None, None, None, None, None, None)),
        (FolderMappings, FolderMappings(None, None, None, None, None, None)),
        (FolderPolicies, FolderPolicies(None, None, None, None, None, None)),
    ):
        context.container.register_instance(kind, instance)
    context.container.register_instance(FolderMappingValidations, object.__new__(FolderMappingValidations))
    for controller in (SourceMappingController, FolderMappingController, FolderMappingValidationController):
        register_controller(context, controller)
    app = create_app(context=context, actuator_enabled=False)
    app.add_exception_handler(PyFlyException, global_exception_handler)
    return app


async def test_actual_routes_keep_v1_and_v2_shapes_and_mount_browser_projection(mounted):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mounted), base_url="http://test"
    ) as client:
        response = await client.get("/openapi.json")
        assert response.status_code == 200
        schema = response.json()
        paths = schema["paths"]
        for suffix in ("/mappings", "/mapping-reviews", "/runs/{run_id}/retry", "/operations/{operation_id}"):
            for prefix in ("/api/v1", "/api/v2", "/bff/api/v2"):
                assert prefix + "/tenants/{tenant_id}/content-sources" + suffix in paths
        models = schema["components"]["schemas"]
        assert "mode" not in models["FolderPolicyReviewInput"]["properties"]
        assert models["FolderPolicyReviewInput"]["properties"]["schema_version"]["const"] == 2
        assert "mode" in models["SourcePolicyReviewInput"]["properties"]
        assert models["FolderMappingOutput"]["properties"]["schema_version"]["const"] == 2
        assert (
            models["FolderPolicyOperationOutput"]["properties"]["schema"]["const"]
            == "koinon.source-policy-operation.v2"
        )
        assert models["FolderPolicyReceipt"]["properties"]["receipt"]["$ref"].endswith(
            "/FolderPolicyOperationOutput"
        )
        assert models["SourcePolicyReceipt"]["properties"]["receipt"]["$ref"].endswith(
            "/SourcePolicyOperationOutput"
        )
        for name, members in (
            (
                "VersionedMappingValidationInput",
                {"FolderMappingValidationInput", "SourceMappingValidationInput"},
            ),
            (
                "VersionedExistingPolicyReviewInput",
                {"FolderExistingPolicyReviewInput", "SourceExistingPolicyReviewInput"},
            ),
        ):
            assert {value["$ref"].rsplit("/", 1)[1] for value in models[name]["anyOf"]} == members
            assert "properties" not in models[name]
        result = await client.get("/api/v2/tenants/tenant/content-sources/mappings/mapping")
        assert result.status_code == 401


@pytest.mark.parametrize("change", [{"mode": "dataset"}, {"source_kind": "file"}, {"schema_version": 1}])
@pytest.mark.parametrize("prefix", ["/api/v2", "/bff/api/v2"])
async def test_mounted_folder_review_rejects_legacy_or_file_root_inputs(mounted, change, prefix):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mounted), base_url="http://test"
    ) as client:
        response = await client.post(
            prefix + "/tenants/tenant/content-sources/mapping-reviews",
            json={**proposal(**change), "operation_id": str(uuid4())},
        )
        assert response.status_code == 422, response.text


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("suffix", ["/mapping-validations", "/mappings/existing/reviews"])
@pytest.mark.parametrize("prefix", ["/api/v2", "/bff/api/v2"])
async def test_mounted_versioned_input_reaches_authentication_as_flat_json(mounted, legacy, suffix, prefix):
    body = {**proposal(), "operation_id": str(uuid4())}
    if legacy:
        body = {
            key: value
            for key, value in body.items()
            if key not in {"schema_version", "source_kind", "processing_policy"}
        }
        body["schema_version"] = 1
    if suffix.endswith("/reviews"):
        body["expected_revision"] = 1
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mounted), base_url="http://test"
    ) as client:
        result = await client.post(prefix + "/tenants/tenant/content-sources" + suffix, json=body)
        assert result.status_code == 401, result.text


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("suffix", ["/mapping-validations", "/mappings/existing/reviews"])
@pytest.mark.parametrize("prefix", ["/api/v2", "/bff/api/v2"])
async def test_mounted_versioned_input_rejects_nested_or_extra_fields(mounted, nested, suffix, prefix):
    body = {**proposal(), "operation_id": str(uuid4())}
    if suffix.endswith("/reviews"):
        body["expected_revision"] = 1
    body = {"root": body} if nested else {**body, "mode": "document"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mounted), base_url="http://test"
    ) as client:
        result = await client.post(prefix + "/tenants/tenant/content-sources" + suffix, json=body)
        assert result.status_code == 422, result.text


def test_registered_folder_services_preserve_legacy_dependency_selection():
    import base64

    from pyfly.session.adapters.memory import InMemorySessionStore
    from pyfly.session.ports.outbound import SessionStore

    from koinon.app import create_application
    from koinon.integrations.content_sources.configuration import register_source_synchronization
    from koinon.integrations.content_sources.mapping_v2_api import FolderCapabilitiesController
    from koinon.integrations.content_sources.sync_worker import SourceSyncWorker

    application = create_application(
        {
            "koinon": {
                "legacy": {"enabled": False},
                "knowledge": {"enabled": False},
                "mcp": {"enabled": False},
                "content_sources": {
                    "enabled": True,
                    "synchronization_enabled": False,
                    "master_key": base64.b64encode(bytes(range(32))).decode(),
                },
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
            },
        }
    )
    context = application.state.context
    context.container.register_instance(SessionStore, InMemorySessionStore())
    register_source_synchronization(context, controllers=True)
    assert type(context.get_bean(SourceMappings)) is SourceMappings
    assert type(context.get_bean(SourcePolicies)) is SourcePolicies
    assert type(context.get_bean(FolderMappings)) is FolderMappings
    assert type(context.get_bean(FolderPolicies).validations) is FolderMappingValidations
    assert context.container.contains_type(FolderCapabilitiesController)
    assert not context.container.contains_type(SourceSyncWorker)


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("prefix", ["/api", "/bff/api"])
async def test_postgres_http_preserves_legacy_controls_and_reports_folder_gate(folder_source, prefix):
    from pyfly.security.context import SecurityContext
    from pyfly.session.session import HttpSession
    from starlette.middleware.base import BaseHTTPMiddleware

    from koinon.integrations.content_sources.mapping_v2_api import FolderCapabilitiesController
    from koinon.integrations.content_sources.mapping_validation_api import SourceMappingValidationController

    context = folder_source.context
    for controller in (
        SourceMappingController,
        FolderMappingController,
        FolderMappingValidationController,
        FolderCapabilitiesController,
        SourceMappingValidationController,
    ):
        register_controller(context, controller)
    app = create_app(context=context, actuator_enabled=False)
    app.add_exception_handler(PyFlyException, global_exception_handler)

    async def signed_in_identity(request, call_next):
        subject = request.headers.get("x-test-subject", "alice")
        request.state.security_context = SecurityContext(
            user_id=subject, attributes={"iss": "issuer", "sub": subject}
        )
        request.state.session = HttpSession("browser-a")
        return await call_next(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=signed_in_identity)
    legacy = prefix + "/v1/tenants/tenant/content-sources"
    folder = prefix + "/v2/tenants/tenant/content-sources"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            legacy + "/mapping-reviews",
            json={**folder_source.request.model_dump(mode="json"), "operation_id": str(uuid4())},
        )
        assert response.status_code == 201, response.text
        old = response.json()
        response = await client.post(
            legacy + f"/mappings/{old['mapping_id']}/apply",
            json={
                "operation_id": str(uuid4()),
                "expected_revision": old["result_policy_revision"],
                "review_id": old["policy_id"],
                "review_digest": old["review_digest"],
            },
        )
        assert response.status_code == 200, response.text
        labels = await client.get(folder + f"/mappings/{old['mapping_id']}/excluded-items")
        assert labels.status_code == 200, labels.text
        denied_labels = await client.get(
            folder + f"/mappings/{old['mapping_id']}/excluded-items",
            headers={"x-test-subject": "bob"},
        )
        assert denied_labels.status_code == 403, denied_labels.text
        foreign_review = await client.get(folder + f"/mapping-reviews/{old['policy_id']}/excluded-items")
        assert foreign_review.status_code == 403, foreign_review.text
        control = {
            "operation_id": str(uuid4()),
            "expected_revision": response.json()["result_policy_revision"],
        }
        response = await client.post(legacy + f"/mappings/{old['mapping_id']}/pause", json=control)
        assert response.status_code == 200, response.text
        paused = response.json()
        replay = await client.post(legacy + f"/mappings/{old['mapping_id']}/pause", json=control)
        assert replay.status_code == 200 and replay.json() == paused
        foreign = await client.post(folder + f"/mappings/{old['mapping_id']}/pause", json=control)
        assert foreign.status_code == 409, foreign.text

        capabilities = await client.get(folder + "/capabilities")
        assert capabilities.status_code == 200, capabilities.text
        capabilities = capabilities.json()
        assert capabilities["folder_creation_available"] is False
        routes = {route["format"]: route["mode"] for route in capabilities["folder_processing"]["routes"]}
        assert routes[".pdf"] == "document" and routes[".xlsx"] == "dataset"
        request = {
            **folder_source.request.model_dump(mode="json", exclude={"mode", "formats", "schema_version"}),
            "root_id": "other",
            "schema_version": 2,
            "source_kind": "folder",
            "operation_id": str(uuid4()),
            "processing_policy": {
                "kind": "by_file_type",
                "routing_revision": capabilities["folder_processing"]["routing_revision"],
                "included_formats": [".pdf", ".xlsx"],
            },
        }
        preparation = await client.post(
            folder + "/mapping-validations", json={**request, "operation_id": str(uuid4())}
        )
        assert preparation.status_code == 201, preparation.text
        preparation = preparation.json()
        validation_id = preparation["validation_id"]
        denied = await client.get(legacy + f"/mapping-validations/{validation_id}")
        assert denied.status_code == 403, denied.text
        for _ in range(8):
            if preparation["state"] == "complete":
                break
            advanced = await client.post(
                folder + f"/mapping-validations/{validation_id}/continue",
                json={
                    "expected_revision": preparation["revision"],
                    "continuation_token": preparation["continuation_token"],
                },
            )
            assert advanced.status_code == 200, advanced.text
            preparation = advanced.json()
        assert preparation["state"] == "complete", preparation
        prepared = await client.get(folder + f"/mapping-validations/{validation_id}/items")
        assert prepared.status_code == 200, prepared.text
        assert {(item["name"], item["resolved_mode"]) for item in prepared.json()["items"]} == {
            ("Guide.pdf", "document"),
            ("Forecast.xlsx", "dataset"),
        }
        request["validation_id"] = validation_id
        response = await client.post(folder + "/mapping-reviews", json=request)
        assert response.status_code == 201, response.text
        mixed = response.json()
        assert mixed["schema"] == "koinon.source-policy-operation.v2"
        legacy_preparation = await client.post(
            legacy + "/mapping-validations",
            json={
                **folder_source.request.model_dump(mode="json"),
                "operation_id": str(uuid4()),
                "mapping_id": mixed["mapping_id"],
                "expected_revision": mixed["result_policy_revision"],
            },
        )
        assert legacy_preparation.status_code == 409, legacy_preparation.text
        assert "SOURCE_API_VERSION_REQUIRED" in legacy_preparation.text
        replay = await client.post(folder + "/mapping-reviews", json=request)
        assert replay.status_code == 201 and replay.json() == mixed
        page = await client.get(folder + "/mappings")
        assert page.status_code == 200, page.text
        assert {value["schema_version"] for value in page.json()["items"]} == {1, 2}
        rejected = await client.get(legacy + "/mappings?limit=1&cursor=malformed")
        assert rejected.status_code == 409 and "SOURCE_API_VERSION_REQUIRED" in rejected.text
        assert "Guide.pdf" not in rejected.text and "items" not in rejected.json()
        detail = await client.get(legacy + f"/mappings/{old['mapping_id']}")
        assert detail.status_code == 200 and detail.json()["id"] == old["mapping_id"]
        rejected = await client.get(legacy + f"/mappings/{mixed['mapping_id']}")
        assert rejected.status_code == 409 and "SOURCE_API_VERSION_REQUIRED" in rejected.text
        detail = await client.get(folder + f"/mappings/{mixed['mapping_id']}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["can_sync"] is False and detail.json()["can_resume"] is False
        denied = await client.get(
            folder + f"/mappings/{mixed['mapping_id']}", headers={"x-test-subject": "bob"}
        )
        assert denied.status_code == 403 and "Guide.pdf" not in denied.text
        blocked = await client.post(
            folder + f"/mappings/{mixed['mapping_id']}/apply",
            json={
                "operation_id": str(uuid4()),
                "expected_revision": mixed["result_policy_revision"],
                "review_id": mixed["policy_id"],
                "review_digest": mixed["review_digest"],
            },
        )
        assert blocked.status_code == 503 and "SOURCE_PROCESSING_UNAVAILABLE" in blocked.text
        for action in ("sync", "resume"):
            blocked = await client.post(
                folder + f"/mappings/{mixed['mapping_id']}/{action}",
                json={"operation_id": str(uuid4()), "expected_revision": mixed["result_policy_revision"]},
            )
            # This reviewed folder has no accepted sync state to control.
            assert blocked.status_code == 503 and "SOURCE_UNAVAILABLE" in blocked.text
        for version, receipt, expected in ((legacy, old, 200), (folder, mixed, 200), (folder, old, 403)):
            recovered = await client.get(version + f"/operations/{receipt['operation_id']}?action=review")
            assert recovered.status_code == expected, recovered.text
            if expected == 200:
                assert recovered.json()["receipt"] == receipt
        for receipt, selection, schema_version in (
            (old, folder_source.request.model_dump(mode="json"), 1),
            (mixed, {key: value for key, value in request.items() if key != "validation_id"}, 2),
        ):
            revised = await client.post(
                folder + f"/mappings/{receipt['mapping_id']}/reviews",
                json={
                    **selection,
                    "operation_id": str(uuid4()),
                    "expected_revision": receipt["result_policy_revision"],
                },
            )
            assert revised.status_code == 201, revised.text
            assert revised.json()["schema"] == "koinon.source-policy-operation.v2"
            assert revised.json()["result_policy_revision"] == receipt["result_policy_revision"] + 1
            detail = await client.get(folder + f"/mappings/{receipt['mapping_id']}")
            assert detail.status_code == 200 and detail.json()["schema_version"] == schema_version
        recovered = await client.get(legacy + f"/operations/{old['operation_id']}?action=review")
        assert recovered.status_code == 200 and recovered.json()["receipt"] == old
