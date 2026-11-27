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

"""Integration tests for agent token mint / verify / scope-gate surface."""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from flyquery import __version__

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def token_workspace() -> AsyncIterator[tuple[AsyncClient, dict[str, str]]]:
    from flyquery.main import app

    slug = f"tokens-{uuid4().hex}"
    headers = {"X-Tenant-Id": "tenant-tokens", "X-Workspace-Id": slug}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        created = await client.post("/api/v1/workspaces", json={"slug": slug, "name": "Token test"}, headers=headers)
        assert created.status_code == 201, created.text
        yield client, {**headers, "X-Workspace-Id": created.json()["id"]}


async def test_mint_token_rejects_unknown_scope(token_workspace) -> None:
    client, headers = token_workspace
    response = await client.post(
        "/api/v1/agent-tokens",
        json={"name": "bad", "scopes": ["flyquery.query:bogus"]},
        headers=headers,
    )
    assert response.status_code in (400, 422), response.text
    body = response.json()
    code = body.get("code") or body.get("error", {}).get("code", "")
    assert code.lower() in ("invalid_scope", "validation_error"), body
    errors = body.get("error", {}).get("context", {}).get("errors", [])
    assert any(error.get("type") == "invalid_scope" for error in errors), body


async def test_agent_route_requires_valid_token_and_scope(token_workspace) -> None:
    client, headers = token_workspace
    public = await client.get("/api/v1/version")
    assert public.status_code == 200, public.text
    assert public.json() == {"name": "flyquery", "version": __version__}

    path = "/api/v1/agent/version"
    missing = await client.get(path, headers=headers)
    assert missing.status_code == 401, missing.text
    for scope, expected_status in (("flyquery.datasets:read", 403), ("flyquery.audit:read", 200)):
        issued = await client.post(
            "/api/v1/agent-tokens",
            json={"name": "scope-test", "scopes": [scope], "workspace_allowlist": [headers["X-Workspace-Id"]]},
            headers=headers,
        )
        assert issued.status_code == 201, issued.text
        token = issued.json()["token"]
        assert token.startswith("agt_")
        response = await client.get(path, headers={**headers, "X-Agent-Token": token})
        assert response.status_code == expected_status, response.text
        if expected_status == 200:
            assert response.json() == public.json()
