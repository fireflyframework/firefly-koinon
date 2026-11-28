# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Folder policies remain flat and preserve the explicit API-family boundary."""

import importlib
import json

import httpx
import pytest

from koinon_sdk import KoinonClient
from koinon_sdk.client import ApiError
from koinon_sdk.source_sync import SourceControlInput


def test_versioned_validation_serializes_flat_without_legacy_mode():
    models = importlib.import_module("koinon_sdk.folder_sources")
    payload = {
        "schema_version": 2,
        "source_kind": "folder",
        "connection_id": "00000000-0000-0000-0000-000000000001",
        "drive_id": "drive",
        "root_id": "folder",
        "destination": {"workspace_id": "workspace", "project_id": "project", "parent_id": "parent"},
        "recursive": True,
        "removal_policy": "retire",
        "processing_policy": {
            "kind": "by_file_type",
            "routing_revision": "a" * 64,
            "included_formats": [".pdf", ".xlsx"],
        },
        "operation_id": "00000000-0000-0000-0000-000000000002",
    }
    value = models.VersionedMappingValidationInput.model_validate(payload)
    wire = value.model_dump(mode="json", exclude_unset=True)
    assert wire == payload
    assert "root" not in wire and "mode" not in wire


async def test_folder_methods_keep_mount_family_cursor_and_gate_errors():
    requests = []

    def handle(request):
        requests.append(request)
        if request.method == "POST":
            return httpx.Response(
                503,
                json={
                    "error": {
                        "code": "SOURCE_PROCESSING_UNAVAILABLE",
                        "message": "Folder processing is not available in this installation.",
                        "status": 503,
                        "path": request.url.path,
                        "transaction_id": "test-request",
                        "timestamp": "2026-11-13T00:00:00Z",
                    }
                },
            )
        if "/api/v1/" in request.url.path:
            return httpx.Response(409, json={"code": "SOURCE_API_VERSION_REQUIRED", "message": "Use v2"})
        return httpx.Response(200, json={"items": [], "next_cursor": None})

    async with KoinonClient(
        "https://example.test/mount/api/v1",
        token_provider=lambda: "inert",
        transport=httpx.MockTransport(handle),
    ) as client:
        page = await client.folder_source_mappings("tenant/a", cursor="family2/opaque", limit=7)
        assert page.items == [] and page.next_cursor is None
        with pytest.raises(ApiError) as conflict:
            await client.source_mappings("tenant/a")
        assert conflict.value.status == 409
        with pytest.raises(ApiError) as unavailable:
            await client.folder_sync_source_mapping(
                "tenant/a",
                "mapping/a",
                SourceControlInput(operation_id="00000000-0000-0000-0000-000000000002", expected_revision=1),
            )
        assert unavailable.value.status == 503
        assert unavailable.value.code == "SOURCE_PROCESSING_UNAVAILABLE"
    assert (
        requests[0].url.raw_path
        == b"/mount/api/v2/tenants/tenant%2Fa/content-sources/mappings?limit=7&cursor=family2%2Fopaque"
    )
    assert "/api/v1/" in requests[1].url.path
    assert requests[2].url.path.endswith("/api/v2/tenants/tenant/a/content-sources/mappings/mapping/a/sync")
    assert json.loads(requests[2].content)["expected_revision"] == 1


def test_folder_receipt_preserves_versioned_discriminant_and_null():
    from pydantic import TypeAdapter

    from koinon_sdk.folder_sources import FolderOperationReceipt

    wire = {
        "kind": "policy",
        "receipt": {
            "schema": "koinon.source-policy-operation.v2",
            "receipt_id": "receipt",
            "operation_id": "operation",
            "action": "review",
            "mapping_id": "mapping",
            "policy_id": "policy",
            "expected_policy_revision": None,
            "result_policy_revision": 1,
            "review_digest": "a" * 64,
            "review_expires_at": "2026-11-13T00:00:00Z",
            "disposition": "reviewed",
        },
    }
    adapter = TypeAdapter(FolderOperationReceipt)
    assert adapter.dump_python(adapter.validate_python(wire), mode="json", by_alias=True) == wire


