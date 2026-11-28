# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A synchronization worker's local transactions and detached read models."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager

    from koinon.integrations.content_sources.account_operation_dtos import (
        AccountOperationBusy,
        AccountOperationRequest,
    )
    from koinon.integrations.content_sources.account_operations import AccountOperationPermit
    from koinon.integrations.content_sources.dtos import Provider
    from koinon.integrations.content_sources.feed_ports import (
        FeedResolution,
        FeedSnapshot,
        PreparedFeedPage,
        PreparedScopeResult,
    )
    from koinon.integrations.content_sources.metadata_publication import MetadataOutcome, MetadataReadGrants
    from koinon.integrations.content_sources.provider_ports import ContentSourceFactory
    from koinon.integrations.content_sources.sync_controls import SyncAuthorityCapture
    from koinon.integrations.content_sources.sync_execution import SourceRunLease
    from koinon.integrations.content_sources.sync_files import SourceFileJob
    from koinon.integrations.content_sources.sync_walk import WalkPage
    from koinon.knowledge.bulk.ports import SourceIntakeAdmission


@dataclass(frozen=True, slots=True)
class WorkerMapping:
    connection_id: str
    provider: Provider
    external_subject: str
    external_tenant: str | None
    drive_id: str
    root_id: str


@dataclass(frozen=True, slots=True)
class WorkerPolicy:
    id: str
    policy_sha256: str
    authority_sha256: str
    root_ancestry_json: tuple[str, ...]
    encoded_policy: bytes

    @property
    def policy_json(self) -> dict:
        return json.loads(self.encoded_policy)


@dataclass(frozen=True, slots=True)
class WorkerExpansion:
    receipt_id: str
    ordinal: int
    folder_id: str
    kind: str
    position: int
    resume_ciphertext: bytes | None


@dataclass(frozen=True, slots=True)
class PageSnapshot:
    mapping: WorkerMapping
    policy: WorkerPolicy
    sequence: int
    cursor_ciphertext: bytes | None
    processing_revision: str | None
    feed: FeedSnapshot | None = None
    resolutions: tuple[FeedResolution, ...] = ()
    expansion: WorkerExpansion | None = None
    carried: tuple[tuple[str, str, int], ...] = ()
    completed_inventory: bool = False


@dataclass(frozen=True, slots=True)
class FinishSnapshot:
    mapping: WorkerMapping
    policy: WorkerPolicy
    blocked: str | None
    cancelled: bool
    complete: bool


DispatchRoute = Literal["unresolved", "acknowledged", "metadata", "replacement", "adoption", "folder", "file"]


