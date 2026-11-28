# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
from test_http_contract import bearer as bearer
from test_http_contract import client as client
from test_http_contract import enable_knowledge_routes as enable_knowledge_routes


def test_unbound_workspace_defaults_to_disabled_and_rejects_unprivileged_changes(client):
    workspace = client.workspace_id
    path = f"/api/v1/tenants/north/workspaces/{workspace}/knowledge/query-access"
    denied = client.put(
        path, headers=bearer("viewer"), json={"allow_direct_sql": True, "expected_revision": 0}
    )
    assert denied.status_code == 403, denied.text
    initial = client.get(path, headers=bearer())
    assert initial.status_code == 200, initial.text
    assert initial.json() == {
        "tenant_id": "north",
        "workspace_id": workspace,
        "allow_direct_sql": False,
        "revision": 0,
    }
    same = client.put(path, headers=bearer(), json={"allow_direct_sql": False, "expected_revision": 0})
    assert same.status_code == 200 and same.json() == initial.json()
    denied = client.get(path.replace("/north/", "/south/"), headers=bearer())
    assert denied.status_code == 403, denied.text
    invalid = client.put(path, headers=bearer(), json={"allow_direct_sql": "true", "expected_revision": 0})
    assert invalid.status_code == 422
