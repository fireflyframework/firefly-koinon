# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Worker contract for replacing an exact retained source file."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from pyfly.kernel import ConflictException

if TYPE_CHECKING:
    from koinon.integrations.content_sources.sync_execution import SourceRunLease
    from koinon.knowledge.bulk.ports import NativeCommit, NativeObservation, SourceIntakeAdmission


@dataclass(frozen=True, slots=True)
class SourceReplacementResult:
    outcome: Literal["acknowledged", "conflict", "unresolved"]
    operation_id: str | None
    attempt_id: str | None

    def __post_init__(self):
        if (self.operation_id is None) != (self.attempt_id is None):
            raise ValueError("Replacement operation and attempt identities must remain paired")
        if self.outcome == "acknowledged" and self.attempt_id is None:
            raise ValueError("Acknowledgement requires an exact retained attempt")


class ReplacementOperations(Protocol):
    async def execute(
        self, admission: SourceIntakeAdmission, execution: SourceRunLease
    ) -> SourceReplacementResult: ...


class PendingReplacement(Protocol):
    """One captured attempt and its original publication descriptor."""

    @property
    def operation_id(self) -> str: ...
    @property
    def attempt_id(self) -> str: ...
    @property
    def dataset(self) -> bool: ...
    @property
    def acknowledged_receipt(self) -> dict | None: ...

    async def inspect(self) -> NativeObservation: ...
    async def acknowledge(self, receipt: NativeCommit) -> SourceReplacementResult: ...
    async def verify_original(self) -> None: ...
    async def finish_prepared(self) -> SourceReplacementResult: ...
    async def resume_original(self) -> SourceReplacementResult: ...


class ReservedReplacement(Protocol):
    async def retain_original(self) -> None: ...
    async def publish(self) -> SourceReplacementResult: ...


class ReplacementWork(Protocol):
    async def recover(self) -> SourceReplacementResult | None: ...
    async def pending(self) -> PendingReplacement | None: ...
    async def reserve(self) -> ReservedReplacement: ...


class ReplacementAttempts(Protocol):
    def for_execution(self, admission: SourceIntakeAdmission, execution: SourceRunLease) -> ReplacementWork:
        """Bind all subsequent operations to the same admission and exact lease."""
        ...


def changed():
    return ConflictException("The source replacement identity changed", code="SOURCE_REPLACEMENT_CHANGED")
