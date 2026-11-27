# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Source-run leases use canonical Jobs and never discard unknown native effects."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from time import monotonic
from typing import cast
from uuid import uuid4

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from pyfly.kernel import ConflictException
from sqlalchemy import exists, func, select, update

from koinon.integrations.content_sources.entities import PersonalSourceConnection
from koinon.integrations.content_sources.mapping_entities import SourceMapping, SourceObject
from koinon.integrations.content_sources.mapping_v2_dtos import parse_mapping_policy
from koinon.integrations.content_sources.read_authority import source_authority
from koinon.integrations.content_sources.sync_controls import SyncAuthorityCapture, source_job_time
from koinon.integrations.content_sources.sync_entities import (
    SourceFolderPublication,
    SourceImportedVersion,
    SourceMappingPolicy,
    SourceSyncCompletionEvidence,
    SourceSyncObservation,
    SourceSyncRun,
    SourceSyncState,
    SourceSyncWork,
)
from koinon.integrations.content_sources.sync_execution import (
    LeaseClock,
    SourceRunLease,
    lost,
)
from koinon.integrations.content_sources.sync_execution import (
    SourceReplacementAcknowledgementExecution as SourceReplacementAcknowledgementExecution,
)
from koinon.integrations.content_sources.sync_execution import (
    SourceReplacementExecution as SourceReplacementExecution,
)
from koinon.jobs.entities import Job


@dataclass(frozen=True, slots=True)
class SettledSourceRun:
    can_advance_feed: bool


