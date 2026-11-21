# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Detached identities at the durable change-feed transaction boundary."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Protocol

from koinon.integrations.content_sources.dtos import RemoteItem, SourceScope

if TYPE_CHECKING:
    from koinon.integrations.content_sources.account_operations import AccountOperationPermit
    from koinon.integrations.content_sources.sync_controls import SyncAuthorityCapture
    from koinon.integrations.content_sources.sync_execution import SourceRunLease

FeedMode = Literal["baseline", "catchup", "incremental", "recovery", "blocked"]
EventKind = Literal["upsert", "deleted", "removed"]
ScopeOutcome = Literal["included", "unrelated", "excluded", "unavailable", "deleted", "expansion_required"]
Watermark = tuple[int, int, int, int]
FolderExpansion = Literal[
    "refresh_descendants", "recover_graph_inventory", "walk_google_subtree", "invalidate_descendants"
]


def semantic_digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class FeedScope:
    tenant_id: str
    owner: str
    mapping_id: str
    connection_id: str
    source: SourceScope
    root_id: str
    policy_id: str
    policy_sha256: str
    authority_sha256: str
    recursive: bool
    excluded_ids: tuple[str, ...]

    @property
    def scope_sha256(self) -> str:
        account = self.source.account
        return semantic_digest(
            [
                "sync-feed-v1",
                self.tenant_id,
                self.owner,
                self.mapping_id,
                self.connection_id,
                account.provider,
                account.tenant_id,
                account.subject,
                self.source.drive_id,
                self.root_id,
                self.policy_id,
                self.policy_sha256,
                self.authority_sha256,
                self.recursive,
                sorted(set(self.excluded_ids)),
            ]
        )


@dataclass(frozen=True, slots=True)
class FeedSnapshot:
    scope: FeedScope
    epoch: int
    cycle: int
    revision: int
    sequence: int
    mode: FeedMode
    resume_ciphertext: bytes | None = field(repr=False)
    committed_ciphertext: bytes | None = field(repr=False)
    terminal: bool = False


@dataclass(frozen=True, slots=True)
class FeedEvent:
    ordinal: int
    item_id: str
    kind: EventKind


@dataclass(frozen=True, slots=True)
class PreparedFeedPage:
    input_digest: str = field(repr=False)
    response_digest: str = field(repr=False)
    identity_events_ciphertext: bytes = field(repr=False)
    resume_ciphertext: bytes = field(repr=False)
    terminal: bool
    raw_count: int
    ordered_changes: tuple[FeedEvent, ...] = field(repr=False)
    result_digest: str = field(repr=False)
    authority_capture: SyncAuthorityCapture


@dataclass(frozen=True, slots=True)
class FeedPageReceipt:
    id: str
    revision: int
    sequence: int
    terminal: bool


@dataclass(frozen=True, slots=True)
class FeedResolution:
    receipt_id: str
    ordinal: int
    item_id: str
    kind: EventKind
    expected_watermark: Watermark
    known_object_id: str | None
    known_folder: bool
    known_generation: int | None = None
    proven_unrelated: bool = False


@dataclass(frozen=True, slots=True)
class FeedResolutionBatch:
    items: tuple[FeedResolution, ...]
    next_position: str | None


ResolutionEvidence = Literal[
    "live_ancestry",
    "provider_tombstone",
    "ambiguous_removal",
    "read_denied",
    "root",
    "baseline_membership",
]


@dataclass(frozen=True, slots=True)
class PreparedScopeResult:
    receipt_id: str
    ordinal: int
    item_id: str
    expected_watermark: Watermark
    outcome: ScopeOutcome
    current_item: RemoteItem | None
    ancestry: tuple[str, ...]
    authority_capture: SyncAuthorityCapture
    evidence: ResolutionEvidence
    expansion: FolderExpansion | None = None


class WorkerFeedOperations(Protocol):
    async def snapshot(self, execution: SourceRunLease, permit: AccountOperationPermit) -> FeedSnapshot: ...
    async def seed_baseline(
        self,
        execution: SourceRunLease,
        permit: AccountOperationPermit,
        expected: FeedSnapshot,
        sealed_token: bytes,
        capture: SyncAuthorityCapture,
    ) -> FeedSnapshot: ...
    async def begin_catchup(
        self,
        execution: SourceRunLease,
        expected: FeedSnapshot,
    ) -> FeedSnapshot: ...
    async def append(
        self,
        execution: SourceRunLease,
        permit: AccountOperationPermit,
        expected: FeedSnapshot,
        page: PreparedFeedPage,
    ) -> FeedPageReceipt: ...
    async def pending(self, execution: SourceRunLease, limit: int = 100) -> FeedResolutionBatch: ...
    async def resolve(
        self,
        execution: SourceRunLease,
        expected_resolution: FeedResolution,
        prepared_scope_result: PreparedScopeResult,
    ) -> None: ...
    async def require_recovery(
        self, execution: SourceRunLease, expected_revision: int, reason: str
    ) -> None: ...
