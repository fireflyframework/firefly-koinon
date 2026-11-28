# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Scoped commands and bounded worker dispatch for a paused folder's policy change."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, Protocol
from uuid import UUID

from koinon.integrations.content_sources.errors import SourceError

if TYPE_CHECKING:
    from koinon.integrations.content_sources.mapping_v2_dtos import (
        FolderExistingPolicyReviewInput,
        FolderPolicyOperationOutput,
    )
    from koinon.integrations.content_sources.sync_dtos import SourcePolicyApplyInput

type UpgradeState = Literal[
    "enumerating", "verifying", "ready", "applied", "needs_review", "access_required", "canceled", "expired"
]
type VerificationFailure = Literal["denied", "changed", "retryable", "unavailable"]
type VerificationResult = Literal["verified"] | VerificationFailure


@dataclass(frozen=True, slots=True)
class UpgradeScope:
    actor: str
    tenant: str
    mapping_id: str
    browser_session: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class UpgradeStatus:
    operation_id: UUID
    state: UpgradeState
    total: int
    verified: int
    failed: int
    sealed: bool
    updated_at: datetime
    expires_at: datetime
    issue: str | None = None
    object_id: str | None = None
    retry_after: int | None = None

    def __post_init__(self):
        # Only defined operation issue codes may cross the status boundary.
        if self.issue not in (
            None,
            "expired",
            "population_changed",
            "population_limit",
            "stale_operation",
            "retry_exhausted",
            "changed",
            "denied",
            "retryable",
            "unavailable",
        ):
            raise SourceError("invalid_response")


@dataclass(frozen=True, slots=True)
class UpgradeItem:
    state: Literal[
        "pending",
        "checking",
        "retrying",
        "verified",
        "stopped",
        "access_required",
        "needs_review",
        "expired",
        "canceled",
    ]
    object_id: str | None


@dataclass(frozen=True, slots=True)
class UpgradeItemPage:
    items: tuple[UpgradeItem, ...]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class UpgradeClaim:
    operation_id: UUID
    object_id: str
    lease: int
    expires_at: datetime


class UpgradeAuthority(Protocol):
    async def require(self, scope: UpgradeScope) -> None:
        """Require a current session, mapping ownership, and destination write permission."""
        ...

    async def can_disclose_object(self, scope: UpgradeScope, object_id: str) -> bool:
        """Check current source and destination access before identifying an affected item."""
        ...


class UpgradeOperations(Protocol):
    """Each command binds its transaction to the same caller, mapping, and current revisions."""

    async def start(self, scope: UpgradeScope, request: FolderExistingPolicyReviewInput) -> UpgradeStatus: ...
    async def status(self, scope: UpgradeScope, operation_id: UUID) -> UpgradeStatus: ...
    async def items(
        self, scope: UpgradeScope, operation_id: UUID, limit: int, cursor: str | None
    ) -> UpgradeItemPage: ...
    async def cancel(self, scope: UpgradeScope, operation_id: UUID) -> UpgradeStatus: ...
    async def renew(
        self, scope: UpgradeScope, operation_id: UUID, request: FolderExistingPolicyReviewInput
    ) -> UpgradeStatus: ...


class UpgradePolicies(Protocol):
    """Consume verification inside the existing policy transaction and preserve its replay receipt."""

    async def review(
        self, scope: UpgradeScope, operation_id: UUID, request: FolderExistingPolicyReviewInput
    ) -> FolderPolicyOperationOutput: ...

    async def apply(
        self, scope: UpgradeScope, operation_id: UUID, request: SourcePolicyApplyInput
    ) -> FolderPolicyOperationOutput: ...


