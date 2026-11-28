# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
from pyfly.container import rest_controller
from pyfly.web import Body, PathVar, Valid, get_mapping, put_mapping, request_mapping
from starlette.requests import Request

from koinon.knowledge.query_access.service import WorkspaceQueryAccessService
from koinon.organization_knowledge.dtos import WorkspaceQueryAccess, WorkspaceQueryAccessInput
from koinon.security.identity import identity_from_request


@rest_controller(name="knowledge.workspace_query_access_controller")
@request_mapping("/api/v1/tenants/{tenant_id}/workspaces/{workspace_id}/knowledge/query-access")
class WorkspaceQueryAccessController:
    def __init__(self, settings: WorkspaceQueryAccessService):
        self.settings = settings

    @get_mapping("")
    async def get(
        self, tenant_id: PathVar[str], workspace_id: PathVar[str], request: Request
    ) -> WorkspaceQueryAccess:
        return await self.settings.get(identity_from_request(request).subject, tenant_id, workspace_id)

    @put_mapping("")
    async def update(
        self,
        tenant_id: PathVar[str],
        workspace_id: PathVar[str],
        body: Valid[Body[WorkspaceQueryAccessInput]],
        request: Request,
    ) -> WorkspaceQueryAccess:
        return await self.settings.update(
            identity_from_request(request).subject, tenant_id, workspace_id, body
        )
