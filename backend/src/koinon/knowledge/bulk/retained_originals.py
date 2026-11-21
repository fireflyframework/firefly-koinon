# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Retain source originals across uncertain writes and processing restarts."""

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Literal, Protocol

from koinon_storage.files import source_file
from koinon_storage.retention import (
    OriginalIdentity,
    RetainedOriginals,
    RetainedVersion,
    RetentionTransportUnavailable,
    RetentionUnavailable,
)
from pyfly.container import service
from pyfly.kernel import ConflictException


class OriginalRetentionFailed(Exception):
    code = "SOURCE_RETENTION_EVIDENCE_REQUIRED"


class OriginalRetentionDeferred(OriginalRetentionFailed):
    code = "SOURCE_RETENTION_UNAVAILABLE"

    def __init__(self, route: str):
        self.route = route
        super().__init__(self.code)


@contextmanager
def before_native_processing(target, route: str):
    """Only classify storage errors before parsing or a native publication starts."""
    if target.replacement:
        yield
        return
    try:
        yield
    except RetentionTransportUnavailable as error:
        raise OriginalRetentionDeferred(route) from error
    except RetentionUnavailable as error:
        raise OriginalRetentionFailed() from error


@dataclass(frozen=True, slots=True)
class RetentionTarget:
    tenant_id: str
    operation_id: str
    source_id: str
    asset_id: str
    sha256: str
    size_bytes: int
    replacement: bool = False
    expected_route: str | None = None


@dataclass(frozen=True, slots=True)
class RetentionClaim:
    attempt_id: str
    original: OriginalIdentity
    state: Literal["unreserved", "created", "existing"]
    reference: RetainedVersion | None


class RetentionLedger(Protocol):
    def require_detached(self) -> None: ...
    async def claim(self, target: RetentionTarget, route: str, *, reserve: bool) -> RetentionClaim: ...
    async def bind(self, target: RetentionTarget, route: str, reference: RetainedVersion) -> None: ...


class RetentionResource(Protocol):
    async def open(self) -> tuple[str, RetainedOriginals]: ...


type SourceFence = Callable[[], AbstractAsyncContextManager]


def _matches(target: RetentionTarget, content: bytes | Path) -> bool:
    if isinstance(content, Path):
        with source_file(content, target.size_bytes) as (_, size, digest):
            return size == target.size_bytes and digest == target.sha256
    return (
        isinstance(content, bytes)
        and len(content) == target.size_bytes
        and sha256(content).hexdigest() == target.sha256
    )


@service(name="knowledge.bulk.retained_originals")
class RetainedSourceOriginals:
    def __init__(self, ledger: RetentionLedger, resource: RetentionResource):
        self.ledger, self.resource = ledger, resource

    async def _inspect(self, target: RetentionTarget, fence: SourceFence):
        self.ledger.require_detached()
        route, store = await self.resource.open()
        if target.expected_route is not None and route != target.expected_route:
            raise ConflictException(
                "The admitted retention storage route changed", code="SOURCE_RETENTION_CHANGED"
            )
        async with fence():
            claim = await self.ledger.claim(target, route, reserve=False)
        self.ledger.require_detached()
        return route, store, claim

    async def retain(self, target: RetentionTarget, fence: SourceFence, content: bytes | Path) -> None:
        self.ledger.require_detached()
        if not await asyncio.to_thread(_matches, target, content):
            raise ConflictException(
                "Source bytes differ from the admitted original", code="SOURCE_RETENTION_CHANGED"
            )
        route, store, claim = await self._inspect(target, fence)
        if claim.state == "unreserved":
            # A failed read here cannot have issued a PUT. Once reserved, recovery is read-only.
            if not target.replacement:
                with before_native_processing(target, route):
                    await store.require_empty(claim.original)
            async with fence():
                reserved = await self.ledger.claim(target, route, reserve=True)
            if reserved.original != claim.original or reserved.state == "unreserved":
                raise ConflictException(
                    "Source original reservation changed", code="SOURCE_RETENTION_CHANGED"
                )
            claim = reserved
            self.ledger.require_detached()
        with before_native_processing(target, route):
            if claim.state == "created":
                if isinstance(content, Path):
                    reference = await store.create_file(claim.original, content)
                else:
                    reference = await store.create(claim.original, content)
            else:
                reference = claim.reference or await store.recover(claim.original)
                await store.verify(claim.original, reference)
        async with fence():
            await self.ledger.bind(target, route, reference)

    async def restore(self, target: RetentionTarget, fence: SourceFence, destination: Path) -> bool:
        try:
            route, store, claim = await self._inspect(target, fence)
        except ConflictException as error:
            if error.code == "SOURCE_RETENTION_CHANGED" and not target.replacement:
                raise OriginalRetentionFailed() from error
            raise
        if claim.state == "unreserved":
            return False
        with before_native_processing(target, route):
            reference = claim.reference or await store.recover(claim.original)
            await store.read_file(claim.original, reference, destination, max_bytes=target.size_bytes)
        async with fence():
            await self.ledger.bind(target, route, reference)
        return True

    async def verify(self, target: RetentionTarget, fence: SourceFence, attempt_id: str) -> None:
        _, store, claim = await self._inspect(target, fence)
        if claim.reference is None or claim.attempt_id != attempt_id:
            raise ConflictException("Committed original reference differs", code="SOURCE_RETENTION_CHANGED")
        await store.verify(claim.original, claim.reference)
