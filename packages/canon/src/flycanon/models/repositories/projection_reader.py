# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Short primary transactions for projection head selection, acquisition and revalidation."""

from contextlib import asynccontextmanager

from pyfly.data.transaction import Propagation, TransactionTemplate
from sqlalchemy import and_, or_, select, text

from flycanon.core.services.retrieval.projection_ports import MAX_SELECTED_SOURCES, PublishedSource
from flycanon.models.entities.source import SourceRow
from flycanon.models.entities.source_lineage import source_heads
from flycanon.models.repositories.lineage.projection_journal import SqlProjectionJournal


class SqlProjectionReader:
    def __init__(self, sources):
        self._factory = sources.session_factory

    @asynccontextmanager
    async def _unit(self, tenant, workspace):
        async with TransactionTemplate(
            self._factory, propagation=Propagation.REQUIRES_NEW, read_from_primary=True
        ).transaction() as unit:
            if unit is None:
                raise RuntimeError("A primary projection transaction is required")
            session = unit.resource
            await session.execute(
                text("SELECT set_config('app.tenant_id',:t,true), set_config('app.workspace_id',:w,true)"),
                {"t": tenant, "w": workspace},
            )
            yield session

    async def published(self, tenant, workspace, source_ids):
        head = source_heads.c
        # Include previously indexed legacy documents. Their absent generation must fail closed.
        query = (
            select(SourceRow.id, head.version_id, head.extraction_id)
            .outerjoin(
                source_heads,
                and_(
                    head.tenant_id == SourceRow.tenant_id,
                    head.workspace_id == SourceRow.workspace_id,
                    head.source_id == SourceRow.id,
                ),
            )
            .where(
                SourceRow.tenant_id == tenant,
                SourceRow.workspace_id == workspace,
                or_(head.extraction_id.is_not(None), SourceRow.n_chunks > 0),
            )
            .order_by(SourceRow.id)
            .limit(MAX_SELECTED_SOURCES + 1)
        )
        if source_ids is not None:
            query = query.where(SourceRow.id.in_(source_ids))
        async with self._unit(tenant, workspace) as session:
            return [PublishedSource(*row) for row in await session.execute(query)]

    async def pin(self, tenant, workspace, source_ids, revision, incarnation):
        async with self._unit(tenant, workspace) as session:
            return await SqlProjectionJournal(session).pin(
                tenant, workspace, source_ids, revision, incarnation
            )

    async def verification_records(self, target):
        async with self._unit(target.tenant_id, target.workspace_id) as session:
            prepared = await SqlProjectionJournal(session).lookup(
                target.tenant_id, target.workspace_id, target.operation_id
            )
            if prepared is None or prepared.target != target or prepared.state != "ready":
                return None
            return prepared.payload["records"]

    async def invalidate(self, target):
        async with self._unit(target.tenant_id, target.workspace_id) as session:
            return await SqlProjectionJournal(session).invalidate(target)

    async def valid(self, tenant, workspace, lease):
        async with self._unit(tenant, workspace) as session:
            return await SqlProjectionJournal(session).pin_valid(tenant, workspace, lease)

    async def release(self, tenant, workspace, lease):
        async with self._unit(tenant, workspace) as session:
            await SqlProjectionJournal(session).release(tenant, workspace, lease)
