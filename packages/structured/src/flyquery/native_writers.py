# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL adapter for a product transaction's scoped dataset writer set."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession


async def claim_dataset_writes(
    session: AsyncSession | AsyncConnection, tenant_id: str, workspace_id: UUID, roots: Sequence[UUID]
) -> None:
    """Predeclare the full root set on the connection that will perform the writes."""
    dialect = session.dialect if isinstance(session, AsyncConnection) else session.get_bind().dialect
    if dialect.name != "postgresql":
        return
    # Standalone databases and older product histories have no writer capability.
    # A guarded database independently rejects DML when the role lacks its grant.
    available = await session.scalar(
        text(
            "SELECT has_function_privilege(current_user, "
            "to_regprocedure('public.flyquery_claim_dataset_writes(text,uuid,uuid[])'), 'EXECUTE')"
        )
    )
    if available:
        await session.execute(
            text("SELECT public.flyquery_claim_dataset_writes(:tenant, :workspace, CAST(:roots AS uuid[]))"),
            {"tenant": tenant_id, "workspace": workspace_id, "roots": list(roots)},
        )
