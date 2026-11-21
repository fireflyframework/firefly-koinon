# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL projection journal bound to its caller's native transaction."""

import json
from dataclasses import asdict
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from flycanon.core.projection_manifest import projection_manifest_sha256
from flycanon.core.services.sources.lineage.projection_journal import PreparedProjection, ProjectionTarget


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


class SqlProjectionJournal:
    """All calls use the supplied scoped transaction. Activation belongs in the native head writer."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def prepare(self, target: ProjectionTarget, payload: dict[str, Any]) -> ProjectionTarget:
        records = payload["records"]
        if (
            len(records) != target.record_count
            or projection_manifest_sha256(records) != target.manifest_digest
            or any(len(record["embedding"]) != target.dimensions for record in records)
        ):
            raise ValueError("The retained records differ from the target manifest")
        value = await self.session.scalar(
            text("SELECT public.canon_projection_prepare(CAST(:target AS jsonb),CAST(:payload AS text))"),
            {"target": _json(asdict(target)), "payload": _json(payload)},
        )
        return ProjectionTarget(**value)

    async def lookup(self, tenant_id: str, workspace_id: str, operation_id: str) -> PreparedProjection | None:
        row = await self.session.scalar(
            text("SELECT public.canon_projection_lookup(:tenant,:workspace,:operation)"),
            {"tenant": tenant_id, "workspace": workspace_id, "operation": operation_id},
        )
        if row is None:
            return None
        return PreparedProjection(ProjectionTarget(**row["target"]), json.loads(row["payload"]), row["state"])

    async def claim(self, target: ProjectionTarget, lease_seconds: int = 120) -> int | None:
        return await self.session.scalar(
            text("SELECT public.canon_projection_claim(CAST(:target AS jsonb),:seconds)"),
            {"target": _json(asdict(target)), "seconds": lease_seconds},
        )

    async def fail(self, target: ProjectionTarget, token: int, *, retry_seconds: int | None) -> bool:
        """A null retry interval marks permanent failure. Stale workers cannot change state."""
        return bool(
            await self.session.scalar(
                text("SELECT public.canon_projection_fail(CAST(:target AS jsonb),:token,:seconds)"),
                {"target": _json(asdict(target)), "token": token, "seconds": retry_seconds},
            )
        )

    async def begin_promotion(self, target: ProjectionTarget, token: int) -> None:
        """Fence the admitted predecessor in the native transaction before writing canonical rows."""
        await self.session.execute(
            text("SELECT public.canon_projection_begin(CAST(:target AS jsonb),:token)"),
            {"target": _json(asdict(target)), "token": token},
        )

    async def activate(
        self, target: ProjectionTarget, token: int, *, verified_digest: str, verified_count: int
    ) -> None:
        await self.session.execute(
            text("SELECT public.canon_projection_activate(CAST(:target AS jsonb),:token,:digest,:count)"),
            {
                "target": _json(asdict(target)),
                "token": token,
                "digest": verified_digest,
                "count": verified_count,
            },
        )

    async def ready(self, target: ProjectionTarget) -> bool:
        return bool(
            await self.session.scalar(
                text("SELECT public.canon_projection_ready(CAST(:target AS jsonb))"),
                {"target": _json(asdict(target))},
            )
        )

    async def invalidate(self, target: ProjectionTarget) -> bool:
        return bool(
            await self.session.scalar(
                text("SELECT public.canon_projection_invalidate(CAST(:target AS jsonb))"),
                {"target": _json(asdict(target))},
            )
        )

    async def pin(
        self,
        tenant_id: str,
        workspace_id: str,
        source_ids: list[str],
        route_revision: int,
        collection_incarnation: str,
        lease_seconds: int = 60,
    ) -> tuple[str, list[ProjectionTarget]]:
        selection = await self.session.scalar(
            text("SELECT public.canon_projection_pin(:t,:w,CAST(:sources AS text[]),:epoch,:inc,:seconds)"),
            {
                "t": tenant_id,
                "w": workspace_id,
                "sources": source_ids,
                "epoch": route_revision,
                "inc": collection_incarnation,
                "seconds": lease_seconds,
            },
        )
        return selection["lease_id"], [ProjectionTarget(**target) for target in selection["targets"]]

    async def pin_valid(self, tenant_id: str, workspace_id: str, lease_id: str) -> bool:
        return bool(
            await self.session.scalar(
                text("SELECT public.canon_projection_pin_valid(:t,:w,CAST(:lease AS uuid))"),
                {"t": tenant_id, "w": workspace_id, "lease": lease_id},
            )
        )

    async def release(self, tenant_id: str, workspace_id: str, lease_id: str) -> bool:
        return bool(
            await self.session.scalar(
                text("SELECT public.canon_projection_release(:t,:w,CAST(:lease AS uuid))"),
                {"t": tenant_id, "w": workspace_id, "lease": lease_id},
            )
        )