class FolderPolicyUpgrades:
    def __init__(self, authority: UpgradeAuthority, operations: UpgradeOperations, policies: UpgradePolicies):
        self.authority = authority
        self.operations = operations
        self.policies = policies

    async def _visible(
        self, scope: UpgradeScope, view: UpgradeStatus, operation_id: UUID | None = None
    ) -> UpgradeStatus:
        if operation_id is not None and view.operation_id != operation_id:
            raise SourceError("invalid_response")
        if view.object_id is None:
            return view
        try:
            disclose = await self.authority.can_disclose_object(scope, view.object_id)
        except SourceError:
            disclose = False
        # The optional item check can perform remote IO. Recheck the caller before returning any status.
        await self.authority.require(scope)
        return view if disclose else replace(view, object_id=None)

    async def start(self, scope: UpgradeScope, request: FolderExistingPolicyReviewInput) -> UpgradeStatus:
        await self.authority.require(scope)
        if request.validation_id is None:
            raise SourceError("invalid_identity")
        return await self._visible(scope, await self.operations.start(scope, request))

    async def status(self, scope: UpgradeScope, operation_id: UUID) -> UpgradeStatus:
        await self.authority.require(scope)
        return await self._visible(scope, await self.operations.status(scope, operation_id), operation_id)

    async def items(
        self, scope: UpgradeScope, operation_id: UUID, limit: int, cursor: str | None
    ) -> UpgradeItemPage:
        await self.authority.require(scope)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise SourceError("invalid_cursor")
        page = await self.operations.items(scope, operation_id, limit, cursor)
        visible = []
        for item in page.items:
            try:
                disclose = item.object_id is not None and await self.authority.can_disclose_object(
                    scope, item.object_id
                )
            except SourceError:
                disclose = False
            visible.append(item if disclose else replace(item, object_id=None))
        await self.authority.require(scope)
        return UpgradeItemPage(tuple(visible), page.next_cursor)

    async def cancel(self, scope: UpgradeScope, operation_id: UUID) -> UpgradeStatus:
        await self.authority.require(scope)
        return await self._visible(scope, await self.operations.cancel(scope, operation_id), operation_id)

    async def renew(
        self, scope: UpgradeScope, operation_id: UUID, request: FolderExistingPolicyReviewInput
    ) -> UpgradeStatus:
        await self.authority.require(scope)
        if request.validation_id is None:
            raise SourceError("invalid_identity")
        return await self._visible(
            scope, await self.operations.renew(scope, operation_id, request), operation_id
        )

    async def review(
        self, scope: UpgradeScope, operation_id: UUID, request: FolderExistingPolicyReviewInput
    ) -> FolderPolicyOperationOutput:
        await self.authority.require(scope)
        if request.validation_id is None:
            raise SourceError("invalid_identity")
        return await self.policies.review(scope, operation_id, request)

    async def apply(
        self, scope: UpgradeScope, operation_id: UUID, request: SourcePolicyApplyInput
    ) -> FolderPolicyOperationOutput:
        await self.authority.require(scope)
        return await self.policies.apply(scope, operation_id, request)


class UpgradeWork(Protocol):
    """Each method owns a short transaction. SQL enforces global slots, backoff, and lease tokens."""

    async def next_operation(self) -> UUID | None: ...
    async def enumerate(self, operation_id: UUID, page_size: int) -> UpgradeState: ...
    async def claim_item(self, operation_id: UUID) -> UpgradeClaim | None: ...
    async def fail(self, claim: UpgradeClaim, reason: VerificationFailure) -> None: ...


class UpgradeVerifier(Protocol):
    async def verify(self, claim: UpgradeClaim) -> VerificationResult:
        """Return verified only after the isolated verifier commits its own scoped receipt."""
        ...


class FolderUpgradeRunner:
    def __init__(
        self,
        work: UpgradeWork,
        verifier: UpgradeVerifier,
        *,
        page_size: int = 128,
        timeout_seconds: float = 115,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        if not 1 <= page_size <= 256 or not 0 < timeout_seconds <= 120:
            raise ValueError("Invalid paused-folder runner budget")
        self.work = work
        self.verifier = verifier
        self.page_size = page_size
        self.timeout_seconds = timeout_seconds
        self.clock = clock

    async def advance(self) -> bool:
        """Process at most one manifest page and one claim. False permits the supervisor to idle."""
        op = await self.work.next_operation()
        if op is None:
            return False
        state = await self.work.enumerate(op, self.page_size)
        if state != "verifying":
            return state == "enumerating"
        claim = await self.work.claim_item(op)
        if claim is None:
            return False
        if claim.operation_id != op:
            raise SourceError("scope_mismatch")
        seconds = min(self.timeout_seconds, (claim.expires_at - self.clock()).total_seconds())
        if seconds <= 0:
            return False
        try:
            async with asyncio.timeout(seconds):
                result = await self.verifier.verify(claim)
        except (TimeoutError, OSError):
            result = "unavailable"
        if result == "verified":
            return True
        if result not in ("denied", "changed", "retryable", "unavailable"):
            raise SourceError("invalid_response")
        # A lost verifier reply may follow its commit. The store can fail only a still-live claim.
        await self.work.fail(claim, result)
        return True
