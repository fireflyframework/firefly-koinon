# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
from pyfly.container import service
from pyfly.data.relational.sqlalchemy import transactional

from koinon.catalog.errors import AccessDenied
from koinon.knowledge.query_access.ports import QueryPolicy, WorkspaceQueryPolicyPort
from koinon.knowledge.service import KnowledgeFacade
from koinon.organization_knowledge.dtos import WorkspaceQueryAccess, WorkspaceQueryAccessInput


@service(name="knowledge.workspace_query_access")
class WorkspaceQueryAccessService:
    def __init__(self, knowledge: KnowledgeFacade, policies: WorkspaceQueryPolicyPort):
        self.knowledge, self.policies = knowledge, policies

    async def _binding(self, actor, tenant, workspace, *, create=False):
        catalog = self.knowledge.catalog
        await catalog.authorize(actor, tenant, "settings:write", workspace)
        entry = await catalog.get(actor, tenant, workspace)
        if entry.kind != "workspace" or entry.status == "archived" or entry.workspace_id != workspace:
            raise AccessDenied("Select an active workspace", code="ACCESS_DENIED")
        if catalog.restriction:
            grant = await catalog.restriction.grant(actor)
            if grant is not None and grant.asset_ids is not None:
                raise AccessDenied("Workspace administration requires workspace access", code="ACCESS_DENIED")
            await catalog.restriction.resource(actor, entry, write=True)
        bindings = self.knowledge.bindings
        if not await bindings.find_all(tenant_id=tenant, catalog_id=workspace, domain="structured"):
            if not create:
                return None
            await self.knowledge._workspace(actor, tenant, entry, "structured")
        return await self.knowledge.direct_sql_binding(tenant, entry)

    @staticmethod
    def _view(tenant, workspace, policy):
        return WorkspaceQueryAccess(
            tenant_id=tenant,
            workspace_id=workspace,
            allow_direct_sql=policy.enabled,
            revision=policy.revision,
        )

    async def get(self, actor, tenant, workspace):
        native = await self._binding(actor, tenant, workspace)
        policy = await self.policies.read(actor, tenant, native) if native else QueryPolicy(False, 0)
        return self._view(tenant, workspace, policy)

    @transactional
    async def _prepare(self, actor, tenant, workspace, body):
        await self.knowledge.catalog.authorize(actor, tenant, "settings:write", workspace)
        await self.knowledge.catalog._lock_tenant(tenant)
        native = await self._binding(actor, tenant, workspace)
        if native is not None:
            return native
        if not QueryPolicy(False, 0).change(body.allow_direct_sql, body.expected_revision):
            return None
        # Commit the canonical binding before its native workspace can be enabled.
        return await self._binding(actor, tenant, workspace, create=True)

    async def update(self, actor, tenant, workspace, body: WorkspaceQueryAccessInput):
        native = await self._prepare(actor, tenant, workspace, body)
        if native is None:
            return self._view(tenant, workspace, QueryPolicy(False, 0))
        return await self._change(actor, tenant, workspace, native, body)

    @transactional
    async def _change(self, actor, tenant, workspace, native, body):
        await self.knowledge.catalog._lock_tenant(tenant)
        if native != await self._binding(actor, tenant, workspace):
            raise AccessDenied("Structured workspace binding changed", code="BINDING_SCOPE_MISMATCH")
        policy = await self.policies.update(
            actor, tenant, workspace, native, body.allow_direct_sql, body.expected_revision
        )
        return self._view(tenant, workspace, policy)
