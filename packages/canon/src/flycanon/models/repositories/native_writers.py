# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL adapter for a product transaction's scoped document writer set."""

from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def source_writers_enforced(session: AsyncSession) -> bool:
    if session.get_bind().dialect.name != "postgresql":
        return False
    return bool(
        await session.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger "
                "WHERE tgrelid=to_regclass('public.canon_sources') "
                "AND tgname='guard_writer_statement' AND tgenabled='A')"
            )
        )
    )


async def claim_source_writes(
    session: AsyncSession, tenant_id: str, workspace_id: str, roots: Sequence[str]
) -> None:
    """Predeclare the full root set on the connection that will perform the writes."""
    if session.get_bind().dialect.name != "postgresql":
        return
    # Standalone databases and older product histories have no writer capability.
    # A guarded database independently rejects DML when the role lacks its grant.
    available = await session.scalar(
        text(
            "SELECT has_function_privilege(current_user, "
            "to_regprocedure('public.canon_claim_source_writes(text,text,text[])'), 'EXECUTE')"
        )
    )
    if available:
        await session.execute(
            text("SELECT public.canon_claim_source_writes(:tenant, :workspace, CAST(:roots AS text[]))"),
            {"tenant": tenant_id, "workspace": workspace_id, "roots": list(roots)},
        )
