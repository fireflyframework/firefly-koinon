# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bounded current-state projections; persisted facts never grant source authority."""

from sqlalchemy import select
from sqlalchemy.orm import aliased

from koinon.integrations.content_sources.sync_dtos import (
    SourceCheckFact,
    SourceCompletionFact,
    SourceMappingOperational,
    SourceRunReference,
)
from koinon.integrations.content_sources.sync_entities import SourceSyncRun, SourceSyncState


def run_reference(run):
    if run is None:
        return None
    return SourceRunReference(
        id=run.id,
        status=run.status,
        created_at=run.created_at,
        finished_at=run.finished_at,
        policy_revision=run.mapping_revision,
        completion_outcome=run.completion_outcome,
    )


def operational_projection(mapping, state, policy, runs, *, now):
    if state is None or policy is None or state.accepted_policy_id != policy.id:
        return None
    current, latest, checked, successful = runs
    checked = checked if checked is not None and checked.policy_id == policy.id else None
    successful = successful if successful is not None and successful.policy_id == policy.id else None
    check_fact = (
        SourceCheckFact(
            run_id=checked.id,
            policy_revision=checked.mapping_revision,
            checked_at=checked.source_checked_at,
            kind=checked.source_check_kind,
        )
        if checked is not None
        and checked.source_checked_at is not None
        and checked.source_check_kind in {"full", "changes"}
        else None
    )
    completion = (
        SourceCompletionFact(
            run_id=successful.id,
            policy_revision=successful.mapping_revision,
            finished_at=successful.finished_at,
            outcome=successful.completion_outcome,
        )
        if successful is not None
        and successful.finished_at is not None
        and successful.completion_outcome in {"changes_applied", "no_changes"}
        else None
    )
    schedule = policy.policy_json["request"].get("schedule", {"kind": "manual"})
    schedule_state = (
        mapping.status
        if mapping.status in {"paused", "retired", "reconnect_required"}
        else "manual"
        if schedule["kind"] == "manual"
        else "scheduled"
    )
    retry = state.scheduler_retry_not_before
    retry = retry if state.enabled and schedule_state == "scheduled" and retry and retry > now else None
    reason = (
        "reconnect_required"
        if mapping.status == "reconnect_required"
        else "requires_attention"
        if latest is not None and latest.status in {"failed", "partial"}
        else "dispatch_delayed"
        if retry
        else "unknown_outcome"
        if latest is not None and latest.status == "succeeded" and latest.completion_outcome is None
        else None
    )
    return SourceMappingOperational(
        observed_at=now,
        policy_revision=policy.revision,
        current_run=run_reference(current),
        latest_run=run_reference(latest),
        last_complete_check=check_fact,
        last_successful_sync=completion,
        next_check_at=state.next_run_at,
        schedule_state=schedule_state,
        dispatch_retry_not_before=retry,
        status_reason=reason,
    )


async def operational_runs(session, tenant, identifiers):
    """One indexed lookup per bounded candidate, without loading its history."""
    if not identifiers:
        return {}
    if len(identifiers) > 100:
        raise ValueError("Operational projection requires a bounded mapping page")
    current, latest, checked, successful = (aliased(SourceSyncRun) for _ in range(4))
    base = (
        select(SourceSyncRun.id)
        .where(
            SourceSyncRun.tenant_id == tenant,
            SourceSyncRun.mapping_id == SourceSyncState.mapping_id,
        )
        .correlate(SourceSyncState)
    )
    current_id = (
        base.where(SourceSyncRun.status.in_(("queued", "running", "reconciling"))).limit(1).scalar_subquery()
    )
    latest_id = (
        base.order_by(SourceSyncRun.created_at.desc(), SourceSyncRun.id.desc()).limit(1).scalar_subquery()
    )
    statement = (
        select(SourceSyncState.mapping_id, current, latest, checked, successful)
        .select_from(SourceSyncState)
        .where(
            SourceSyncState.tenant_id == tenant,
            SourceSyncState.mapping_id.in_(identifiers),
        )
    )
    for alias, identifier in (
        (current, current_id),
        (latest, latest_id),
        (checked, SourceSyncState.last_complete_check_run_id),
        (successful, SourceSyncState.last_successful_sync_run_id),
    ):
        statement = statement.outerjoin(
            alias,
            (alias.id == identifier)
            & (alias.tenant_id == tenant)
            & (alias.mapping_id == SourceSyncState.mapping_id),
        )
    rows = (await session.execute(statement)).all()
    return {row[0]: tuple(row[1:]) for row in rows}