async def test_paused_folder_verification_uses_scoped_routes_and_separate_receipts():
    from koinon_sdk.folder_sources import FolderExistingPolicyReviewInput
    from koinon_sdk.source_sync import SourcePolicyApplyInput

    operation = "00000000-0000-0000-0000-000000000001"
    selected = FolderExistingPolicyReviewInput.model_validate(
        {
            "schema_version": 2,
            "source_kind": "folder",
            "operation_id": operation,
            "validation_id": operation,
            "expected_revision": 2,
            "connection_id": "connection",
            "drive_id": "drive",
            "root_id": "folder",
            "recursive": True,
            "removal_policy": "retire",
            "destination": {"workspace_id": "workspace", "project_id": "project", "parent_id": "parent"},
            "processing_policy": {
                "kind": "by_file_type",
                "routing_revision": "a" * 64,
                "included_formats": [".pdf"],
            },
        }
    )
    applied = SourcePolicyApplyInput(
        operation_id=operation, expected_revision=2, review_id="review", review_digest="b" * 64
    )
    timestamp = "2026-11-20T12:00:00Z"
    status = {
        "operation_id": operation,
        "state": "verifying",
        "verified": 1,
        "failed": 0,
        "total": 2,
        "sealed": True,
        "updated_at": timestamp,
        "expires_at": timestamp,
    }
    receipt = {
        "receipt_id": "receipt",
        "operation_id": operation,
        "mapping_id": "folder",
        "policy_id": "policy",
        "review_digest": "b" * 64,
        "expected_policy_revision": 2,
        "result_policy_revision": 3,
        "review_expires_at": timestamp,
    }
    seen = []

    def serve(request):
        suffix = request.url.path.rsplit("/", 1)[-1]
        seen.append(
            (request.method, request.url.raw_path, json.loads(request.content) if request.content else None)
        )
        if suffix == "items":
            return httpx.Response(
                200, json={"items": [{"object_id": None, "state": "checking"}], "next_cursor": None}
            )
        if suffix in {"review", "apply"}:
            return httpx.Response(
                201 if suffix == "review" else 200,
                json={
                    **receipt,
                    "action": suffix,
                    "disposition": "reviewed" if suffix == "review" else "accepted",
                },
            )
        return httpx.Response(202 if suffix == "upgrade-operations" else 200, json=status)

    async with KoinonClient(
        "https://example.test/mount/api/v1",
        token_provider=lambda: "inert",
        transport=httpx.MockTransport(serve),
    ) as client:
        mapping = ("tenant/a", "mapping/b")
        key = (*mapping, operation)
        assert str((await client.start_folder_upgrade(*mapping, selected)).operation_id) == operation
        assert (await client.folder_upgrade_status(*key)).verified == 1
        assert (await client.folder_upgrade_items(*key, limit=7, cursor="page/x")).items[0].object_id is None
        await client.cancel_folder_upgrade(*key)
        await client.renew_folder_upgrade(*key, selected)
        assert (await client.review_folder_upgrade(*key, selected)).disposition == "reviewed"
        assert (await client.apply_folder_upgrade(*key, applied)).disposition == "accepted"
    root = b"/mount/api/v2/tenants/tenant%2Fa/content-sources/mappings/mapping%2Fb/upgrade-operations"
    path = root + b"/" + operation.encode("ascii")
    body = selected.model_dump(mode="json", by_alias=True, exclude_unset=True)
    assert seen == [
        ("POST", root, body),
        ("GET", path, None),
        ("GET", path + b"/items?limit=7&cursor=page%2Fx", None),
        ("POST", path + b"/cancel", None),
        ("POST", path + b"/renew", body),
        ("POST", path + b"/review", body),
        ("POST", path + b"/apply", applied.model_dump(mode="json", by_alias=True, exclude_unset=True)),
    ]


def test_folder_review_decodes_missing_embedding_roles_and_older_responses():
    from pathlib import Path

    from pydantic import ValidationError

    from koinon_sdk.folder_sources import FolderReviewPage

    path = Path(__file__).resolve().parents[2] / "contract" / "fixtures.json"
    fixtures = json.loads(path.read_text())["fixtures"]
    # The v2 read endpoint can also return existing single-mode folder reviews.
    wire = {
        **fixtures["FolderReviewPage"],
        "normalized_policy": fixtures["MappingReviewInput"],
        "validation_id": None,
        "items": [],
    }
    older = {key: value for key, value in wire.items() if key != "missing_processing_roles"}
    assert FolderReviewPage.model_validate(older).missing_processing_roles == []
    missing = FolderReviewPage.model_validate({**older, "missing_processing_roles": ["structured.embedding"]})
    assert missing.missing_processing_roles == ["structured.embedding"]
    with pytest.raises(ValidationError):
        FolderReviewPage.model_validate({**older, "missing_processing_roles": ["unknown.role"]})
