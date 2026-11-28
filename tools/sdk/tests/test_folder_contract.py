# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Inherited v2 endpoints must retain their declaring source and typed mappings."""

import ast
import importlib.util
from pathlib import Path


def test_inherited_controls_use_folder_prefix_and_legacy_declaration():
    root = Path(__file__).resolve().parents[3]
    spec = importlib.util.spec_from_file_location(
        "folder_contract", root / "tools/sdk/folder_contract.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    paths = [
        root / "backend/src/koinon/integrations/content_sources" / name
        for name in ("mapping_api.py", "mapping_v2_api.py")
    ]
    classes = {
        node.name: (node, path)
        for path in paths
        for node in ast.parse(path.read_text()).body
        if isinstance(node, ast.ClassDef)
    }
    folder, path = classes["FolderMappingController"]
    methods = module.routed_methods(folder, path, classes)
    inherited, declaration, owner = methods["pause"]
    assert owner == "SourceMappingController"
    assert declaration.name == "mapping_api.py"
    assert inherited.name == "pause"
    own, declaration, owner = methods["get"]
    assert owner == "FolderMappingController"
    assert ast.unparse(own.returns) == "VersionedMappingOutput"
    assert declaration.name == "mapping_v2_api.py"


def test_sdk_decodes_actual_server_receipt_and_flat_validation(monkeypatch):
    root = Path(__file__).resolve().parents[3]
    monkeypatch.syspath_prepend(str(root / "sdk/python/src"))
    monkeypatch.syspath_prepend(str(root / "backend/src"))
    from koinon.integrations.content_sources import mapping_v2_dtos as server
    from koinon_sdk import folder_sources as sdk
    from pydantic import TypeAdapter

    receipt = server.FolderPolicyReceipt(
        receipt=server.FolderPolicyOperationOutput(
            receipt_id="receipt",
            operation_id="operation",
            action="review",
            mapping_id="mapping",
            policy_id="policy",
            expected_policy_revision=None,
            result_policy_revision=1,
            review_digest="a" * 64,
            review_expires_at="2026-11-13T00:00:00Z",
            disposition="reviewed",
        )
    )
    wire = receipt.model_dump(mode="json", by_alias=False)
    adapter = TypeAdapter(sdk.FolderOperationReceipt)
    assert (
        adapter.dump_python(adapter.validate_python(wire), mode="json", by_alias=True)
        == wire
    )

    value = server.VersionedMappingValidationInput.model_validate(
        {
            "schema_version": 2,
            "source_kind": "folder",
            "connection_id": "connection",
            "drive_id": "drive",
            "root_id": "root",
            "recursive": True,
            "removal_policy": "retire",
            "destination": {
                "workspace_id": "workspace",
                "project_id": "project",
                "parent_id": "parent",
            },
            "processing_policy": {
                "kind": "by_file_type",
                "routing_revision": "a" * 64,
                "included_formats": [".pdf", ".xlsx"],
            },
            "operation_id": "00000000-0000-0000-0000-000000000001",
        }
    )
    wire = value.model_dump(mode="json", exclude_unset=True)
    assert (
        sdk.VersionedMappingValidationInput.model_validate(wire).model_dump(
            mode="json", exclude_unset=True
        )
        == wire
    )


def test_sdk_retains_actual_per_file_routes_and_unavailable_reason(monkeypatch):
    root = Path(__file__).resolve().parents[3]
    monkeypatch.syspath_prepend(str(root / "sdk/python/src"))
    monkeypatch.syspath_prepend(str(root / "backend/src"))
    from koinon.integrations.content_sources import mapping_v2_dtos as server
    from koinon_sdk import folder_sources as sdk

    items = []
    for filename, mode, reason in (
        ("report.pdf", "document", None),
        ("table.xlsx", "dataset", None),
        ("unknown.bin", None, "unsupported_format"),
    ):
        items.append(
            server.FolderValidationItem(
                item_id=filename,
                name=filename,
                kind="file",
                version="v1",
                filename=filename,
                export_mime=None,
                reason=reason,
                relative_path=[filename],
                destination_relative_path=[filename],
                size_bytes=None,
                collision="none",
                action="skip" if reason else "create",
                resolved_mode=mode,
                resolved_format=None if reason else "." + filename.rsplit(".", 1)[1],
                processing_revision=None if reason else "a" * 64,
            )
        )
    page = server.FolderValidationItemPage(
        validation_id="00000000-0000-0000-0000-000000000001",
        revision=1,
        items=items,
        visible_count=3,
        next_cursor="opaque-v2",
        total=None,
    )
    wire = page.model_dump(mode="json")
    decoded = sdk.FolderValidationItemPage.model_validate(wire)
    assert [item.resolved_mode for item in decoded.items] == [
        "document",
        "dataset",
        None,
    ]
    assert decoded.items[2].reason == "unsupported_format"
    assert decoded.next_cursor == "opaque-v2" and decoded.total is None
    assert decoded.model_dump(mode="json") == wire


def test_upgrade_operations_keep_method_body_and_response_contract():
    import json

    root = Path(__file__).resolve().parents[3]
    operations = json.loads((root / "sdk/contract/operations.json").read_text())[
        "operations"
    ]
    prefix = "/api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/upgrade-operations"
    actual = {
        (op["method"], op["path"].removeprefix(prefix)): (
            op["request_schema"],
            op["response_schema"],
        )
        for op in operations
        if op["path"].startswith(prefix)
    }
    request = "FolderExistingPolicyReviewInput"
    status = "FolderUpgradeOutput"
    receipt = "FolderPolicyOperationOutput"
    assert actual == {
        ("POST", ""): (request, status),
        ("GET", "/{operation_id}"): (None, status),
        ("GET", "/{operation_id}/items"): (None, "FolderUpgradeItemsOutput"),
        ("POST", "/{operation_id}/cancel"): (None, status),
        ("POST", "/{operation_id}/renew"): (request, status),
        ("POST", "/{operation_id}/review"): (request, receipt),
        ("POST", "/{operation_id}/apply"): ("SourcePolicyApplyInput", receipt),
    }


def test_verification_fixtures_round_trip_through_the_server_and_sdk(monkeypatch):
    import json
    root = Path(__file__).resolve().parents[3]
    monkeypatch.syspath_prepend(str(root / "sdk/python/src"))
    monkeypatch.syspath_prepend(str(root / "backend/src"))
    from koinon.integrations.content_sources import folder_upgrade_api as server
    from koinon_sdk import folder_upgrades as sdk

    fixtures = json.loads((root / "sdk/contract/fixtures.json").read_text())["fixtures"]
    for model in ("FolderUpgradeOutput", "FolderUpgradeItemsOutput"):
        wire = fixtures[model]
        parsed = getattr(server, model).model_validate(wire).model_dump(mode="json")
        assert getattr(sdk, model).model_validate(wire).model_dump(mode="json") == parsed
