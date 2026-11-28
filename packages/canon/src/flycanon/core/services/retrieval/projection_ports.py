# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Canonical selection and immutable dense retrieval contracts."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from flycanon.core.services.sources.lineage.projection_journal import ProjectionTarget

MAX_SELECTED_SOURCES = 10_000


@dataclass(frozen=True, slots=True)
class PublishedSource:
    source_id: str
    version_id: str | None
    extraction_id: str | None


@dataclass(frozen=True, slots=True)
class GenerationHit:
    chunk_id: str
    generation_id: str
    score: float


class SuspectProjectionPartition(Exception):
    """An inconsistent ranking warrants an exact read of these authorized generations."""

    generations: tuple[str, ...]


class ConfirmedProjectionMismatch(Exception):
    """An exact read found a difference from the retained canonical generation."""


class VerifiedGeneration(Protocol):
    @property
    def namespace(self) -> str: ...
    @property
    def generation_id(self) -> str: ...
    @property
    def incarnation(self) -> str: ...
    @property
    def manifest_sha256(self) -> str: ...
    @property
    def record_count(self) -> int: ...


class GenerationTransport(Protocol):
    async def check_collection(self) -> None: ...
    async def initialise(self) -> None: ...
    async def close(self) -> None: ...
    async def publish_generation(
        self,
        records: Sequence[dict],
        *,
        namespace: str,
        generation_id: str,
        manifest_sha256: str,
        incarnation: str,
    ) -> VerifiedGeneration: ...
    async def verify_generation(
        self,
        records: Sequence[dict],
        *,
        namespace: str,
        generation_id: str,
        manifest_sha256: str,
        incarnation: str,
    ) -> VerifiedGeneration: ...

    async def search_generations(
        self,
        query_embedding: list[float],
        *,
        namespace: str,
        incarnation: str,
        generations: dict[str, tuple[str, int]],
        top_k: int,
    ) -> list[GenerationHit]: ...


@dataclass(frozen=True, slots=True)
class BoundSearchProjection:
    route_revision: int
    collection_incarnation: str
    transport: GenerationTransport


class ProjectionReader(Protocol):
    async def published(
        self, tenant: str, workspace: str, source_ids: Sequence[str] | None
    ) -> list[PublishedSource]: ...

    async def pin(
        self, tenant: str, workspace: str, source_ids: list[str], revision: int, incarnation: str
    ) -> tuple[str, list[ProjectionTarget]]: ...

    async def verification_records(self, target: ProjectionTarget) -> list[dict] | None:
        """Get the retained payload only for this exact ready target."""
        ...

    async def invalidate(self, target: ProjectionTarget) -> bool:
        """Withdraw a confirmed receipt only if its route and native publication still match."""
        ...

    async def valid(self, tenant: str, workspace: str, lease: str) -> bool: ...

    async def release(self, tenant: str, workspace: str, lease: str) -> None: ...
