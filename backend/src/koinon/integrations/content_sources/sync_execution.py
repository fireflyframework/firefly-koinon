# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exact execution identities shared by source workers and publication adapters."""

from dataclasses import dataclass
from datetime import datetime

from pyfly.kernel import ConflictException

from koinon.knowledge.bulk.ports import NativeCommit


def lost():
    return ConflictException("Source execution lease is unavailable", code="SOURCE_LEASE_LOST")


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
