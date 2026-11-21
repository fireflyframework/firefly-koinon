# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Application contracts for durable document search projection preparation and publication."""

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class ProjectionTarget:
    tenant_id: str
    workspace_id: str
    source_id: str
    operation_id: str
    version_id: str
    extraction_id: str
    expected_version_id: str | None
    expected_extraction_id: str | None
    attempt_id: str
    descriptor_sha256: str
    source_revision: str
    processor_revision: str
    embedding_set_id: str
    embedding_model: str
    dimensions: int
    manifest_digest: str
    record_count: int
    generation_id: str
    route_revision: int
    collection_incarnation: str
    schema_version: int = 1


@dataclass(frozen=True, slots=True)
class PreparedProjection:
    target: ProjectionTarget
    payload: dict[str, Any]
    state: str


class ProjectionJournal(Protocol):
    """A scoped unit of work. Begin and activate share the native publication transaction."""

    async def prepare(self, target: ProjectionTarget, payload: dict[str, Any]) -> ProjectionTarget: ...

    async def lookup(
        self, tenant_id: str, workspace_id: str, operation_id: str
    ) -> PreparedProjection | None: ...

    async def claim(self, target: ProjectionTarget, lease_seconds: int = 120) -> int | None: ...

    async def fail(self, target: ProjectionTarget, token: int, *, retry_seconds: int | None) -> bool: ...

    async def begin_promotion(self, target: ProjectionTarget, token: int) -> None: ...

    async def activate(
        self, target: ProjectionTarget, token: int, *, verified_digest: str, verified_count: int
    ) -> None: ...

    async def ready(self, target: ProjectionTarget) -> bool: ...

    async def invalidate(self, target: ProjectionTarget) -> bool:
        """Withdraw readiness only while this exact verified target is still current."""
        ...

    async def pin(
        self,
        tenant_id: str,
        workspace_id: str,
        source_ids: list[str],
        route_revision: int,
        collection_incarnation: str,
        lease_seconds: int = 60,
    ) -> tuple[str, list[ProjectionTarget]]: ...

    async def pin_valid(self, tenant_id: str, workspace_id: str, lease_id: str) -> bool: ...

    async def release(self, tenant_id: str, workspace_id: str, lease_id: str) -> bool: ...
