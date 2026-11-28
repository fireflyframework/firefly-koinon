# Copyright 2024-2026 Firefly Software Foundation
# Modifications Copyright 2026 Firefly Software Foundation
# Modifications Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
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

"""Direct SQL execution REST controller.

``/api/v1/sql:execute`` — execute raw SQL directly against the dataset's
Parquet snapshot, bypassing the agent pipeline entirely. Gated behind the
workspace flag ``allow_direct_sql=true``.

Path conventions:
* ``POST /api/v1/sql:execute``        -- sync execution (AST → scope → DuckDB)
* ``POST /api/v1/sql:execute/stream`` -- SSE stream (ast_classified → executed → final)
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from pyfly.container import rest_controller
from pyfly.web import Body, Valid, post_mapping, request_mapping
from starlette.requests import Request
from starlette.responses import StreamingResponse

from flyquery.core.services.execution.direct_sql import DirectSqlContext, DirectSqlDisabled, DirectSqlService
from flyquery.core.services.query.provenance import reject_product_legacy, request_context
from flyquery.interfaces.sql_execute import SqlExecuteRequest, SqlExecuteResponse
from flyquery.web.conventions import FireflyHTTPException, InvalidRequest, tenant_context_from_request


class DirectSqlForbidden(FireflyHTTPException):
    status = 403
    code = "direct_sql_forbidden"
    title = "Direct SQL execution is not enabled for this workspace"


def _sse_frame(event: str, payload: Any) -> bytes:
    """Format one SSE frame."""
    return f"event: {event}\ndata: {json.dumps(payload, default=str)}\n\n".encode()


def _parse_workspace_id(s: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(s))
    except (ValueError, AttributeError) as exc:
        raise InvalidRequest(f"workspace_id {s!r} is not a valid UUID") from exc


@rest_controller(name="structured.SqlExecuteController")
@request_mapping("/api/v1")
class SqlExecuteController:
    """REST adapter for governed direct SQL execution."""

    def __init__(self, direct_sql: DirectSqlService) -> None:
        self._direct_sql = direct_sql

    @post_mapping("/sql:execute")
    async def execute(
        self,
        http_request: Request,
        body: Valid[Body[SqlExecuteRequest]],
    ) -> SqlExecuteResponse:
        """Execute a SQL statement directly against the workspace's dataset Parquet.

        Requires the workspace flag ``allow_direct_sql=true``. The SQL is
        AST-classified and scope-checked; the agent pipeline is skipped.

        :param http_request: Starlette request
        :param body: validated SqlExecuteRequest
        :return: SqlExecuteResponse with preview rows and execution metadata
        :raises DirectSqlForbidden: when workspace.allow_direct_sql is False
        """
        reject_product_legacy()
        ctx = request_context(http_request) or tenant_context_from_request(http_request)
        context = DirectSqlContext(ctx.tenant_id, _parse_workspace_id(ctx.workspace_id), ctx.actor)
        try:
            return await self._direct_sql.execute(context, body)
        except DirectSqlDisabled as error:
            raise DirectSqlForbidden(str(error)) from error

    @post_mapping("/sql:execute/stream")
    async def execute_stream(
        self,
        http_request: Request,
        body: Valid[Body[SqlExecuteRequest]],
    ) -> StreamingResponse:
        """Execute SQL and stream progress as Server-Sent Events.

        Event sequence:
        1. ``ast_classified`` — AST result + scope check outcome
        2. ``executed``       — DuckDB result
        3. ``final``          — full SqlExecuteResponse JSON

        :param http_request: Starlette request
        :param body: validated SqlExecuteRequest
        :return: StreamingResponse with ``text/event-stream``
        """
        ctx = tenant_context_from_request(http_request)
        workspace_id = _parse_workspace_id(ctx.workspace_id)

        return StreamingResponse(
            self._stream_events(
                ctx=ctx,
                workspace_id=workspace_id,
                request=body,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    async def _stream_events(
        self,
        *,
        ctx: Any,
        workspace_id: uuid.UUID,
        request: SqlExecuteRequest,
    ) -> AsyncIterator[bytes]:
        reject_product_legacy()
        context = DirectSqlContext(ctx.tenant_id, workspace_id, ctx.actor)
        try:
            async for event, payload in self._direct_sql.events(ctx=context, request=request):
                yield _sse_frame(event, payload)
        except DirectSqlDisabled as error:
            raise DirectSqlForbidden(str(error)) from error