@repository(name="content_sources.runs")
class SourceRunRepository(Repository[SourceSyncRun, str]):
    @staticmethod
    def _observed_work(run_id):
        return exists().where(
            SourceSyncObservation.run_id == run_id, SourceSyncObservation.work_id == SourceSyncWork.id
        )

    async def _completion_batch(self, run, mapping):
        """Capture at most100 checked identities; an unacknowledged result never means success."""
        from koinon.catalog.entities import CatalogEntry
        from koinon.integrations.content_sources.publication_baselines import SourcePublicationBaselines
        from koinon.integrations.content_sources.structure_publication_entities import (
            SourceStructurePublication,
        )

        session = self._require_session()
        policy = await session.get(SourceMappingPolicy, run.policy_id)
        if policy is None:
            return "incomplete"
        evidence_version = policy.schema_version
        retained = exists().where(
            SourceSyncCompletionEvidence.tenant_id == run.tenant_id,
            SourceSyncCompletionEvidence.mapping_id == run.mapping_id,
            SourceSyncCompletionEvidence.run_id == run.id,
            SourceSyncCompletionEvidence.work_id == SourceSyncWork.id,
        )
        rows = (
            await session.execute(
                select(SourceSyncWork, SourceObject)
                .join(SourceObject, SourceObject.id == SourceSyncWork.object_id)
                .where(
                    SourceSyncWork.tenant_id == run.tenant_id,
                    SourceSyncWork.mapping_id == run.mapping_id,
                    self._observed_work(run.id),
                    ~retained,
                )
                .order_by(SourceSyncWork.id)
                .limit(101)
                .with_for_update(of=(SourceSyncWork, SourceObject))
            )
        ).all()
        structural_work = [
            work.id
            for work, origin in rows[:100]
            if work.status == "imported" and (origin.published_local_revision or "").startswith("spv1:")
        ]
        structural_changes = set()
        if structural_work:
            proofs = await session.execute(
                select(SourceStructurePublication.work_id, SourceStructurePublication.proof_sha256)
                .join(
                    SourceSyncObservation,
                    SourceSyncObservation.id == SourceStructurePublication.observation_id,
                )
                .where(
                    SourceStructurePublication.tenant_id == run.tenant_id,
                    SourceStructurePublication.mapping_id == mapping.id,
                    SourceStructurePublication.work_id.in_(structural_work),
                    SourceSyncObservation.run_id == run.id,
                )
            )
            structural_changes = {(work_id, "spv1:" + digest) for work_id, digest in proofs}
        for work, origin in rows[:100]:
            if (origin.generation, origin.remote_version) != (work.generation, work.remote_version):
                return "incomplete"
            changed, outcome, attempt = False, None, None
            resolution_id, resolution_sha256 = None, None
            if work.status == "skipped" and work.error_code in {
                "SOURCE_FORMAT_UNSELECTED",
                "SOURCE_HIERARCHY_FLATTENED",
            }:
                outcome = "skipped"
            elif (
                work.status == "skipped"
                and work.error_code == "SOURCE_FORMAT_UNSUPPORTED"
                and origin.remote_kind == "file"
                and work.remote_version
            ):
                # The feed can pass this known version, but the run must still report the skipped format.
                outcome = "skipped"
            elif work.status == "imported" and origin.state == "imported" and origin.remote_kind == "file":
                try:
                    header = await SourcePublicationBaselines(session).current_origin(
                        run.tenant_id,
                        mapping.id,
                        (mapping.workspace_id, mapping.project_id),
                        origin,
                    )
                except ConflictException:
                    return "incomplete"
                version = await session.get(SourceImportedVersion, header.attempt_id)
                if (
                    work.attempt_id != header.attempt_id
                    or version is None
                    or version.native_version_id != origin.published_native_version_id
                ):
                    return "incomplete"
                if evidence_version == 2:
                    if (
                        header.evidence_version != 2
                        or header.processing_resolution_id != work.processing_resolution_id
                        or header.processing_resolution_id is None
                        or header.resolution_sha256 is None
                    ):
                        return "incomplete"
                    resolution_id, resolution_sha256 = (
                        header.processing_resolution_id,
                        header.resolution_sha256,
                    )
                attempt, outcome = header.attempt_id, "searchable_file"
                if header.descriptor_json is None:
                    return "incomplete"
                changed = (
                    header.descriptor_json["observation"]["run_id"] == run.id
                    or (work.id, origin.published_local_revision) in structural_changes
                )
            elif work.status == "imported" and origin.state == "imported" and origin.remote_kind == "folder":
                published = (
                    await session.execute(
                        select(SourceFolderPublication, SourceSyncObservation.run_id)
                        .join(CatalogEntry, CatalogEntry.id == SourceFolderPublication.local_folder_id)
                        .join(
                            SourceSyncObservation,
                            SourceSyncObservation.id == SourceFolderPublication.observation_id,
                        )
                        .where(
                            SourceFolderPublication.tenant_id == run.tenant_id,
                            SourceFolderPublication.object_id == origin.id,
                            SourceFolderPublication.work_id == work.id,
                            CatalogEntry.status == "ready",
                            CatalogEntry.mutation_revision == SourceFolderPublication.canonical_revision,
                            SourceFolderPublication.canonical_sha256 == origin.published_sha256,
                        )
                        .with_for_update(of=CatalogEntry)
                    )
                ).one_or_none()
                if (
                    published is None
                    or str(published[0].canonical_revision) != origin.published_local_revision
                ):
                    return "incomplete"
                outcome, changed = "synchronized_folder", published[1] == run.id
            if outcome is None:
                # Removed work requires an acknowledged archival vector, beyond source revocation.
                return "incomplete"
            session.add(
                SourceSyncCompletionEvidence(
                    tenant_id=run.tenant_id,
                    mapping_id=run.mapping_id,
                    run_id=run.id,
                    work_id=work.id,
                    object_id=work.object_id,
                    generation=work.generation,
                    evidence_version=evidence_version,
                    processing_resolution_id=resolution_id,
                    resolution_sha256=resolution_sha256,
                    attempt_id=attempt,
                    published_native_version_id=origin.published_native_version_id if attempt else None,
                    published_local_revision=origin.published_local_revision
                    if outcome != "skipped"
                    else None,
                    published_sha256=origin.published_sha256 if outcome != "skipped" else None,
                    outcome=outcome,
                    changed=changed,
                )
            )
        await session.flush()
        if len(rows) > 100:
            return "more"
        if not run.counters_json.get("skipped"):
            return "complete"
        has_unsupported = (
            select(SourceSyncWork.id)
            .where(
                SourceSyncWork.tenant_id == run.tenant_id,
                SourceSyncWork.mapping_id == run.mapping_id,
                self._observed_work(run.id),
                SourceSyncWork.status == "skipped",
                SourceSyncWork.error_code == "SOURCE_FORMAT_UNSUPPORTED",
            )
            .exists()
        )
        return "unsupported" if await session.scalar(select(has_unsupported)) else "complete"

    async def retire_unseen(self, lease, run, mapping, current, policy, *, predicate, reason, at):
        """Record a bounded set of independently established source removals and preserve native history."""
        from koinon.integrations.content_sources.sync_checkpoints import event_hash

        session = self._require_session()
        missing = list(
            (
                await session.scalars(
                    select(SourceObject)
                    .where(
                        SourceObject.tenant_id == lease.tenant_id,
                        SourceObject.mapping_id == mapping.id,
                        SourceObject.state.in_(("pending", "imported", "failed")),
                        predicate,
                    )
                    .order_by(SourceObject.id)
                    .limit(101)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).all()
        )
        if not missing:
            return (), False
        observations = []
        page = run.page_sequence + 1
        for position, origin in enumerate(missing[:100]):
            origin.generation += 1
            origin.state, origin.mapping_revision, origin.updated_at = (
                "removed",
                mapping.revision,
                at,
            )
            payload = {
                "reason": reason,
                "object_id": origin.id,
                "generation": origin.generation,
            }
            digest, identifier = event_hash(payload), str(uuid4())
            work = SourceSyncWork(
                id=identifier,
                tenant_id=lease.tenant_id,
                mapping_id=mapping.id,
                object_id=origin.id,
                generation=origin.generation,
                remote_version=None,
                event_sha256=digest,
                status="removed",
                error_code="SOURCE_REMOVED",
                attempt_id=None,
                expected_local_revision=origin.published_local_revision,
                expected_sha256=origin.published_sha256,
            )
            session.add(work)
            await session.flush()
            observation = SourceSyncObservation(
                id=str(uuid4()),
                tenant_id=lease.tenant_id,
                mapping_id=mapping.id,
                run_id=run.id,
                page_sequence=page,
                item_sequence=position,
                object_id=origin.id,
                generation=origin.generation,
                remote_version=None,
                event_json=payload,
                event_sha256=digest,
                work_id=identifier,
            )
            session.add(observation)
            observations.append(observation)
        run.page_sequence = page
        selected = parse_mapping_policy(policy.policy_json["request"])
        if selected.removal_policy == "pause_for_review":
            mapping.status, current.enabled, current.next_run_at = "paused", False, None
            current.revision += 1
        await session.flush()
        return tuple(observations), len(missing) > 100

    async def finish(
        self,
        lease: SourceRunLease,
        *,
        capture: SyncAuthorityCapture | None = None,
        check_kind="full",
        baseline_generation: int | None = None,
        at=None,
    ) -> bool:
        return (
            await self.settle(
                lease, capture=capture, check_kind=check_kind, baseline_generation=baseline_generation, at=at
            )
            is not None
        )

    async def settle(
        self,
        lease: SourceRunLease,
        *,
        capture: SyncAuthorityCapture | None = None,
        check_kind="full",
        baseline_generation: int | None = None,
        at=None,
    ) -> SettledSourceRun | None:
        """Settle known work and retire only an authoritative complete enumeration.

        One call retires at most100 missing objects; callers repeat the same leased
        run. Unknown native outcomes retain reconciling state and cannot complete.
        Caller owns canonical destination authority and the surrounding transaction.
        """
        session = self._require_session()
        connection, mapping, run = await self.identity(lease.tenant_id, lease.owner, lease.run_id)
        current = await session.scalar(
            select(SourceSyncState)
            .where(SourceSyncState.mapping_id == mapping.id, SourceSyncState.tenant_id == lease.tenant_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if current is None:
            raise lost()
        if check_kind not in {"full", "changes"}:
            raise lost()
        cancelled = run.cancel_requested_at is not None or mapping.status == "retired"
        work_filter = (
            SourceSyncWork.tenant_id == lease.tenant_id,
            SourceSyncWork.mapping_id == mapping.id,
            self._observed_work(run.id),
        )
        _, _, _, now = await self._fence_with_time(lease, at=at, lock_job=False)
        if cancelled:
            await session.execute(
                update(SourceSyncWork)
                .where(*work_filter, SourceSyncWork.status == "admitted", SourceSyncWork.attempt_id.is_(None))
                .values(status="removed", error_code="SOURCE_CANCELLED", updated_at=now)
            )
        counts = dict(
            (
                await session.execute(
                    select(SourceSyncWork.status, func.count())
                    .where(*work_filter)
                    .group_by(SourceSyncWork.status)
                )
            ).all()
        )
        if not cancelled and counts.get("admitted") and "intake_capacity" in run.counters_json:
            counts["intake_capacity"] = run.counters_json["intake_capacity"]
        run.counters_json, run.updated_at = counts, now
        if counts.get("processing", 0):
            run.status = "reconciling"
            await session.flush()
            return None
        if counts.get("admitted", 0):
            await session.flush()
            return None
        if not cancelled:
            if not run.enumeration_complete:
                await session.flush()
                return None
            policy = await session.get(SourceMappingPolicy, run.policy_id)
            if (
                capture is None
                or current is None
                or policy is None
                or policy.accepted_at is None
                or current.accepted_policy_id != policy.id
                or mapping.revision != run.mapping_revision
                or mapping.status not in {"active", "paused"}
                or connection.status != "connected"
                or connection.refresh_operation is not None
                or connection.secret_ciphertext is None
                or connection.revision != capture.connection_revision
                or connection.revision != run.connection_revision
                or policy.authority_sha256 != capture.authority_sha256
                or source_authority(connection)[1] != capture.authority_sha256
                or (capture.policy_id, capture.policy_sha256) != (policy.id, policy.policy_sha256)
            ):
                raise lost()
            if baseline_generation is None:
                unseen = ~exists().where(
                    SourceSyncObservation.run_id == run.id, SourceSyncObservation.object_id == SourceObject.id
                )
            else:
                unseen = SourceObject.last_complete_scan_generation.is_distinct_from(baseline_generation)
            if check_kind == "full":
                missing, more = await self.retire_unseen(
                    lease,
                    run,
                    mapping,
                    current,
                    policy,
                    predicate=unseen,
                    reason="missing_from_complete_scan",
                    at=now,
                )
            else:
                missing, more = (), False
            if missing:
                counts = dict(
                    (
                        await session.execute(
                            select(SourceSyncWork.status, func.count())
                            .where(*work_filter)
                            .group_by(SourceSyncWork.status)
                        )
                    ).all()
                )
                run.counters_json = counts
                if more:
                    return None
        qualification = None
        completion_changed = False
        if not cancelled and run.processing_revision is not None:
            if capture is None or capture.processing_revision != run.processing_revision:
                raise lost()
            qualification = await self._completion_batch(run, mapping)
            if qualification == "more":
                return None
            if qualification == "complete":
                completion_changed = await session.scalar(
                    select(
                        exists().where(
                            SourceSyncCompletionEvidence.tenant_id == run.tenant_id,
                            SourceSyncCompletionEvidence.mapping_id == mapping.id,
                            SourceSyncCompletionEvidence.run_id == run.id,
                            SourceSyncCompletionEvidence.changed.is_(True),
                        )
                    )
                )
        if not cancelled:
            if check_kind == "full":
                current.last_complete_scan_generation = baseline_generation or run.scan_generation
            current.cursor_ciphertext = run.cursor_ciphertext
            current.revision += 1
            current.updated_at = now
        # The canonical Job is last in the lock order and settles in the same commit.
        _, run, job, now = await self._fence_with_time(lease, at=at)
        run.status = (
            "cancelled"
            if cancelled
            else "partial"
            if counts.get("failed", 0)
            or counts.get("conflict", 0)
            or qualification in {"incomplete", "unsupported"}
            else "succeeded"
        )
        run.finished_at, run.updated_at = now, now
        if qualification is not None:
            run.source_checked_at, run.source_check_kind = now, check_kind
            current.last_complete_check_run_id = run.id
            if qualification == "complete":
                run.completion_outcome = "changes_applied" if completion_changed else "no_changes"
                policy = await session.get(SourceMappingPolicy, run.policy_id)
                if policy is None:
                    raise lost()
                run.completion_evidence_version = policy.schema_version
                current.last_successful_sync_run_id = run.id
        job.status = "cancelled" if cancelled else "succeeded"
        job.result, job.progress, job.error = {"run_id": run.id, "status": run.status}, 100, None
        job.worker_id, job.lease_until, job.updated_at = None, None, now
        await session.flush()
        return SettledSourceRun(
            can_advance_feed=run.status == "succeeded"
            or (
                run.status == "partial"
                and qualification == "unsupported"
                and not counts.get("failed")
                and not counts.get("conflict")
            )
        )

    async def identity(self, tenant: str, owner: str, run_id: str):
        """Caller holds canonical destination authority before this lock sequence."""
        session = self._require_session()
        connection = await session.scalar(
            select(PersonalSourceConnection)
            .join(
                SourceMapping,
                SourceMapping.connection_id == PersonalSourceConnection.id,
            )
            .join(SourceSyncRun, SourceSyncRun.mapping_id == SourceMapping.id)
            .where(
                SourceSyncRun.id == run_id,
                SourceSyncRun.tenant_id == tenant,
                SourceMapping.tenant_id == tenant,
                SourceMapping.owner == owner,
                PersonalSourceConnection.tenant_id == tenant,
                PersonalSourceConnection.owner == owner,
            )
            .with_for_update(of=PersonalSourceConnection)
            .execution_options(populate_existing=True)
        )
        if connection is None:
            raise lost()
        mapping = await session.scalar(
            select(SourceMapping)
            .join(
                SourceSyncRun,
                SourceSyncRun.mapping_id == SourceMapping.id,
            )
            .where(
                SourceSyncRun.id == run_id, SourceMapping.tenant_id == tenant, SourceMapping.owner == owner
            )
            .with_for_update(of=SourceMapping)
            .execution_options(populate_existing=True)
        )
        run = await session.scalar(
            select(SourceSyncRun)
            .where(
                SourceSyncRun.id == run_id,
                SourceSyncRun.tenant_id == tenant,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if mapping is None or run is None or run.mapping_id != mapping.id:
            raise lost()
        return connection, mapping, run

    async def _job(self, run, *, lock=True):
        statement = select(Job)
        statement = statement.where(
            Job.id == run.job_id,
            Job.tenant_id == run.tenant_id,
            Job.resource_id == run.mapping_id,
            Job.kind == "content.source.reconcile",
        ).execution_options(populate_existing=True)
        if lock:
            statement = statement.with_for_update()
        job = await self._require_session().scalar(statement)
        if job is None:
            raise lost()
        return job

    async def claim(self, tenant, owner, run_id, worker, *, at=None, lease_seconds=120, retain_owned=False):
        if not isinstance(worker, str) or not 1 <= len(worker) <= 64 or not 30 <= lease_seconds <= 3600:
            raise ValueError("Use bounded source worker and lease")
        connection, mapping, run = await self.identity(tenant, owner, run_id)
        if run.status not in {"queued", "running", "reconciling"}:
            return None
        job = await self._job(run)
        started = monotonic()
        now = at if at is not None else await source_job_time(self._require_session())
        if job.available_at > now or job.status not in {"queued", "running"}:
            return None
        live = job.status == "running" and job.lease_until is not None and job.lease_until > now
        if live and (not retain_owned or job.worker_id != worker):
            return None
        if not live and job.attempts >= job.max_attempts:
            return None
        inspection_only = (
            run.cancel_requested_at is not None
            or mapping.status not in {"active", "paused"}
            or mapping.revision != run.mapping_revision
            or connection.status != "connected"
            or connection.revision != run.connection_revision
            or connection.refresh_operation is not None
        )
        if not live:
            recovery = job.attempts > 0 or job.status == "running" or run.status == "reconciling"
            job.status, job.worker_id, job.lease_until = (
                "running",
                worker,
                now + timedelta(seconds=lease_seconds),
            )
            job.attempts += 1
            job.updated_at = run.updated_at = now
            run.status = "reconciling" if recovery or inspection_only else "running"
            await self._require_session().flush()
        lease = SourceRunLease(
            tenant,
            owner,
            mapping.id,
            run.id,
            job.id,
            worker,
            job.attempts,
            run.mapping_revision,
            run.connection_revision,
            run.policy_id,
            cast(datetime, job.lease_until),
            inspection_only,
            LeaseClock(now, started),
        )

        if live and not inspection_only:
            renewed = await self.renew_owned(lease, lease_seconds=lease_seconds)
            if renewed is None:
                raise lost()
            return renewed
        return lease

    async def fenced(self, lease: SourceRunLease, *, at=None, publication=False, lock_job=True):
        mapping, run, job, _ = await self._fence_with_time(
            lease, at=at, publication=publication, lock_job=lock_job
        )
        return mapping, run, job

    async def _fence_with_time(self, lease, *, at=None, publication=False, lock_job=True):
        connection, mapping, run = await self.identity(lease.tenant_id, lease.owner, lease.run_id)
        job = await self._job(run, lock=lock_job)
        now = at if at is not None else await source_job_time(self._require_session())
        if (
            (run.mapping_id, run.job_id, run.mapping_revision, run.connection_revision, run.policy_id)
            != (
                lease.mapping_id,
                lease.job_id,
                lease.mapping_revision,
                lease.connection_revision,
                lease.policy_id,
            )
            or run.status not in {"running", "reconciling"}
            or job.status != "running"
            or job.worker_id != lease.worker_id
            or job.attempts != lease.attempt
            or job.lease_until is None
            or job.lease_until <= now
        ):
            raise lost()
        if publication and (
            lease.reconciliation_only
            or run.cancel_requested_at is not None
            or mapping.status not in {"active", "paused"}
            or mapping.revision != run.mapping_revision
            or connection.status != "connected"
            or connection.revision != run.connection_revision
            or connection.refresh_operation is not None
            or connection.secret_ciphertext is None
        ):
            raise lost()
        return mapping, run, job, now

    async def renew(self, lease: SourceRunLease, *, at=None, lease_seconds=120):
        if not 30 <= lease_seconds <= 3600:
            raise ValueError("Use a bounded lease")
        _, run, job, now = await self._fence_with_time(lease, at=at)
        job.lease_until = max(cast(datetime, job.lease_until), now + timedelta(seconds=lease_seconds))
        job.updated_at = run.updated_at = now
        await self._require_session().flush()

    async def renew_owned(self, lease: SourceRunLease, *, lease_seconds: int) -> SourceRunLease | None:
        """Renew exact live ownership, without touching attempts or scheduler ordering."""
        if type(lease_seconds) is not int or not 300 <= lease_seconds <= 3600:
            raise ValueError("Use a bounded source heartbeat lease")
        session = self._require_session()
        # Closed scalar projections preserve lock order without hydrating retained content.
        connection = await session.scalar(
            select(PersonalSourceConnection.id)
            .join(SourceMapping, SourceMapping.connection_id == PersonalSourceConnection.id)
            .where(
                SourceMapping.id == lease.mapping_id,
                SourceMapping.tenant_id == lease.tenant_id,
                SourceMapping.owner == lease.owner,
                PersonalSourceConnection.tenant_id == lease.tenant_id,
                PersonalSourceConnection.owner == lease.owner,
                PersonalSourceConnection.status == "connected",
                PersonalSourceConnection.revision == lease.connection_revision,
                PersonalSourceConnection.refresh_operation.is_(None),
                PersonalSourceConnection.secret_ciphertext.is_not(None),
            )
            .with_for_update(of=PersonalSourceConnection)
        )
        if connection is None or lease.reconciliation_only:
            return None
        mapping = await session.scalar(
            select(SourceMapping.id)
            .where(
                SourceMapping.id == lease.mapping_id,
                SourceMapping.tenant_id == lease.tenant_id,
                SourceMapping.owner == lease.owner,
                SourceMapping.connection_id == connection,
                SourceMapping.revision == lease.mapping_revision,
                SourceMapping.status.in_(("active", "paused")),
            )
            .with_for_update()
        )
        if mapping is None:
            return None
        run = await session.scalar(
            select(SourceSyncRun.id)
            .where(
                SourceSyncRun.id == lease.run_id,
                SourceSyncRun.tenant_id == lease.tenant_id,
                SourceSyncRun.mapping_id == lease.mapping_id,
                SourceSyncRun.job_id == lease.job_id,
                SourceSyncRun.mapping_revision == lease.mapping_revision,
                SourceSyncRun.connection_revision == lease.connection_revision,
                SourceSyncRun.policy_id == lease.policy_id,
                SourceSyncRun.status.in_(("running", "reconciling")),
                SourceSyncRun.cancel_requested_at.is_(None),
                exists().where(
                    SourceSyncState.mapping_id == lease.mapping_id,
                    SourceSyncState.tenant_id == lease.tenant_id,
                    SourceSyncState.accepted_policy_id == lease.policy_id,
                ),
                exists().where(
                    SourceMappingPolicy.id == lease.policy_id,
                    SourceMappingPolicy.tenant_id == lease.tenant_id,
                    SourceMappingPolicy.mapping_id == lease.mapping_id,
                    SourceMappingPolicy.owner == lease.owner,
                    SourceMappingPolicy.accepted_at.is_not(None),
                ),
            )
            .with_for_update()
        )
        if run is None:
            return None
        job = (
            await session.execute(
                select(Job.worker_id, Job.attempts, Job.lease_until)
                .where(
                    Job.id == lease.job_id,
                    Job.tenant_id == lease.tenant_id,
                    Job.resource_id == lease.mapping_id,
                    Job.kind == "content.source.reconcile",
                    Job.status == "running",
                )
                .with_for_update()
            )
        ).first()
        started = monotonic()
        now = await source_job_time(session)
        if (
            job is None
            or job.worker_id != lease.worker_id
            or job.attempts != lease.attempt
            or job.lease_until is None
            or job.lease_until <= now
        ):
            return None
        # A heartbeat may extend an existing grant, but cannot withdraw time already granted.
        expiry = max(job.lease_until, now + timedelta(seconds=lease_seconds))
        await session.execute(update(Job).where(Job.id == lease.job_id).values(lease_until=expiry))
        return replace(lease, expires_at=expiry, clock=LeaseClock(now, started))
