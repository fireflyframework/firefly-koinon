# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Private scheduled-command identity, independent of user control revisions."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, UUID, uuid5

from koinon.integrations.content_sources.sync_entities import SourceSyncState


def occurrence_operation(tenant, mapping, policy, occurrence):
    if occurrence.tzinfo is None:
        raise ValueError("Scheduled occurrences require a timezone")
    identity = [
        "koinon.source-occurrence.v1",
        tenant,
        mapping,
        policy,
        occurrence.astimezone(UTC).isoformat(),
    ]
    return str(uuid5(NAMESPACE_URL, json.dumps(identity, separators=(",", ":"))))


@dataclass(frozen=True, slots=True)
class ScheduledClaim:
    tenant: str
    owner: str
    mapping: str
    policy: str
    revision: int
    occurrence: datetime
    token: UUID
    expires_at: datetime
    schema_version: int

    @property
    def operation_id(self) -> str:
        return occurrence_operation(self.tenant, self.mapping, self.policy, self.occurrence)


def matches_claim(state: SourceSyncState, claim: ScheduledClaim) -> bool:
    return (
        state.tenant_id == claim.tenant
        and state.mapping_id == claim.mapping
        and state.enabled
        and state.accepted_policy_id == claim.policy
        and state.revision == claim.revision
        and state.next_run_at == claim.occurrence
        and state.scheduler_claim_token == claim.token
        and state.scheduler_claim_policy_id == claim.policy
        and state.scheduler_claim_control_revision == claim.revision
        and state.scheduler_claim_occurrence_at == claim.occurrence
        and state.scheduler_claim_until == claim.expires_at
    )


def clear_claim(state: SourceSyncState, *, reset_failures: bool = False) -> None:
    state.scheduler_claim_token = None
    state.scheduler_claim_until = None
    state.scheduler_claim_policy_id = None
    state.scheduler_claim_control_revision = None
    state.scheduler_claim_occurrence_at = None
    if reset_failures:
        state.scheduler_retry_not_before = None
        state.scheduler_failure_count = 0
