# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exact execution identities shared by source workers and publication adapters."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic

from pyfly.kernel import ConflictException

from koinon.knowledge.bulk.ports import NativeCommit


def lost():
    return ConflictException("Source execution lease is unavailable", code="SOURCE_LEASE_LOST")


@dataclass(frozen=True, slots=True)
class LeaseClock:
    """Pair grant time with this process's monotonic reading before fetching it."""

    observed_at: datetime
    monotonic_at: float

    @classmethod
    def local(cls) -> "LeaseClock":
        started = monotonic()
        return cls(datetime.now(UTC), started)


@dataclass(frozen=True, slots=True)
class SourceRunLease:
    tenant_id: str
    owner: str
    mapping_id: str
    run_id: str
    job_id: str
    worker_id: str
    attempt: int
    mapping_revision: int
    connection_revision: int
    policy_id: str
    expires_at: datetime
    reconciliation_only: bool
    clock: LeaseClock = field(default_factory=LeaseClock.local, compare=False, repr=False)

    def seconds_remaining(self) -> float:
        """Remaining local work budget; persistence still checks the live database grant."""
        elapsed = monotonic() - self.clock.monotonic_at
        return (self.expires_at - self.clock.observed_at).total_seconds() - elapsed


@dataclass(frozen=True, slots=True)
class SourceReplacementExecution:
    run_lease: SourceRunLease
    attempt_id: str
    content_operation_id: str


@dataclass(frozen=True, slots=True)
class SourceReplacementAcknowledgementExecution:
    """Confirm one persisted native receipt without granting producer execution."""

    run_lease: SourceRunLease
    attempt_id: str
    content_operation_id: str
    receipt: NativeCommit
