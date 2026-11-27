# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Installed clients expose JSON without changing existing void callers."""

import inspect
import json
from uuid import UUID

import pytest
from aiohttp import web
from flyquery_sdk import ApiClient, Configuration
from flyquery_sdk.api import AgentVersionApi, VersionApi, WorkspacesApi
from flyquery_sdk.api_response import ApiResponse
from flyquery_sdk.exceptions import ApiException


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "api_type,legacy,accessor,path,method,status,identity,payload",
    [
        (
            VersionApi,
            "version",
            "version_read",
            "/api/v1/version",
            "GET",
            200,
            ["tenant", "workspace"],
            {"name": "flyquery", "version": "26.11.4"},
        ),
        (
            AgentVersionApi,
            "version",
            "version_read",
            "/api/v1/agent/version",
            "GET",
            200,
            ["synthetic-agent-token-for-local-test"],
            {"name": "flyquery", "version": "26.11.4"},
        ),
        (
            WorkspacesApi,
            "purge",
            "purge_accepted",
            "/api/v1/workspaces/00000000-0000-0000-0000-000000000002:purge",
            "DELETE",
            202,
            [str(UUID(int=2)), "tenant", "workspace"],
            {"status": "accepted", "tombstone_expires_at": "+30d"},
        ),
    ],
)
async def test_json_accessors_preserve_legacy_calls(
    api_type, legacy, accessor, path, method, status, identity, payload
):
    requests = []
    response_status = status
    # Open object responses must retain unknown nested fields and null values.
    payload = {**payload, "extra": {"ready": True, "values": [1, None]}}

    async def receive(request):
        requests.append(
            (request.method, request.path, {key.lower(): value for key, value in request.headers.items()})
        )
        return web.json_response(payload, status=response_status, headers={"X-Result": "preserved"})

    app = web.Application()
    app.router.add_route(method, path, receive)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        host = f"http://127.0.0.1:{runner.addresses[0][1]}"
        async with ApiClient(Configuration(host=host)) as client:
            api = api_type(client)
            correlation = UUID(int=3)
            arguments = [*identity, correlation]
            if legacy == "purge":
                arguments.append("synthetic-purge-key")
            # All transport options retain their original positional slots.
            arguments.extend([5.0, None, None, {"X-Consumer": "external"}, 0])
            assert inspect.signature(getattr(api, legacy)).return_annotation is None
            assert (
                inspect.signature(getattr(api, legacy + "_with_http_info")).return_annotation
                == ApiResponse[None]
            )
            assert await getattr(api, legacy)(*arguments) is None
            old_info = await getattr(api, legacy + "_with_http_info")(*arguments)
            assert old_info.data is None and old_info.status_code == status
            assert old_info.headers["X-Result"] == "preserved"
            assert json.loads(old_info.raw_data) == payload
            assert callable(getattr(api, accessor, None)), "The JSON response accessor must be public"
            assert await getattr(api, accessor)(*arguments) == payload
            info = await getattr(api, accessor + "_with_http_info")(*arguments)
            assert info.data == payload and info.status_code == status
            assert info.headers["X-Result"] == "preserved"
            for name in (legacy, accessor):
                raw = await getattr(api, name + "_without_preload_content")(*arguments)
                assert raw.status == status and raw.headers["X-Result"] == "preserved"
                assert await raw.json() == payload
                raw.release()
            assert len(requests) == 6
            for actual_method, actual_path, headers in requests:
                assert (actual_method, actual_path) == (method, path)
                assert headers["x-correlation-id"] == str(correlation)
                assert headers["x-consumer"] == "external"
                if api_type is AgentVersionApi:
                    assert headers["x-agent-token"] == identity[0]
                else:
                    assert headers["x-tenant-id"] == "tenant"
                    assert headers["x-workspace-id"] == "workspace"
                if legacy == "purge":
                    assert headers["idempotency-key"] == "synthetic-purge-key"
            response_status = 403
            for name in (legacy, accessor, legacy + "_with_http_info", accessor + "_with_http_info"):
                with pytest.raises(ApiException) as error:
                    await getattr(api, name)(*arguments)
                assert error.value.status == 403
                assert error.value.headers["X-Result"] == "preserved"
    finally:
        await runner.cleanup()
