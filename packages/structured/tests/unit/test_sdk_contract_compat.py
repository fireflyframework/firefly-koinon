# Copyright 2024-2026 Firefly Software Foundation
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from copy import deepcopy
from pathlib import Path

import pytest


@pytest.fixture
def project(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    from sdk_contract_compat import project_sdk_contract

    return project_sdk_contract


@pytest.fixture
def live():
    from flyquery.main import app

    return deepcopy(app.openapi())


AUDIT = "/api/v1/audit-events"
AGENT = "/api/v1/agent/version"
DATASET = "/api/v1/agent/datasets/{dataset_id}"
PAGE = "Paginated_AuditEventRead_"
COST = "CostEventRead"


def test_projection_is_pure_and_preserves_client_and_server_contracts(live, project):
    before = deepcopy(live)
    result = project(live)
    assert project(live) == result
    assert before == live
    schemas = result["components"]["schemas"]
    endpoint = result["paths"][AUDIT]["get"]
    assert endpoint["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/Paginated[AuditEventRead]"
    }
    assert schemas["Paginated[AuditEventRead]"] == live["components"]["schemas"][PAGE]
    assert schemas["AuditEventRead"]["properties"]["id"]["format"] == "uuid"
    assert schemas[COST]["properties"]["cost_cents"]["anyOf"] == [{"type": "number"}, {"type": "string"}]
    assert live["components"]["schemas"][COST]["properties"]["cost_cents"]["type"] == "string"
    assert result["paths"][DATASET]["get"]["operationId"] == "read"
    assert result["paths"][DATASET]["get"]["parameters"][0]["schema"] == {"type": "string"}
    dates = [p["schema"] for p in endpoint["parameters"] if p.get("name") in ("date_from", "date_to")]
    assert dates == [{"type": "string", "default": None}] * 2
    for path, method, status in (
        (AGENT, "get", "200"),
        ("/api/v1/version", "get", "200"),
        ("/api/v1/workspaces/{workspace_id}:purge", "delete", "202"),
    ):
        assert (
            result["paths"][path][method]["responses"][status]["content"]
            == (live["paths"][path][method]["responses"][status]["content"])
        )


@pytest.mark.parametrize(
    ("pointer", "value"),
    [
        (
            ("paths", AGENT, "get", "responses", "200", "content", "application/json", "schema"),
            {"type": "array"},
        ),
        (("paths", AGENT, "get", "responses", "418"), {"description": "New status"}),
        (("paths", DATASET, "get", "parameters", 0, "required"), False),
        (("paths", DATASET, "get", "parameters", 0, "schema", "maxLength"), 36),
        (("components", "securitySchemes", "AgentToken", "name"), "Other-Token"),
        (("paths", AGENT, "get", "security"), []),
        (("components", "schemas", COST, "properties", "model", "readOnly"), True),
        (("paths", AGENT, "get", "description"), "Updated endpoint description"),
        (("info", "version"), "new-version"),
        (
            (
                "paths",
                AGENT,
                "get",
                "responses",
                "200",
                "content",
                "application/json",
                "schema",
                "additionalProperties",
            ),
            1,
        ),
    ],
)
def test_contract_drift_remains_visible(live, project, pointer, value):
    expected = project(live)
    node = live
    for key in pointer[:-1]:
        node = node[key]
    node[pointer[-1]] = value
    actual = project(live)
    from sdk_contract_compat import verify_sdk_snapshot

    with pytest.raises(ValueError, match="SDK contract drift"):
        verify_sdk_snapshot(live, expected)
    node = actual
    for key in pointer:
        node = node[key]
    assert node == value


@pytest.mark.parametrize(
    ("kind", "diagnostic"),
    [
        ("missing-path", "/paths/~1api~1v1~1agent~1datasets~1{dataset_id}"),
        ("operation", "/operationId"),
        ("format", "/schema/format"),
        ("schema-shape", "/parameters/0/schema"),
        ("duplicate-parameter", "/parameters"),
        ("new-parameter", "/parameters"),
        ("cost", "/properties/cost_cents"),
        ("collision", "/schemas/Paginated[AuditEventRead]"),
        ("method-collision", "/operationId"),
        ("dangling", "/properties/items/items/$ref"),
        ("request-cost", "/requestBody"),
    ],
)
def test_stale_mappings_fail_at_their_pointer(live, project, kind, diagnostic):
    op = live["paths"][DATASET]["get"]
    schemas = live["components"]["schemas"]
    if kind == "missing-path":
        del live["paths"][DATASET]
    elif kind == "operation":
        op["operationId"] = "different"
    elif kind == "format":
        op["parameters"][0]["schema"]["format"] = "uri"
    elif kind == "schema-shape":
        op["parameters"][0]["schema"] = None
    elif kind == "duplicate-parameter":
        op["parameters"].append(op["parameters"][0])
    elif kind == "new-parameter":
        op["parameters"].append({"in": "query", "name": "added", "schema": {"type": "string"}})
    elif kind == "cost":
        schemas[COST]["properties"]["cost_cents"]["maxLength"] = 12
    elif kind == "collision":
        schemas["Paginated[AuditEventRead]"] = {"type": "array"}
    elif kind == "method-collision":
        live["paths"]["/new"] = {"get": {"tags": ["AgentDatasets"], "operationId": "read"}}
    elif kind == "dangling":
        schemas[PAGE]["properties"]["items"]["items"]["$ref"] = "#/components/schemas/Missing"
    elif kind == "request-cost":
        op["requestBody"] = {
            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/" + COST}}}
        }
    with pytest.raises(ValueError) as exc:
        project(live)
    assert diagnostic in str(exc.value)


def test_new_operations_and_literal_data_keep_the_live_representation(live, project):
    literal = {"$ref": "#/components/schemas/" + PAGE}
    op = deepcopy(live["paths"][DATASET]["get"])
    op.update(operationId="newRoute", tags=["New"])
    op["x-document"] = {"schema": literal}
    schema = op["responses"]["200"]["content"]["application/json"]["schema"]
    schema["examples"] = [literal]
    live["paths"]["/new"] = {"get": op}
    live["paths"]["x-value"] = None
    paths = project(live)["paths"]
    assert paths["/new"]["get"] == op
    assert paths["x-value"] is None


def test_history_parameter_order_and_tag_metadata_are_stable(live, project):
    path = "/api/v1/agent/semantic/dimensions/{dimension_id}/history"
    op = live["paths"][path]["get"]
    live["tags"].reverse()
    op["parameters"].reverse()
    projected = project(live)
    actual = projected["paths"][path]["get"]["parameters"]
    assert [param.get("name") or param["$ref"] for param in actual] == [
        "dimension_id",
        "#/components/parameters/AgentTokenHeader",
        "#/components/parameters/CorrelationIdHeader",
        "limit",
        "offset",
    ]
    assert projected["tags"] == sorted(live["tags"], key=lambda tag: tag["name"])


def test_snapshot_command_replaces_stale_output_with_reproducible_client_contract(tmp_path, monkeypatch):
    import json

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    import openapi_snapshot

    # The command writes beside its package. Give it a disposable output root
    # while exercising the same entry point used by task openapi-snapshot.
    monkeypatch.setattr(openapi_snapshot, "__file__", str(tmp_path / "scripts" / "openapi_snapshot.py"))
    snapshot = tmp_path / "openapi.json"
    generated = []
    for stale in ("{}", "invalid input"):
        snapshot.write_text(stale)
        openapi_snapshot.main()
        generated.append(snapshot.read_bytes())
    assert generated[0] == generated[1]
    spec = json.loads(generated[0])
    assert spec["paths"][DATASET]["get"]["operationId"] == "read"
    assert "Paginated[AuditEventRead]" in spec["components"]["schemas"]
    assert spec["paths"][AGENT]["get"]["responses"]["200"]["content"]["application/json"]["schema"] == {
        "type": "object",
        "additionalProperties": True,
    }
