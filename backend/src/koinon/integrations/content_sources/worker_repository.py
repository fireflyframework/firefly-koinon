# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bounded source slices retain canonical job ownership and exact publication identities."""

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from pyfly.container import repository
from sqlalchemy import exists, select, text

from koinon.integrations.content_sources.account_operation_dtos import (
    AccountOperationRequest,
)
from koinon.integrations.content_sources.account_operations import SourceAccountOperations
from koinon.integrations.content_sources.import_entities import SourceImportAttempt
from koinon.integrations.content_sources.mapping_entities import SourceMapping, SourceObject
from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.mapping_v2_dtos import (
    current_folder_processing,
    parse_mapping_policy,
    require_mapping_processing,
)
from koinon.integrations.content_sources.publication_entities import SourcePublicationBaseline
from koinon.integrations.content_sources.structure_publication_repository import SourceStructurePublications
from koinon.integrations.content_sources.sync_checkpoints import SourceCheckpoints
from koinon.integrations.content_sources.sync_entities import (
    SourceFolderBinding,
    SourceSyncCompletionEvidence,
    SourceSyncObservation,
    SourceSyncRun,
    SourceSyncWork,
)
from koinon.integrations.content_sources.sync_runs import SourceRunLease, SourceRunRepository, lost
from koinon.integrations.content_sources.worker_ports import (
    FinishSnapshot,
    PageSnapshot,
    SourceWorkerOperations,
    WorkerMapping,
    WorkerPolicy,
)
from koinon.jobs.entities import Job
from koinon.knowledge.bulk.entities import BulkItem
from koinon.knowledge.bulk.ports import SourceIntakeAdmission
from koinon.knowledge.bulk.repositories import BulkRepository
from koinon.knowledge.bulk.retained_originals import OriginalRetentionDeferred, OriginalRetentionFailed
from koinon.security.authority import primary_authority


def _mapping(row):
    return WorkerMapping(
        row.connection_id, row.provider, row.external_subject, row.external_tenant, row.drive_id, row.root_id
    )


def _policy(row):
    return WorkerPolicy(
        row.id,
        row.policy_sha256,
        row.authority_sha256,
        tuple(row.root_ancestry_json),
        json.dumps(row.policy_json, separators=(",", ":")).encode(),
    )


