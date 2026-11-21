# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Resolve durable identity-only change events into currently authorized work."""

import asyncio
from typing import TYPE_CHECKING

from koinon.integrations.content_sources.dtos import RemoteItem
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.feed_intake import validate_capture
from koinon.integrations.content_sources.feed_ports import (
    FeedResolution,
    FeedScope,
    FolderExpansion,
    PreparedScopeResult,
    ResolutionEvidence,
    ScopeOutcome,
)
from koinon.integrations.content_sources.feed_scope import FeedScopeProof
from koinon.integrations.content_sources.mapping_ancestry import FolderReader

if TYPE_CHECKING:
    from koinon.integrations.content_sources.sync_controls import SyncAuthorityCapture


class FeedResolver:
    def __init__(
        self,
        reader: FolderReader,
        scope: FeedScope,
        *,
        complete_inventory: bool = False,
        metadata_slots: asyncio.Semaphore | None = None,
    ):
        self.proof = FeedScopeProof(reader, scope)
        self.scope = scope
        self.complete_inventory = complete_inventory
        self.metadata_slots = metadata_slots if metadata_slots is not None else asyncio.Semaphore(4)

    async def prepare_batch(
        self,
        resolutions: tuple[FeedResolution, ...],
        capture: "SyncAuthorityCapture",
        *,
        timeout_seconds: float,
    ) -> tuple[PreparedScopeResult, ...]:
        """Read at most four items concurrently; a failed slice leaves SQL work pending."""
        if len(resolutions) > 100:
            raise SourceError("size_exceeded")

        async def one(resolution: FeedResolution) -> PreparedScopeResult:
            async with self.metadata_slots:
                return await self.prepare(resolution, capture)

        prepared: list[PreparedScopeResult] = []
        try:
            async with asyncio.timeout(timeout_seconds):
                for offset in range(0, len(resolutions), 4):
                    results = await asyncio.gather(
                        *(one(event) for event in resolutions[offset : offset + 4]), return_exceptions=True
                    )
                    for result in results:
                        if isinstance(result, BaseException):
                            raise result
                        prepared.append(result)
        except TimeoutError:
            raise SourceError("timeout") from None
        return tuple(prepared)

    async def prepare(
        self, resolution: FeedResolution, capture: "SyncAuthorityCapture"
    ) -> PreparedScopeResult:
        validate_capture(self.scope, capture)

        def result(
            outcome: ScopeOutcome,
            evidence: ResolutionEvidence,
            item: RemoteItem | None = None,
            ancestry: tuple[str, ...] = (),
            expansion: FolderExpansion | None = None,
        ) -> PreparedScopeResult:
            if (
                evidence != "root"
                and resolution.known_folder
                and outcome in {"unavailable", "excluded", "deleted", "unrelated"}
            ):
                expansion = "invalidate_descendants"
            return PreparedScopeResult(
                resolution.receipt_id,
                resolution.ordinal,
                resolution.item_id,
                resolution.expected_watermark,
                outcome,
                item,
                ancestry,
                capture,
                evidence,
                expansion,
            )

        if resolution.kind != "upsert":
            expected_kind = "removed" if self.scope.source.account.provider == "google_drive" else "deleted"
            if resolution.kind != expected_kind:
                raise SourceError("invalid_response")
            if resolution.item_id == self.scope.root_id:
                raise SourceError("authority_changed")
            if resolution.item_id in self.scope.excluded_ids:
                return result("excluded", "baseline_membership")
            if resolution.known_object_id is None and resolution.proven_unrelated:
                return result("unrelated", "baseline_membership")
            if resolution.kind == "deleted" and resolution.known_object_id is not None:
                return result("deleted", "provider_tombstone")
            return result("unavailable", "ambiguous_removal")
        try:
            item = await self.proof.current(resolution.item_id)
            root = await self.proof.root()
            if item.item_id == root.item_id or (item.item_id == self.scope.root_id and item.kind == "folder"):
                return result("unrelated", "root")
            outcome, ancestry = await self.proof.membership(item)
        except SourceError as error:
            if error.code != "access_denied" and not error.definitive_read_denial:
                raise
            if resolution.item_id == self.scope.root_id:
                raise SourceError("authority_changed") from error
            return result("unavailable", "read_denied")
        if outcome != "included":
            return result(outcome, "read_denied" if outcome == "unavailable" else "live_ancestry")
        if item.kind == "folder" and self.scope.recursive and not self.complete_inventory:
            if resolution.known_folder:
                expansion = "refresh_descendants"
            elif self.scope.source.account.provider == "google_drive":
                expansion = "walk_google_subtree"
            else:
                expansion = "recover_graph_inventory"
            return result("expansion_required", "live_ancestry", item, ancestry, expansion)
        return result("included", "live_ancestry", item, ancestry)
