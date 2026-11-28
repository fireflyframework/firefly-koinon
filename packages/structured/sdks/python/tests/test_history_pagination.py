# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""History clients preserve old positional calls and transmit pagination."""

from uuid import UUID, uuid4

import pytest
from aiohttp import web
from flyquery_sdk import ApiClient, Configuration
from flyquery_sdk.api import (
    AgentSemanticDimensionsApi,
    AgentSemanticMetricsApi,
    SemanticDimensionsApi,
    SemanticMetricsApi,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "api_type,kind,agent",
    [
        (SemanticDimensionsApi, "dimensions", False),
        (SemanticMetricsApi, "metrics", False),
        (AgentSemanticDimensionsApi, "dimensions", True),
        (AgentSemanticMetricsApi, "metrics", True),
    ],
)
async def test_history_preserves_positional_arguments_and_pages(api_type, kind, agent):
    requests = []

    async def receive(request):
        requests.append(
            (
                request.path,
                dict(request.query),
                {key.lower(): value for key, value in request.headers.items()},
            )
        )
        # Captured from SemanticVersionRead.model_dump(mode="json").
        row = {
            "id": "00000000-0000-0000-0000-000000000001",
            "tenant_id": "fixture",
            "workspace_id": "00000000-0000-0000-0000-000000000002",
            "kind": "dimension" if kind == "dimensions" else "metric",
            "metric_id": "00000000-0000-0000-0000-000000000003",
            "version_number": 7,
            "definition_yaml": "name: revenue",
            "compiled_sql_template": None,
            "created_by": "fixture-user",
            "created_at": "2026-11-27T00:00:00Z",
        }
        return web.json_response({"items": [row], "total": 7, "limit": 2, "offset": 3})

    app = web.Application()
    app.router.add_get("/{path:.*}", receive)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        host = f"http://127.0.0.1:{runner.addresses[0][1]}"
        target, correlation = str(uuid4()), uuid4()
        identity = ["local-history-token" * 2] if agent else ["fixture", "workspace"]
        async with ApiClient(Configuration(host=host)) as client:
            api = api_type(client)
            # Timeout remains in its original positional slot.
            arguments = [target, *identity, correlation, 5.0]
            for query in ({}, {"limit": 2, "offset": 3}):
                result = await api.history(*arguments, **query)
                assert result.total == 7 and len(result.items) == 1
                row = result.items[0]
                assert row.parent_id == row.metric_id == UUID(int=3)
                assert row.version == row.version_number == 7
                assert row.id == UUID(int=1) and row.workspace_id == UUID(int=2)
                payload = row.to_dict()
                assert "parent_id" not in payload and "version" not in payload
                legacy = dict(payload)
                legacy["parent_id"] = legacy.pop("metric_id")
                legacy["version"] = legacy.pop("version_number")
                restored = type(row).from_dict(legacy)
                assert restored.metric_id == row.metric_id and restored.version_number == 7
                constructed = type(row)(**legacy)
                constructed.parent_id = UUID(int=4)
                constructed.version = 8
                assert constructed.metric_id == UUID(int=4) and constructed.version_number == 8
                assert row.kind == ("dimension" if kind == "dimensions" else "metric")
                assert row.definition_yaml == "name: revenue"
                assert row.compiled_sql_template is None
                path, actual_query, headers = requests[-1]
                tier = "agent/" if agent else ""
                assert path == f"/api/v1/{tier}semantic/{kind}/{target}/history"
                assert actual_query == {key: str(value) for key, value in query.items()}
                assert headers["x-correlation-id"] == str(correlation)
                if agent:
                    assert headers["x-agent-token"] == identity[0]
                else:
                    assert headers["x-tenant-id"] == identity[0]
                    assert headers["x-workspace-id"] == identity[1]
            assert len(requests) == 2
    finally:
        await runner.cleanup()