@repository(name="content_sources.worker_operations")
class SqlWorkerOperations(SourceWorkerOperations):
    def __init__(self, mappings: SourceMappings, accounts: SourceAccountOperations):
        self.mappings, self.accounts = mappings, accounts

    @asynccontextmanager
    async def _unit(self, tenant, owner, run_id):
        async with primary_authority(read_only=False, fresh=True):
            session = self.mappings.controls._require_session()
            run = await session.get(SourceSyncRun, run_id)
            if run is None or run.tenant_id != tenant:
                raise lost()
            mapping, state, policy = await self.mappings._scope(
                owner, tenant, run.mapping_id, write=True, check_api=False
            )
            yield session, mapping, state, policy, SourceRunRepository(session=session)

    async def admit_scan(self, execution, limit):
        async with self._unit(execution.tenant_id, execution.owner, execution.run_id) as values:
            session, _, state, _, records = values
            _, run, _ = await records.fenced(execution, publication=True)
            if state.scan_generation != run.scan_generation:
                raise lost()
            if state.scan_max_items is None:
                if run.page_sequence != 0 or state.scan_observed_count != 0:
                    raise lost()
                state.scan_max_items = limit
                state.revision += 1
                state.updated_at = datetime.now(UTC)
                await session.flush()
            elif state.scan_max_items != limit:
                raise lost()
            return state.scan_max_items

    async def claim(self, tenant, owner, run_id, worker_id, lease_seconds):
        async with self._unit(tenant, owner, run_id) as values:
            _, _, _, _, records = values
            connection, mapping, run = await records.identity(tenant, owner, run_id)
            job = await records._job(run)
            now = datetime.now(UTC)
            if job.available_at > now:
                return None
            if (
                job.worker_id == worker_id
                and job.status == "running"
                and job.lease_until is not None
                and job.lease_until > now
            ):
                current = SourceRunLease(
                    tenant,
                    owner,
                    mapping.id,
                    run.id,
                    job.id,
                    worker_id,
                    job.attempts,
                    run.mapping_revision,
                    run.connection_revision,
                    run.policy_id,
                    job.lease_until,
                    run.cancel_requested_at is not None
                    or mapping.status not in {"active", "paused"}
                    or mapping.revision != run.mapping_revision
                    or connection.status != "connected"
                    or connection.revision != run.connection_revision
                    or connection.refresh_operation is not None,
                )
                if not current.reconciliation_only:
                    current = await records.renew_owned(current, lease_seconds=lease_seconds)
                    if current is None:
                        raise lost()
                return current
            current = await records.claim(tenant, owner, run_id, worker_id, lease_seconds=lease_seconds)
            return current

    async def account_request(self, execution, worker_id):
        async with self._unit(execution.tenant_id, execution.owner, execution.run_id) as values:
            _, mapping, _, _, records = values
            _, run, _ = await records.fenced(execution, publication=True)
            return AccountOperationRequest(
                kind="synchronization",
                operation_id=execution.run_id,
                revision=run.page_sequence,
                generation=run.scan_generation,
                connection_id=mapping.connection_id,
                connection_revision=execution.connection_revision,
                owner=execution.owner,
                process_instance_id=worker_id,
            )

    async def page_snapshot(self, execution, permit):
        async with self._unit(execution.tenant_id, execution.owner, execution.run_id) as values:
            session, mapping, _, policy, records = values
            _, run, _ = await records.fenced(execution, publication=True)
            if run.enumeration_complete or run.counters_json.get("error_code"):
                await self.accounts.assert_current(permit, session)
                await self.accounts.finish(permit, session)
                return
            sequence, ciphertext = run.page_sequence, run.cursor_ciphertext
            request = parse_mapping_policy(policy.policy_json["request"])
            require_mapping_processing(request, self.mappings.processing, run.processing_revision)
            return PageSnapshot(
                _mapping(mapping), _policy(policy), sequence, ciphertext, run.processing_revision
            )

    async def append_page(self, execution, permit, sequence, page, cursor, folder):
        async with self._unit(execution.tenant_id, execution.owner, execution.run_id) as values:
            session, _, _, _, records = values
            await records.fenced(execution, publication=True)
            await self.accounts.assert_current(permit, session)
            await SourceCheckpoints(session=session).append(
                execution,
                sequence,
                page,
                cursor_ciphertext=cursor,
                processing_capabilities=current_folder_processing(self.mappings.processing)
                if folder
                else None,
            )
            await self.accounts.finish(permit, session)

    async def pending(self, execution):
        async with self._unit(execution.tenant_id, execution.owner, execution.run_id) as values:
            session, mapping, _, policy, records = values
            await records.fenced(execution)
            # The newest observation supplies authority for a retained work identity.
            selected = (
                select(SourceSyncObservation)
                .join(SourceSyncWork, SourceSyncWork.id == SourceSyncObservation.work_id)
                .where(
                    SourceSyncObservation.tenant_id == execution.tenant_id,
                    SourceSyncObservation.run_id == execution.run_id,
                    SourceSyncWork.status.in_(("admitted", "processing")),
                    SourceSyncObservation.remote_version.is_not(None),
                )
                .distinct(SourceSyncObservation.object_id)
                .order_by(
                    SourceSyncObservation.object_id,
                    SourceSyncObservation.page_sequence.desc(),
                    SourceSyncObservation.item_sequence.desc(),
                )
                .subquery()
            )
            from sqlalchemy.orm import aliased

            observations = aliased(SourceSyncObservation, selected)
            request = parse_mapping_policy(policy.policy_json["request"])
            ready = select(observations)
            if request.hierarchy == "preserve":
                remote_parent = observations.event_json["item"]["parents"][0].as_string()
                ready = ready.where(
                    (remote_parent == mapping.root_id)
                    | (observations.event_json["item"]["item_id"].as_string() == mapping.root_id)
                    | exists().where(
                        SourceFolderBinding.tenant_id == execution.tenant_id,
                        SourceFolderBinding.mapping_id == mapping.id,
                        SourceFolderBinding.remote_folder_id == remote_parent,
                    )
                )
            rows = list(
                (
                    await session.scalars(
                        ready.order_by(observations.page_sequence, observations.item_sequence).limit(100)
                    )
                ).all()
            )
            parents = {
                row.event_json["ancestry"][-1]
                for row in rows
                if request.hierarchy == "preserve"
                and row.event_json.get("ancestry")
                and row.event_json["ancestry"][-1] != mapping.root_id
            }
            bindings = (
                dict(
                    (
                        await session.execute(
                            select(
                                SourceFolderBinding.remote_folder_id, SourceFolderBinding.local_folder_id
                            ).where(
                                SourceFolderBinding.tenant_id == execution.tenant_id,
                                SourceFolderBinding.mapping_id == mapping.id,
                                SourceFolderBinding.remote_folder_id.in_(parents),
                            )
                        )
                    ).all()
                )
                if parents
                else {}
            )
            result = []
            for row in rows:
                ancestry = row.event_json.get("ancestry", [])
                parent = mapping.parent_id
                if request.hierarchy == "preserve" and ancestry and ancestry[-1] != mapping.root_id:
                    parent = bindings.get(ancestry[-1])
                    if parent is None:
                        # Its observed parent must be published before this slice
                        # can admit the child into the corresponding collection.
                        continue
                result.append(
                    SourceIntakeAdmission(
                        execution.tenant_id,
                        execution.owner,
                        mapping.id,
                        execution.mapping_revision,
                        execution.connection_revision,
                        execution.run_id,
                        (mapping.workspace_id, mapping.project_id, parent),
                        (SourceCheckpoints.pin(row),),
                    )
                )
            return tuple(result)

    async def defer(self, tenant, owner, run_id, execution, worker_id, delay):
        """Delay one failed slice without touching another live worker or its command identity."""
        async with primary_authority(read_only=False, fresh=True):
            session = self.mappings.controls._require_session()
            run = await session.scalar(
                select(SourceSyncRun)
                .join(SourceMapping, SourceMapping.id == SourceSyncRun.mapping_id)
                .where(
                    SourceSyncRun.id == run_id,
                    SourceSyncRun.tenant_id == tenant,
                    SourceMapping.tenant_id == tenant,
                    SourceMapping.owner == owner,
                )
                .with_for_update(of=SourceSyncRun)
                .execution_options(populate_existing=True)
            )
            if run is None:
                return False
            job = await session.scalar(
                select(Job)
                .where(
                    Job.id == run.job_id,
                    Job.tenant_id == tenant,
                    Job.resource_id == run.mapping_id,
                    Job.kind == "content.source.reconcile",
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if job is None:
                return False
            now = datetime.now(UTC)
            if (
                run.cancel_requested_at is not None
                or run.status not in {"queued", "running", "reconciling"}
                or job.status not in {"queued", "running"}
                or job.worker_id not in {None, worker_id}
                and job.lease_until is not None
                and job.lease_until > now
                or execution is not None
                and (job.id, job.worker_id, job.attempts)
                != (execution.job_id, execution.worker_id, execution.attempt)
            ):
                return False
            job.available_at = max(job.available_at, now + timedelta(seconds=delay))
            job.updated_at = now
            return True

    async def dispatch_route(self, admission, execution):
        async with self._unit(execution.tenant_id, execution.owner, execution.run_id) as values:
            session, _, _, policy, records = values
            _, run, job = await records.fenced(execution)
            require_mapping_processing(
                parse_mapping_policy(policy.policy_json["request"]),
                self.mappings.processing,
                run.processing_revision,
            )
            pin = admission.items[0]
            work = await session.get(SourceSyncWork, pin.work_id)
            origin = await session.get(SourceObject, pin.object_id)
            if (
                work is None
                or origin is None
                or (work.tenant_id, work.mapping_id, work.object_id, work.generation)
                != (admission.tenant_id, admission.mapping_id, pin.object_id, pin.generation)
            ):
                raise lost()
            if (
                policy.schema_version == 2
                and work.processing_resolution_id
                and origin.remote_kind == "file"
                and origin.published_local_revision
                and work.attempt_id is None
            ):
                route = await session.scalar(
                    text("""
                        SELECT CASE
                          WHEN producer IS NULL THEN NULL
                          WHEN resolution.processing_revision IS DISTINCT FROM producer->>'processor_revision'
                            OR :version IS DISTINCT FROM producer->>'remote_version' THEN 'replacement'
                          WHEN :metadata THEN 'metadata'
                          ELSE 'adoption'
                        END
                        FROM koinon_content_file_processing_resolutions resolution
                        CROSS JOIN LATERAL public.koinon_adoption_producer(:tenant,:mapping,:object,:revision)
                          AS prior(producer)
                        WHERE resolution.id=:resolution
                    """),
                    dict(
                        tenant=execution.tenant_id,
                        mapping=execution.mapping_id,
                        object=origin.id,
                        revision=origin.published_local_revision,
                        version=origin.remote_version,
                        metadata=work.error_code == "SOURCE_METADATA_PENDING",
                        resolution=work.processing_resolution_id,
                    ),
                )
                if route:
                    return "unresolved" if execution.reconciliation_only or run.cancel_requested_at else route
            if work.error_code == "SOURCE_METADATA_PENDING" and origin.remote_kind == "file":
                if execution.reconciliation_only or run.cancel_requested_at is not None:
                    return "unresolved"
                return "metadata"
            if (
                work.status == "imported"
                and origin.published_local_revision
                and origin.published_local_revision.startswith("spv1:")
            ):
                observation = await session.get(SourceSyncObservation, pin.observation_id)
                if (
                    observation is None
                    or (observation.tenant_id, observation.mapping_id, observation.run_id)
                    != (execution.tenant_id, execution.mapping_id, execution.run_id)
                    or SourceCheckpoints.pin(observation) != pin
                ):
                    raise lost()
                completed = await SourceStructurePublications(session).completed(
                    tenant=admission.tenant_id, work_id=pin.work_id, observation_id=pin.observation_id
                )
                if completed and completed.effective_revision == origin.published_local_revision:
                    return "acknowledged"
            attempt = await session.get(SourceImportAttempt, work.attempt_id) if work.attempt_id else None
            if attempt is not None and attempt.intake_item_id is not None:
                if work.status == "processing":
                    failure = await session.scalar(
                        select(BulkItem.error_code).where(
                            BulkItem.id == attempt.intake_item_id,
                            BulkItem.asset_id == attempt.asset_id,
                            BulkItem.source_id == attempt.source_id,
                            BulkItem.status == "failed",
                            BulkItem.error_code.in_(
                                (OriginalRetentionDeferred.code, OriginalRetentionFailed.code)
                            ),
                        )
                    )
                    if failure is not None:
                        work.status, work.error_code = "failed", failure
                # The existing Bulk worker owns exact native inspection/ACK. Creating
                # another intake or a synthetic Bulk lease would replay its command.
                return "unresolved"
            prior = await session.scalar(
                select(SourceImportAttempt.id)
                .where(
                    SourceImportAttempt.tenant_id == execution.tenant_id,
                    SourceImportAttempt.object_id == origin.id,
                )
                .limit(1)
            )
            cancelled = execution.reconciliation_only or run.cancel_requested_at is not None
            if cancelled and attempt is None:
                return "unresolved"
            kind = origin.remote_kind
        if attempt is not None or prior is not None:
            return "replacement"
        return "folder" if kind == "folder" else "file"

    async def completed_adoption(self, admission, execution):
        pin = admission.items[0]
        async with self._unit(execution.tenant_id, execution.owner, execution.run_id) as values:
            session, _, _, _, records = values
            await records.fenced(execution)
            evidence = SourceSyncCompletionEvidence
            result = await session.scalar(
                select(
                    exists().where(
                        evidence.tenant_id == execution.tenant_id,
                        evidence.mapping_id == execution.mapping_id,
                        evidence.run_id == execution.run_id,
                        evidence.work_id == pin.work_id,
                        evidence.object_id == pin.object_id,
                        evidence.generation == pin.generation,
                        evidence.publication_adoption_id == pin.work_id,
                        evidence.adoption_sha256.is_not(None),
                        evidence.outcome == "searchable_file",
                        evidence.evidence_version == 2,
                        evidence.processing_resolution_id.is_not(None),
                        evidence.attempt_id.is_not(None),
                    )
                )
            )
            return result is True

    async def require_acknowledgement(self, execution, work_id, attempt_id):
        async with self._unit(execution.tenant_id, execution.owner, execution.run_id) as values:
            session, _, _, _, records = values
            await records.fenced(execution)
            work = await session.get(SourceSyncWork, work_id)
            header = await session.get(SourcePublicationBaseline, attempt_id)
            if (
                work.attempt_id != attempt_id
                or work.status != "imported"
                or header is None
                or not header.acknowledgement_json
            ):
                raise lost()

    async def capacity_pressure(self, execution, code, used, limit):
        async with self._unit(execution.tenant_id, execution.owner, execution.run_id) as values:
            session, _, _, _, records = values
            _, run, _ = await records.fenced(execution)
            if code == "BULK_RETAINED_ITEM_LIMIT" and (used is None or limit is None):
                # charge_batch can see an administrator's concurrent policy change after preflight.
                usage = await BulkRepository(session=session).intake_usage(
                    execution.tenant_id, execution.owner
                )
                used, limit = usage.retained_items, usage.retained_item_limit
            run.counters_json = {
                **run.counters_json,
                "intake_capacity": {"code": code, "used": used, "limit": limit},
            }

    async def prepare_finish(self, execution, *, waiting_for_capacity=False):
        async with self._unit(execution.tenant_id, execution.owner, execution.run_id) as values:
            session, mapping, _, policy, records = values
            _, run, job = await records.fenced(execution)
            cancelled = run.cancel_requested_at is not None or execution.reconciliation_only
            if "intake_capacity" in run.counters_json and (cancelled or not waiting_for_capacity):
                run.counters_json = {k: v for k, v in run.counters_json.items() if k != "intake_capacity"}
            complete, blocked = run.enumeration_complete, run.counters_json.get("error_code")
            processing = await session.scalar(
                select(
                    exists().where(
                        SourceSyncWork.tenant_id == execution.tenant_id,
                        SourceRunRepository._observed_work(run.id),
                        SourceSyncWork.status == "processing",
                    )
                )
            )
            if processing:
                run.status = "reconciling"
                # Fairness advances for a performed source slice, never for lease maintenance.
                job.updated_at = datetime.now(UTC)
                return None
            return FinishSnapshot(_mapping(mapping), _policy(policy), blocked, cancelled, complete)

    async def finish(self, execution, capture, state, permit):
        async with self._unit(execution.tenant_id, execution.owner, execution.run_id) as values:
            session, _, _, policy, records = values
            _, run, job = await records.fenced(execution)
            if capture is not None:
                require_mapping_processing(
                    parse_mapping_policy(policy.policy_json["request"]),
                    self.mappings.processing,
                    run.processing_revision,
                )
                if capture.processing_revision != run.processing_revision:
                    raise lost()
            if permit is not None:
                await self.accounts.assert_current(permit, session)
            if state.blocked and not state.cancelled:
                unresolved = await session.scalar(
                    select(
                        exists().where(
                            SourceSyncWork.tenant_id == execution.tenant_id,
                            SourceRunRepository._observed_work(run.id),
                            SourceSyncWork.status.in_(("admitted", "processing")),
                        )
                    )
                )
                if not unresolved:
                    now = datetime.now(UTC)
                    run.status, run.finished_at, run.updated_at = "failed", now, now
                    job.status, job.error, job.worker_id, job.lease_until = (
                        "failed",
                        state.blocked,
                        None,
                        None,
                    )
                else:
                    run.status = "reconciling"
            elif state.cancelled or state.complete:
                await records.finish(execution, capture=capture)
            if permit is not None:
                await self.accounts.finish(permit, session)
            if run.status in {"running", "reconciling"}:
                job.updated_at = datetime.now(UTC)
            return run.status

    async def candidate(self, worker_id):
        async with primary_authority(fresh=True):
            session = self.mappings.controls._require_session()
            now = datetime.now(UTC)
            candidate = (
                await session.execute(
                    select(SourceSyncRun.tenant_id, SourceMapping.owner, SourceSyncRun.id)
                    .join(SourceMapping, SourceMapping.id == SourceSyncRun.mapping_id)
                    .join(Job, Job.id == SourceSyncRun.job_id)
                    .where(
                        SourceMapping.tenant_id == SourceSyncRun.tenant_id,
                        Job.tenant_id == SourceSyncRun.tenant_id,
                        Job.resource_id == SourceSyncRun.mapping_id,
                        Job.kind == "content.source.reconcile",
                        SourceSyncRun.status.in_(("queued", "running", "reconciling")),
                        Job.status.in_(("queued", "running")),
                        Job.available_at <= now,
                        ((Job.worker_id == worker_id) & (Job.status == "running") & (Job.lease_until > now))
                        | (
                            (Job.attempts < Job.max_attempts)
                            & (Job.lease_until.is_(None) | (Job.lease_until <= now))
                        ),
                    )
                    .order_by(Job.updated_at, Job.available_at, SourceSyncRun.tenant_id, SourceSyncRun.id)
                    .limit(1)
                )
            ).first()
        return tuple(candidate) if candidate is not None else None
