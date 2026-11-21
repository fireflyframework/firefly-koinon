# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bounded source slices retain canonical job ownership and exact publication identities."""

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from pyfly.container import repository
from sqlalchemy import cast, exists, select, text, update
from sqlalchemy.dialects.postgresql import JSONB

from koinon.integrations.content_sources.account_operation_dtos import (
    AccountOperationRequest,
)
from koinon.integrations.content_sources.account_operations import SourceAccountOperations
from koinon.integrations.content_sources.dtos import Account, SourceScope
from koinon.integrations.content_sources.feed_entities import SourceFeedResolution, SourceFeedState
from koinon.integrations.content_sources.feed_ports import FeedScope
from koinon.integrations.content_sources.feed_repository import FeedRepository
from koinon.integrations.content_sources.import_entities import SourceImportAttempt
from koinon.integrations.content_sources.mapping_entities import SourceMapping, SourceObject
from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.mapping_v2_dtos import (
    AcceptedFolderMappingPolicy,
    current_folder_processing,
    parse_mapping_policy,
    require_mapping_processing,
)
from koinon.integrations.content_sources.publication_entities import SourcePublicationBaseline
from koinon.integrations.content_sources.read_authority import source_authority
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.integrations.content_sources.structure_publication_repository import SourceStructurePublications
from koinon.integrations.content_sources.sync_checkpoints import SourceCheckpoints
from koinon.integrations.content_sources.sync_entities import (
    SourceFolderBinding,
    SourceMappingPolicy,
    SourceSyncCompletionEvidence,
    SourceSyncObservation,
    SourceSyncRun,
    SourceSyncWork,
)
from koinon.integrations.content_sources.sync_runs import SourceRunLease, SourceRunRepository, lost
from koinon.integrations.content_sources.sync_walk import WalkItem, WalkPage
from koinon.integrations.content_sources.worker_ports import (
    FinishSnapshot,
    PageSnapshot,
    SourceWorkerOperations,
    WorkerExpansion,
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
    def __init__(
        self,
        mappings: SourceMappings,
        accounts: SourceAccountOperations,
        settings: ContentSourceSettings | None = None,
    ):
        self.mappings, self.accounts = mappings, accounts
        self.settings = settings or ContentSourceSettings()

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
            session, mapping, state, policy, records = values
            _, run, _ = await records.fenced(execution, publication=True, lock_job=False)
            await self.accounts.assert_current(permit, session)
            if run.enumeration_complete or run.counters_json.get("error_code"):
                await self.accounts.assert_current(permit, session)
                await self.accounts.finish(permit, session)
                return
            sequence, ciphertext = run.page_sequence, run.cursor_ciphertext
            request = parse_mapping_policy(policy.policy_json["request"])
            require_mapping_processing(request, self.mappings.processing, run.processing_revision)
            feed, resolutions, expansion, carried = None, (), None, ()
            completed_inventory = False
            if isinstance(request, AcceptedFolderMappingPolicy):
                scope = self._feed_scope(execution, mapping, policy, request)
                repo = self._feed_repo(session, state)
                stored = await session.get(
                    SourceFeedState, (scope.tenant_id, scope.mapping_id), with_for_update=True
                )
                if stored is not None and stored.policy_id != policy.id:
                    prior = await session.get(SourceMappingPolicy, stored.policy_id)
                    if prior is None or prior.mapping_id != mapping.id or prior.owner != execution.owner:
                        raise lost()
                    prior_scope = self._feed_scope(
                        execution, mapping, prior, parse_mapping_policy(prior.policy_json["request"])
                    )
                    await repo.recovery(await repo.snapshot(prior_scope), replacement=scope)
                feed = await repo.snapshot(scope)
                generation = await repo.generation_for(feed, execution.run_id)
                completed_inventory = (
                    feed.mode == "incremental" and state.last_complete_scan_generation >= generation
                )
                if feed.terminal:
                    resolutions = (await repo.pending(scope)).items
                    if not resolutions:
                        active = await repo.pending_expansions(scope, 1)
                        if active and active[0].kind in {"refresh_descendants", "walk_google_subtree"}:
                            row = active[0]
                            expansion = WorkerExpansion(
                                row.receipt_id,
                                row.ordinal,
                                row.folder_id,
                                row.kind,
                                row.position,
                                row.resume_ciphertext,
                            )
                    if not resolutions and expansion is None:
                        carried = await self._carried_objects(session, feed, run, repo, state)
            return PageSnapshot(
                _mapping(mapping),
                _policy(policy),
                sequence,
                ciphertext,
                run.processing_revision,
                feed,
                resolutions,
                expansion,
                carried,
                completed_inventory,
            )

    @staticmethod
    def _feed_scope(execution, mapping, policy, request):
        account = Account(mapping.provider, mapping.external_subject, mapping.external_tenant)
        return FeedScope(
            execution.tenant_id,
            execution.owner,
            mapping.id,
            mapping.connection_id,
            SourceScope(account, mapping.drive_id),
            mapping.root_id,
            policy.id,
            policy.policy_sha256,
            policy.authority_sha256,
            request.recursive,
            tuple(request.excluded_ids),
        )

    def _feed_repo(self, session, state):
        return FeedRepository(
            session,
            max_items=state.scan_max_items,
            max_bytes=self.settings.sync_validation_max_retained_bytes_per_tenant,
        )

    @asynccontextmanager
    async def _feed_write(self, execution, permit, expected, capture):
        async with self._unit(execution.tenant_id, execution.owner, execution.run_id) as values:
            session, mapping, state, policy, records = values
            connection, _, run = await records.identity(
                execution.tenant_id, execution.owner, execution.run_id
            )
            request = parse_mapping_policy(policy.policy_json["request"])
            require_mapping_processing(request, self.mappings.processing, run.processing_revision)
            if (
                state.accepted_policy_id != run.policy_id
                or self._feed_scope(execution, mapping, policy, request) != expected.scope
                or (
                    capture.policy_id,
                    capture.policy_sha256,
                    capture.authority_sha256,
                    capture.connection_revision,
                    capture.processing_revision,
                )
                != (
                    policy.id,
                    policy.policy_sha256,
                    source_authority(connection)[1],
                    connection.revision,
                    run.processing_revision,
                )
                or policy.authority_sha256 != capture.authority_sha256
            ):
                raise lost()
            await self.accounts.assert_current(permit, session)
            repo = self._feed_repo(session, state)
            yield session, repo, run, state
            await records.fenced(execution, publication=True)
            await self.accounts.finish(permit, session)

    async def feed_capacity(self, execution):
        # The over-limit append rolled back, including its cursor and any new obligations.
        async with self._unit(execution.tenant_id, execution.owner, execution.run_id) as values:
            _, _, _, _, records = values
            _, run, _ = await records.fenced(execution, publication=True)
            run.counters_json = {**run.counters_json, "error_code": "SOURCE_FEED_CAPACITY"}

    async def seed_feed(self, execution, permit, expected, sealed, capture):
        async with self._feed_write(execution, permit, expected, capture) as (_, repo, _, _):
            await repo.seed_baseline(expected, sealed)

    async def append_feed(self, execution, permit, expected, page):
        async with self._feed_write(execution, permit, expected, page.authority_capture) as (_, repo, _, _):
            await repo.append(expected, page, execution.run_id)

    async def recover_feed(self, execution, permit, expected, capture):
        async with self._feed_write(execution, permit, expected, capture) as (_, repo, run, _):
            await repo.recovery(expected)
            run.cursor_ciphertext = None
            if run.page_sequence:
                run.counters_json = {**run.counters_json, "error_code": "SOURCE_RESYNC_REQUIRED"}

    async def append_page(self, execution, permit, sequence, page, cursor, folder, feed=None, capture=None):
        if feed is not None:
            async with self._feed_write(execution, permit, feed, capture) as (session, repo, run, _):
                generation = await repo.generation_for(feed, execution.run_id)
                await SourceCheckpoints(session=session).append(
                    execution,
                    sequence,
                    page,
                    cursor_ciphertext=cursor,
                    processing_capabilities=current_folder_processing(self.mappings.processing),
                    inventory_generation=generation,
                    feed_page=True,
                )
                if page.complete and not run.counters_json.get("error_code"):
                    await repo.begin_catchup(feed)
            return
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

    @staticmethod
    async def _inventory_generation(repo, expected, run, state):
        generation = await repo.generation_for(expected, run.id)
        if expected.mode != "incremental" or state.last_complete_scan_generation < generation:
            return generation
        return None

    async def _carried_objects(self, session, expected, run, repo, state):
        # Settlement rows pin work across producing leases. A cancelled Google walk may
        # have admitted an item before the first change page; its inventory generation pins it.
        resolution = SourceFeedResolution
        affected = exists().where(
            resolution.tenant_id == run.tenant_id,
            resolution.mapping_id == run.mapping_id,
            resolution.epoch == expected.epoch,
            resolution.cycle == expected.cycle,
            resolution.object_id == SourceObject.id,
            resolution.work_id.is_not(None),
        )
        retained = exists().where(
            SourceSyncWork.tenant_id == run.tenant_id,
            SourceSyncWork.mapping_id == run.mapping_id,
            SourceSyncWork.object_id == SourceObject.id,
            SourceSyncWork.generation == SourceObject.generation,
            SourceSyncWork.status.in_(("admitted", "processing"))
            | ((SourceSyncWork.status == "removed") & (SourceSyncWork.error_code == "SOURCE_CANCELLED")),
        )
        affected |= retained
        generation = await self._inventory_generation(repo, expected, run, state)
        if generation is not None:
            affected |= SourceObject.last_complete_scan_generation == generation
        observed = exists().where(
            SourceSyncObservation.run_id == run.id,
            SourceSyncObservation.object_id == SourceObject.id,
        )
        query = (
            select(SourceObject.id, SourceObject.item_id, SourceObject.generation)
            .where(
                SourceObject.tenant_id == run.tenant_id,
                SourceObject.mapping_id == run.mapping_id,
                SourceObject.state.in_(("pending", "imported", "failed")),
                affected,
                ~observed,
            )
            .order_by(SourceObject.id)
            .limit(100)
        )
        return tuple(tuple(row) for row in await session.execute(query))

    async def resume_feed(self, execution, permit, expected, carried, page, absent_ids, capture):
        async with self._feed_write(execution, permit, expected, capture) as (session, repo, run, state):
            if (
                await repo.snapshot(expected.scope) != expected
                or await self._carried_objects(session, expected, run, repo, state) != carried
            ):
                raise lost()
            if page.items:
                await SourceCheckpoints(session=session).append(
                    execution,
                    run.page_sequence,
                    page,
                    cursor_ciphertext=None,
                    processing_capabilities=current_folder_processing(self.mappings.processing),
                    inventory_generation=await self._inventory_generation(repo, expected, run, state),
                    feed_page=True,
                    charge_scan=False,
                )
            if absent_ids:
                await SourceRunRepository(session=session).retire_unseen(
                    execution,
                    run,
                    await session.get(SourceMapping, execution.mapping_id),
                    state,
                    await session.get(SourceMappingPolicy, execution.policy_id),
                    predicate=SourceObject.id.in_(absent_ids),
                    reason="no_longer_in_authorized_scope",
                    at=datetime.now(UTC),
                )

    async def resolve_feed(self, execution, permit, expected, resolutions, results, capture):
        async with self._feed_write(execution, permit, expected, capture) as (session, repo, run, state):
            if await repo.snapshot(expected.scope) != expected or not expected.terminal:
                raise lost()
            generation = await self._inventory_generation(repo, expected, run, state)
            scope = expected.scope
            if any(result.authority_capture != capture for result in results):
                raise lost()
            unknown_removal = any(
                resolution.known_object_id is None and result.evidence == "ambiguous_removal"
                for resolution, result in zip(resolutions, results, strict=True)
            )
            if unknown_removal and generation is not None:
                # A partial first inventory cannot establish the former membership of a tombstone.
                await repo.recovery(expected)
                run.cursor_ciphertext = None
                run.counters_json = {**run.counters_json, "error_code": "SOURCE_RESYNC_REQUIRED"}
                return
            for resolution in sorted(resolutions, key=lambda item: item.known_object_id or item.item_id):
                await repo.lock_resolution(scope, resolution)
            included = tuple(
                WalkItem(result.current_item, result.ancestry)
                for result in results
                if result.current_item is not None
            )
            admitted = {}
            if included:
                await SourceCheckpoints(session=session).append(
                    execution,
                    run.page_sequence,
                    WalkPage(included, None, True, len(included)),
                    cursor_ciphertext=None,
                    processing_capabilities=current_folder_processing(self.mappings.processing),
                    inventory_generation=generation,
                    feed_page=True,
                    charge_scan=False,
                )
                rows = await session.scalars(
                    select(SourceSyncObservation).where(
                        SourceSyncObservation.run_id == run.id,
                        SourceSyncObservation.page_sequence == run.page_sequence,
                    )
                )
                admitted = {row.event_json["item"]["item_id"]: row for row in rows}
            mapping = await session.get(SourceMapping, scope.mapping_id)
            policy = await session.get(SourceMappingPolicy, scope.policy_id)
            records = SourceRunRepository(session=session)
            absent = {
                event.known_object_id: event.item_id
                for event, result in zip(resolutions, results, strict=True)
                if event.known_object_id is not None
                and result.evidence != "root"
                and result.current_item is None
                and not result.expansion
            }
            if absent:
                removed, _ = await records.retire_unseen(
                    execution,
                    run,
                    mapping,
                    state,
                    policy,
                    predicate=SourceObject.id.in_(absent),
                    reason="no_longer_in_authorized_scope",
                    at=datetime.now(UTC),
                )
                admitted.update({absent[row.object_id]: row for row in removed})
            for resolution, result in zip(resolutions, results, strict=True):
                row = admitted.get(result.item_id)
                await repo.settle(
                    scope,
                    resolution,
                    result,
                    object_id=row.object_id if row else None,
                    generation=row.generation if row else None,
                    work_id=row.work_id if row else None,
                    observation_id=row.id if row else None,
                )
            if (await repo.pending(scope, 1)).items or await self._carried_objects(
                session, expected, run, repo, state
            ):
                return
            waiting = await session.scalar(
                select(
                    exists().where(
                        SourceFeedResolution.tenant_id == scope.tenant_id,
                        SourceFeedResolution.mapping_id == scope.mapping_id,
                        SourceFeedResolution.epoch == expected.epoch,
                        SourceFeedResolution.cycle == expected.cycle,
                        SourceFeedResolution.state == "pending",
                    )
                )
            )
            if waiting:
                return
            expansions = await repo.pending_expansions(scope, 1)
            if expansions and expansions[0].kind in {"refresh_descendants", "walk_google_subtree"}:
                return
            if expansions and expected.mode in {"incremental", "catchup"}:
                # Membership is uncertain. Retain ancestor invalidation through the new inventory.
                await repo.recovery(expected)
                run.cursor_ciphertext = None
                if expected.mode == "catchup":
                    run.counters_json = {**run.counters_json, "error_code": "SOURCE_RESYNC_REQUIRED"}
                return
            if generation is not None:
                _, more = await records.retire_unseen(
                    execution,
                    run,
                    mapping,
                    state,
                    policy,
                    predicate=SourceObject.last_complete_scan_generation.is_distinct_from(generation),
                    reason="missing_from_complete_scan",
                    at=datetime.now(UTC),
                )
                if more:
                    return
            if expansions:
                expansion = expansions[0]
                if expansion.kind != "invalidate_descendants":
                    raise lost()
                await repo.advance_expansion(
                    scope, expansion.receipt_id, expansion.ordinal, expansion.position, None
                )
                return
            if expected.epoch > 1 and expected.mode in {"recovery", "catchup"}:
                if generation is None:
                    raise lost()
                if await self._reconcile_prior_page(repo, run, expected, generation):
                    return
            if await self._retire_superseded(session, run):
                return
            live = await session.get(SourceFeedState, (scope.tenant_id, scope.mapping_id))
            if live.outstanding:
                return
            if run.counters_json.get("subtree_catchup"):
                run.counters_json = {k: v for k, v in run.counters_json.items() if k != "subtree_catchup"}
                await repo.close_cycle(expected)
                return
            run.enumeration_complete = True

    @staticmethod
    async def _reconcile_prior_page(repo, run, expected, generation):
        binding = [expected.scope.scope_sha256, expected.epoch, expected.cycle, expected.revision]
        key = "prior_epoch_position"
        saved = run.counters_json.get(key)
        after = None
        if saved is not None and saved.get("binding") == binding:
            position = saved.get("after")
            if (
                not isinstance(position, list)
                or len(position) != 4
                or any(type(part) is not int or part < 0 for part in position)
            ):
                raise lost()
            after = tuple(position)
        page = await repo.reconcile_previous_epoch(expected, generation, after=after)
        if page.next_position is not None:
            run.counters_json = {
                **run.counters_json,
                key: {"binding": binding, "after": list(page.next_position)},
            }
            return True
        if saved is not None:
            # Wrap to the beginning on the next slice to revisit temporarily ineligible rows.
            run.counters_json = {name: value for name, value in run.counters_json.items() if name != key}
        return False

    @staticmethod
    async def _retire_superseded(session, run):
        # The walk can admit a file before the catch-up page reports a newer version.
        # Only work with no native producer can be settled here.
        work = SourceSyncWork
        older = (
            select(work.id)
            .join(SourceObject, SourceObject.id == work.object_id)
            .where(
                work.tenant_id == run.tenant_id,
                work.mapping_id == run.mapping_id,
                SourceRunRepository._observed_work(run.id),
                work.generation < SourceObject.generation,
                work.status == "admitted",
                work.attempt_id.is_(None),
                ~exists().where(
                    SourceImportAttempt.tenant_id == run.tenant_id,
                    SourceImportAttempt.mapping_id == run.mapping_id,
                    SourceImportAttempt.object_id == work.object_id,
                    SourceImportAttempt.generation == work.generation,
                ),
            )
            .order_by(work.id)
            .limit(101)
        )
        ids = tuple(await session.scalars(older))
        if ids:
            await session.execute(
                update(work)
                .where(work.id.in_(ids[:100]))
                .values(
                    status="removed", error_code="SOURCE_GENERATION_SUPERSEDED", updated_at=datetime.now(UTC)
                )
            )
        return len(ids) > 100

    async def expansion_members(self, execution, permit, expected, expansion, after, capture):
        async with self._unit(execution.tenant_id, execution.owner, execution.run_id) as values:
            session, _, state, _, records = values
            await records.fenced(execution, publication=True)
            await self.accounts.assert_current(permit, session)
            repo = self._feed_repo(session, state)
            if await repo.snapshot(expected.scope) != expected:
                raise lost()
            query = select(SourceObject.id, SourceObject.item_id).where(
                SourceObject.tenant_id == execution.tenant_id,
                SourceObject.mapping_id == execution.mapping_id,
                cast(SourceObject.remote_ancestry_json, JSONB).contains([expansion.folder_id]),
            )
            if after is not None:
                query = query.where(SourceObject.id > after)
            return tuple(
                (row.id, row.item_id)
                for row in await session.execute(query.order_by(SourceObject.id).limit(101))
            )

    async def advance_expansion(
        self, execution, permit, expected, expansion, page, absent_ids, continuation, capture
    ):
        async with self._feed_write(execution, permit, expected, capture) as (session, repo, run, state):
            if await repo.snapshot(expected.scope) != expected:
                raise lost()
            current = await repo.pending_expansions(expected.scope, 1)
            if not current or (current[0].receipt_id, current[0].ordinal, current[0].position) != (
                expansion.receipt_id,
                expansion.ordinal,
                expansion.position,
            ):
                raise lost()
            if page.items or page.raw_observed_count:
                await SourceCheckpoints(session=session).append(
                    execution,
                    run.page_sequence,
                    page,
                    cursor_ciphertext=None,
                    processing_capabilities=current_folder_processing(self.mappings.processing),
                    inventory_generation=await self._inventory_generation(repo, expected, run, state),
                    feed_page=True,
                )
                if run.counters_json.get("error_code"):
                    return
            if absent_ids:
                records = SourceRunRepository(session=session)
                await records.retire_unseen(
                    execution,
                    run,
                    await session.get(SourceMapping, execution.mapping_id),
                    state,
                    await session.get(SourceMappingPolicy, execution.policy_id),
                    predicate=SourceObject.id.in_(absent_ids),
                    reason="no_longer_in_authorized_scope",
                    at=datetime.now(UTC),
                )
            await repo.advance_expansion(
                expected.scope, expansion.receipt_id, expansion.ordinal, expansion.position, continuation
            )
            if expansion.kind == "walk_google_subtree":
                run.counters_json = {**run.counters_json, "subtree_catchup": True}

    async def pending(self, execution):
        async with self._unit(execution.tenant_id, execution.owner, execution.run_id) as values:
            session, mapping, _, policy, records = values
            _, run, _ = await records.fenced(execution)
            if (
                policy.schema_version == 2
                and not execution.reconciliation_only
                and not run.enumeration_complete
                and not run.counters_json.get("error_code")
                and await session.get(SourceFeedState, (execution.tenant_id, execution.mapping_id))
                is not None
            ):
                # Finish the drive change page and structural invalidations before dispatching stale work.
                return ()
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
            session, mapping, sync_state, policy, records = values
            _, run, job = await records.fenced(execution, lock_job=False)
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
                request = parse_mapping_policy(policy.policy_json["request"])
                if (
                    state.complete
                    and not state.cancelled
                    and isinstance(request, AcceptedFolderMappingPolicy)
                ):
                    scope = self._feed_scope(execution, mapping, policy, request)
                    repo = self._feed_repo(session, sync_state)
                    feed = await repo.snapshot(scope)
                    if not feed.terminal:
                        raise lost()
                    generation = await self._inventory_generation(repo, feed, run, sync_state)
                    complete_inventory = generation is not None
                    if (
                        await records.finish(
                            execution,
                            capture=capture,
                            check_kind="full" if complete_inventory else "changes",
                            baseline_generation=generation if complete_inventory else None,
                        )
                        and run.status == "succeeded"
                    ):
                        await repo.close_cycle(feed)
                else:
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
