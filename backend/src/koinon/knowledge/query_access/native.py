# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
from contextlib import asynccontextmanager
from uuid import UUID

from flyquery.models.entities.ops import AuditEvent
from pyfly.container import repository
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.transaction import TransactionTemplate, current_unit_of_work, infrastructure_unit
from pyfly.kernel import ServiceUnavailableException
from sqlalchemy import BigInteger, Boolean, String, Uuid, column, func, insert, select, table, text, update
from sqlalchemy.exc import SQLAlchemyError

from koinon.catalog.errors import AccessDenied
from koinon.knowledge.adapters import native_scope
from koinon.knowledge.query_access.ports import QueryPolicy, WorkspaceQueryPolicyPort

# The product migration extends the standalone table with an access revision.
workspaces = table(
    "flyquery_workspaces",
    column("id", Uuid),
    column("tenant_id", String),
    column("status", String),
    column("allow_direct_sql", Boolean),
    column("direct_sql_revision", BigInteger),
    column("updated_at"),
)


@asynccontextmanager
async def policy_storage():
    try:
        yield
    except SQLAlchemyError as error:
        raise ServiceUnavailableException(
            "Workspace query access storage is unavailable", code="WORKSPACE_QUERY_ACCESS_UNAVAILABLE"
        ) from error


@repository(name="knowledge.workspace_query_policy")
class NativeWorkspaceQueryPolicy(WorkspaceQueryPolicyPort):
    def __init__(self, datasources: DataSourceRegistry):
        self.datasources = datasources

    @staticmethod
    def scope(tenant, native_workspace):
        return (
            workspaces.c.tenant_id == tenant,
            workspaces.c.id == UUID(native_workspace),
            workspaces.c.status == "ACTIVE",
        )

    @staticmethod
    def statement(scope):
        return select(workspaces.c.allow_direct_sql, workspaces.c.direct_sql_revision).where(*scope)

    @staticmethod
    async def policy(session, statement):
        row = (await session.execute(statement)).one_or_none()
        if row is None:
            raise AccessDenied("Structured workspace is unavailable", code="BINDING_UNAVAILABLE")
        return QueryPolicy(*row)

    @policy_storage()
    async def read(self, actor, tenant, native_workspace):
        with native_scope("structured", tenant, native_workspace, actor):
            async with TransactionTemplate(
                self.datasources.get("structured"), read_from_primary=True, read_only=True
            ).transaction() as unit:
                if unit is None:
                    raise ServiceUnavailableException(
                        "Workspace query access requires a read transaction", code="QUERY_UNIT_INVALID"
                    )
                return await self.policy(unit.resource, self.statement(self.scope(tenant, native_workspace)))

    @policy_storage()
    async def confirm(self, actor, tenant, native_workspace, revision, *, publication):
        if not publication:
            policy = await self.read(actor, tenant, native_workspace)
        else:
            unit = current_unit_of_work("structured")
            if unit is None or unit.read_only:
                raise ServiceUnavailableException(
                    "Direct SQL publication requires its write transaction", code="QUERY_UNIT_INVALID"
                )
            statement = self.statement(self.scope(tenant, native_workspace)).with_for_update(
                read=True, nowait=True
            )
            policy = await self.policy(unit.resource, statement)
        policy.require_enabled(revision)

    @policy_storage()
    async def update(self, actor, tenant, workspace, native_workspace, enabled, expected):
        scope = self.scope(tenant, native_workspace)
        with native_scope("structured", tenant, native_workspace, actor):
            async with infrastructure_unit(self.datasources.get("structured")) as session:
                await session.execute(text("SET LOCAL lock_timeout = '5s'"))
                current = await self.policy(session, self.statement(scope).with_for_update())
                if not current.change(enabled, expected):
                    return current
                revision = current.revision + 1
                await session.execute(
                    update(workspaces)
                    .where(*scope)
                    .values(allow_direct_sql=enabled, direct_sql_revision=revision, updated_at=func.now())
                )
                await session.execute(
                    insert(AuditEvent).values(
                        tenant_id=tenant,
                        workspace_id=UUID(native_workspace),
                        actor=actor,
                        event_type="workspace.query_access.updated",
                        resource_kind="workspace",
                        resource_id=workspace,
                        payload_json={
                            "previous_allow_direct_sql": current.enabled,
                            "allow_direct_sql": enabled,
                            "previous_revision": current.revision,
                            "revision": revision,
                        },
                    )
                )
                return QueryPolicy(enabled, revision)