class SourceWorkerOperations(Protocol):
    async def candidate(self, worker_id: str) -> tuple[str, str, str] | None: ...

    async def claim(
        self, tenant: str, owner: str, run_id: str, worker_id: str, lease_seconds: int
    ) -> SourceRunLease | None: ...

    async def admit_scan(self, execution: SourceRunLease, limit: int) -> int: ...

    async def account_request(self, execution: SourceRunLease, worker_id: str) -> AccountOperationRequest: ...

    async def page_snapshot(
        self, execution: SourceRunLease, permit: AccountOperationPermit
    ) -> PageSnapshot | None: ...

    async def append_page(
        self,
        execution: SourceRunLease,
        permit: AccountOperationPermit,
        sequence: int,
        page: WalkPage,
        cursor: bytes | None,
        folder: bool,
        feed: FeedSnapshot | None = None,
        capture: SyncAuthorityCapture | None = None,
    ) -> None: ...

    async def feed_capacity(self, execution: SourceRunLease) -> None: ...

    async def seed_feed(
        self,
        execution: SourceRunLease,
        permit: AccountOperationPermit,
        expected: FeedSnapshot,
        sealed: bytes,
        capture: SyncAuthorityCapture,
    ) -> None: ...

    async def append_feed(
        self,
        execution: SourceRunLease,
        permit: AccountOperationPermit,
        expected: FeedSnapshot,
        page: PreparedFeedPage,
    ) -> None: ...

    async def resolve_feed(
        self,
        execution: SourceRunLease,
        permit: AccountOperationPermit,
        expected: FeedSnapshot,
        resolutions: tuple[FeedResolution, ...],
        results: tuple[PreparedScopeResult, ...],
        capture: SyncAuthorityCapture,
    ) -> None: ...

    async def expansion_members(
        self,
        execution: SourceRunLease,
        permit: AccountOperationPermit,
        expected: FeedSnapshot,
        expansion: WorkerExpansion,
        after: str | None,
        capture: SyncAuthorityCapture,
    ) -> tuple[tuple[str, str], ...]: ...

    async def advance_expansion(
        self,
        execution: SourceRunLease,
        permit: AccountOperationPermit,
        expected: FeedSnapshot,
        expansion: WorkerExpansion,
        page: WalkPage,
        absent_ids: tuple[str, ...],
        continuation: bytes | None,
        capture: SyncAuthorityCapture,
    ) -> None: ...

    async def resume_feed(
        self,
        execution: SourceRunLease,
        permit: AccountOperationPermit,
        expected: FeedSnapshot,
        carried: tuple[tuple[str, str, int], ...],
        page: WalkPage,
        absent_ids: tuple[str, ...],
        capture: SyncAuthorityCapture,
    ) -> None: ...

    async def recover_feed(
        self,
        execution: SourceRunLease,
        permit: AccountOperationPermit,
        expected: FeedSnapshot,
        capture: SyncAuthorityCapture,
    ) -> None: ...

    async def pending(self, execution: SourceRunLease) -> tuple[SourceIntakeAdmission, ...]: ...

    async def defer(
        self,
        tenant: str,
        owner: str,
        run_id: str,
        execution: SourceRunLease | None,
        worker_id: str,
        delay: int,
    ) -> bool: ...

    async def dispatch_route(
        self, admission: SourceIntakeAdmission, execution: SourceRunLease
    ) -> DispatchRoute: ...

    async def completed_adoption(
        self, admission: SourceIntakeAdmission, execution: SourceRunLease
    ) -> bool: ...

    async def require_acknowledgement(
        self, execution: SourceRunLease, work_id: str, attempt_id: str
    ) -> None: ...

    async def capacity_pressure(
        self, execution: SourceRunLease, code: str, used: int | None, limit: int | None
    ) -> None: ...

    async def prepare_finish(
        self, execution: SourceRunLease, *, waiting_for_capacity: bool = False
    ) -> FinishSnapshot | None: ...

    async def finish(
        self,
        execution: SourceRunLease,
        capture: SyncAuthorityCapture | None,
        state: FinishSnapshot,
        permit: AccountOperationPermit | None,
    ) -> str: ...


class WorkerMappingReads(Protocol):
    connections: MetadataReadGrants
    browser: ContentSourceFactory

    async def remote_capture(
        self, actor: str, tenant: str, mapping: WorkerMapping, policy: WorkerPolicy
    ) -> SyncAuthorityCapture: ...


class WorkerFileIntake(Protocol):
    async def intake(self, admission: SourceIntakeAdmission, execution: SourceRunLease) -> SourceFileJob: ...


class WorkerMetadata(Protocol):
    async def reconcile(
        self, admission: SourceIntakeAdmission, execution: SourceRunLease
    ) -> MetadataOutcome: ...


class WorkerAdmission(Protocol):
    def hold(self, kind: Literal["maintenance"]) -> AbstractAsyncContextManager: ...


class WorkerCheckpoints(Protocol):
    def encrypt(self, tenant_id: str, owner: str, connection_id: str, purpose: str, value: dict) -> bytes: ...
    def decrypt(
        self, tenant_id: str, owner: str, connection_id: str, purpose: str, envelope: bytes
    ) -> dict: ...


class WorkerAccounts(Protocol):
    async def acquire(
        self, tenant: str, request: AccountOperationRequest
    ) -> AccountOperationPermit | AccountOperationBusy: ...
    def remote(self, permit: AccountOperationPermit) -> AbstractAsyncContextManager: ...
    async def abort(self, permit: AccountOperationPermit) -> None: ...


class WorkerHeartbeat[Slot](Protocol):
    def reserve(self, tenant: str, owner: str, run_id: str) -> Slot | None: ...
    def register(self, slot: Slot, lease: SourceRunLease) -> None: ...
    def attach(self, lease: SourceRunLease) -> None: ...
    def detach(self, lease: SourceRunLease) -> None: ...
    def release(self, lease: SourceRunLease) -> None: ...
    def abandon(self, slot: Slot) -> None: ...
    def discard(self, slot: Slot) -> None: ...
