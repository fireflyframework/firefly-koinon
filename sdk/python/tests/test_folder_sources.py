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
