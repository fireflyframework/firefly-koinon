# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bounded source slices retain canonical job ownership and exact publication identities."""

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from pyfly.container import service
from pyfly.context.conditions import conditional_on_property
from pyfly.kernel import RateLimitException
from pyfly.scheduling import scheduled
from pyfly.security.context_holder import SecurityContextHolder

from koinon.integrations.content_sources.account_operation_dtos import (
    AccountOperationBusy,
    SourceAccountBusy,
)
from koinon.integrations.content_sources.adoption_work import AdoptionWork, FolderAdoptionVerifier
from koinon.integrations.content_sources.dtos import Account, SourceScope
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.feed_intake import MAX_ENVELOPE, PURPOSE, FeedIntake
from koinon.integrations.content_sources.feed_resolution import FeedResolver
from koinon.integrations.content_sources.feed_scope import FeedScopeProof
from koinon.integrations.content_sources.folder_publication import FolderPublications
from koinon.integrations.content_sources.mapping_v2_dtos import (
    AcceptedFolderMappingPolicy,
    parse_mapping_policy,
)
from koinon.integrations.content_sources.provider_ports import OperationToken
from koinon.integrations.content_sources.replacement_operations import ReplacementOperations
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.integrations.content_sources.sync_admission import retained_admission
from koinon.integrations.content_sources.sync_execution import SourceRunLease, lost
from koinon.integrations.content_sources.sync_walk import WalkItem, WalkPage, walk_page
from koinon.integrations.content_sources.worker_ports import (
    SourceWorkerOperations,
    WorkerAccounts,
    WorkerAdmission,
    WorkerCheckpoints,
    WorkerFileIntake,
    WorkerHeartbeat,
    WorkerMappingReads,
    WorkerMetadata,
)
from koinon.knowledge.bulk.authority import execution_context
from koinon.knowledge.bulk.ports import INTAKE_CAPACITY_CODES, SourceIntakeAdmission

logger = logging.getLogger(__name__)


@service(name="content_sources.worker")
@conditional_on_property("koinon.process.role", having_value="worker")
class SourceSyncWorker:
    def __init__(
        self,
        mappings: WorkerMappingReads,
        folders: FolderPublications,
        files: WorkerFileIntake,
        replacements: ReplacementOperations,
        admission: WorkerAdmission,
        settings: ContentSourceSettings,
        vault: WorkerCheckpoints,
        accounts: WorkerAccounts,
        heartbeat: WorkerHeartbeat,
        operations: SourceWorkerOperations,
        metadata: WorkerMetadata | None = None,
        adoption: FolderAdoptionVerifier | None = None,
    ):
        self.mappings, self.folders, self.files, self.replacements = mappings, folders, files, replacements
        self.admission, self.settings, self.vault = admission, settings, vault
        self.accounts, self.heartbeat = accounts, heartbeat
        self.operations, self.metadata = operations, metadata
        self.adoption = adoption
        self.feed_intake = FeedIntake(vault)
        self.metadata_slots = asyncio.Semaphore(4)
        self.worker_id = "source-" + uuid4().hex
        self._lease: SourceRunLease | None = None
        self._busy = asyncio.Lock()

    async def admit_scan(self, execution: SourceRunLease):
        self.settings.synchronization_options()
        return await self.operations.admit_scan(execution, self.settings.sync_max_scan_items)

    async def _claim(self, tenant, owner, run_id):
        self._lease = await self.operations.claim(
            tenant, owner, run_id, self.worker_id, self.settings.sync_lease_seconds
        )
        return self._lease

    async def _page(self, execution):
        async with self._account_slice(execution) as permit, self.accounts.remote(permit):
            return await self._page_with_permit(execution, permit)

    @asynccontextmanager
    async def _account_slice(self, execution):
        request = await self.operations.account_request(execution, self.worker_id)
        permit = await self.accounts.acquire(execution.tenant_id, request)
        if isinstance(permit, AccountOperationBusy):
            raise SourceAccountBusy(permit.retry_after_seconds)
        try:
            yield permit
        except BaseException:
            try:
                await self.accounts.abort(permit)
            except Exception as error:
                logger.warning("source_account_cleanup_failed", extra={"error_type": type(error).__name__})
            raise

    async def _page_with_permit(self, execution, permit):
        snapshot = await self.operations.page_snapshot(execution, permit)
        if snapshot is None:
            return
        mapping, policy = snapshot.mapping, snapshot.policy
        sequence, ciphertext = snapshot.sequence, snapshot.cursor_ciphertext
        request = parse_mapping_policy(policy.policy_json["request"])
        capture = await self.mappings.remote_capture(execution.owner, execution.tenant_id, mapping, policy)
        if capture.connection_revision != execution.connection_revision:
            raise lost()
        if capture.processing_revision != snapshot.processing_revision:
            raise lost()
        account = Account(mapping.provider, mapping.external_subject, mapping.external_tenant)
        scope = SourceScope(account, mapping.drive_id)
        grant = await self.mappings.connections.read_grant(
            execution.owner, execution.tenant_id, mapping.connection_id, account
        )
        if grant.revision != execution.connection_revision:
            raise lost()

        async def confirm():
            await self.mappings.connections.confirm_read_grant(
                execution.owner, execution.tenant_id, mapping.connection_id, grant
            )
            if (
                await self.mappings.remote_capture(execution.owner, execution.tenant_id, mapping, policy)
                != capture
            ):
                raise lost()

        feed = snapshot.feed
        google_walk = (
            feed is not None and mapping.provider == "google_drive" and feed.mode in {"baseline", "recovery"}
        )
        if feed is not None and (not google_walk or feed.resume_ciphertext is None):
            async with self.mappings.browser.source(scope, OperationToken(account, grant.token)) as adapter:
                if google_walk:
                    sealed = await self.feed_intake.google_start(adapter, feed)
                    await confirm()
                    await self.operations.seed_feed(execution, permit, feed, sealed, capture)
                elif snapshot.expansion is not None:
                    await self._expansion_page(
                        execution, permit, adapter, feed, snapshot.expansion, capture, confirm
                    )
                elif snapshot.carried:
                    pairs = tuple((obj, item) for obj, item, _ in snapshot.carried)
                    page, absent = await self._revalidate_members(adapter, feed.scope, pairs)
                    await confirm()
                    await self.operations.resume_feed(
                        execution, permit, feed, snapshot.carried, page, absent, capture
                    )
                elif feed.terminal:
                    resolver = FeedResolver(
                        adapter,
                        feed.scope,
                        complete_inventory=feed.mode in {"baseline", "recovery"},
                        metadata_slots=self.metadata_slots,
                    )
                    resolutions = tuple(
                        replace(event, proven_unrelated=True)
                        if snapshot.completed_inventory
                        and event.known_object_id is None
                        and not event.known_folder
                        else event
                        for event in snapshot.resolutions
                    )
                    results = await resolver.prepare_batch(
                        resolutions, capture, timeout_seconds=self.settings.metadata_timeout_seconds
                    )
                    await confirm()
                    await self.operations.resolve_feed(
                        execution, permit, feed, snapshot.resolutions, results, capture
                    )
                else:
                    try:
                        prepared = await self.feed_intake.fetch(adapter, feed, capture)
                    except SourceError as error:
                        if error.code != "resync_required":
                            raise
                        await confirm()
                        await self.operations.recover_feed(execution, permit, feed, capture)
                    else:
                        await confirm()
                        await self.operations.append_feed(execution, permit, feed, prepared)
            return
        state = None
        if ciphertext is not None:
            retained = self.vault.decrypt(
                execution.tenant_id, execution.owner, mapping.connection_id, "sync-checkpoint", ciphertext
            )
            if retained.get("run_id") != execution.run_id or retained.get("page_sequence") != sequence:
                raise lost()
            state = retained["walk"]
        async with self.mappings.browser.source(scope, OperationToken(account, grant.token)) as adapter:
            chosen = await adapter.get_item(mapping.root_id)
            if chosen.kind == "file" and request.recursive:
                raise lost()
            page = await walk_page(
                adapter,
                scope,
                mapping.root_id,
                recursive=request.recursive,
                excluded=tuple(request.excluded_ids),
                state=state,
                chosen_root=chosen,
            )
        await confirm()
        next_cursor = (
            None
            if page.next_state is None
            else self.vault.encrypt(
                execution.tenant_id,
                execution.owner,
                mapping.connection_id,
                "sync-checkpoint",
                {"run_id": execution.run_id, "page_sequence": sequence + 1, "walk": page.next_state},
            )
        )
        await self.operations.append_page(
            execution,
            permit,
            sequence,
            page,
            next_cursor,
            isinstance(request, AcceptedFolderMappingPolicy),
            feed,
            capture,
        )

    async def _expansion_page(self, execution, permit, adapter, feed, expansion, capture, confirm):
        scope = feed.scope
        binding = [scope.scope_sha256, feed.epoch, feed.cycle, expansion.receipt_id, expansion.ordinal]
        key = (scope.tenant_id, scope.owner, scope.connection_id, PURPOSE)
        position = None
        if expansion.position:
            sealed = expansion.resume_ciphertext
            if sealed is None or len(sealed) > MAX_ENVELOPE:
                raise lost()
            saved = self.vault.decrypt(*key, sealed)
            if (
                saved.get("binding") != [*binding, expansion.position]
                or saved.get("operation") != expansion.kind
            ):
                raise lost()
            position = saved["position"]
        proof = FeedScopeProof(adapter, scope)
        absent = []
        if expansion.kind == "walk_google_subtree":
            try:
                folder = await proof.current(expansion.folder_id)
                membership, ancestors = await proof.membership(folder)
            except SourceError as error:
                if error.code != "access_denied" and not error.definitive_read_denial:
                    raise
                membership, ancestors = "unavailable", ()
            if membership != "included" or folder.kind != "folder":
                await confirm()
                await self.operations.recover_feed(execution, permit, feed, capture)
                return
            walked = await walk_page(
                adapter,
                scope.source,
                expansion.folder_id,
                recursive=True,
                excluded=scope.excluded_ids,
                chosen_root=folder,
                state=position,
            )
            items = tuple(WalkItem(entry.item, ancestors + entry.ancestry) for entry in walked.items)
            raw, next_position = walked.raw_observed_count, walked.next_state
        else:
            members = await self.operations.expansion_members(
                execution, permit, feed, expansion, position, capture
            )
            page, absent = await self._revalidate_members(adapter, scope, members[:100])
            items, raw = page.items, page.raw_observed_count
            next_position = members[99][0] if len(members) > 100 else None
        continuation = None
        if next_position is not None:
            continuation = self.vault.encrypt(
                *key,
                {
                    "binding": [*binding, expansion.position + 1],
                    "operation": expansion.kind,
                    "position": next_position,
                },
            )
            if len(continuation) > MAX_ENVELOPE:
                raise SourceError("size_exceeded")
        await confirm()
        await self.operations.advance_expansion(
            execution,
            permit,
            feed,
            expansion,
            WalkPage(items, None, True, raw),
            tuple(absent),
            continuation,
            capture,
        )

    async def _revalidate_members(self, adapter, scope, members):
        proof = FeedScopeProof(adapter, scope)

        async def check(object_id, item_id):
            try:
                async with self.metadata_slots:
                    item = await proof.current(item_id)
                    membership, ancestry = await proof.membership(item)
            except SourceError as error:
                if error.code != "access_denied" and not error.definitive_read_denial:
                    raise
                membership = "unavailable"
            if membership == "included":
                return WalkItem(item, ancestry), None
            return None, object_id

        included, absent = [], []
        async with asyncio.timeout(self.settings.metadata_timeout_seconds):
            for start in range(0, len(members), 4):
                results = await asyncio.gather(
                    *(check(*member) for member in members[start : start + 4]), return_exceptions=True
                )
                for result in results:
                    if isinstance(result, BaseException):
                        raise result
                    item, object_id = result
                    if item is not None:
                        included.append(item)
                    else:
                        absent.append(object_id)
        return WalkPage(tuple(included), None, True, len(members)), tuple(absent)

    async def _pending(self, execution):
        return await self.operations.pending(execution)

    async def _defer(self, tenant, owner, run_id, execution, *, retry_after=None):
        delay = (
            min(300, max(1, self.settings.metadata_timeout_seconds)) if retry_after is None else retry_after
        )
        return await self.operations.defer(tenant, owner, run_id, execution, self.worker_id, delay)

    async def dispatch(self, admission: SourceIntakeAdmission, execution: SourceRunLease):
        """Never turn an enqueue or native commit into a canonical acknowledgement."""
        admission = retained_admission(asdict(admission))
        if len(admission.items) != 1 or (
            admission.tenant_id,
            admission.owner,
            admission.mapping_id,
            admission.run_id,
            admission.mapping_revision,
            admission.connection_revision,
        ) != (
            execution.tenant_id,
            execution.owner,
            execution.mapping_id,
            execution.run_id,
            execution.mapping_revision,
            execution.connection_revision,
        ):
            raise lost()
        route = await self.operations.dispatch_route(admission, execution)
        if route in {"acknowledged", "unresolved"}:
            return route
        if route == "adoption":
            if self.adoption is None:
                return "unresolved"
            outcome = await self.adoption.verify_work(AdoptionWork.from_execution(admission, execution))
            if outcome == "settled":
                return (
                    "acknowledged"
                    if await self.operations.completed_adoption(admission, execution)
                    else "unresolved"
                )
            if outcome == "replace":
                route = "replacement"
            elif outcome == "metadata":
                route = "metadata"
            else:
                return "unresolved"
        if route == "metadata":
            if self.metadata is None:
                raise lost()
            return await self.metadata.reconcile(admission, execution)
        if route == "replacement":
            result = await self.replacements.execute(admission, execution)
            if result.outcome != "acknowledged":
                return result.outcome
            if result.attempt_id is None:
                raise lost()
            await self.operations.require_acknowledgement(
                execution, admission.items[0].work_id, result.attempt_id
            )
            return "acknowledged"
        if route == "folder":
            await self.folders.publish(admission, execution)
            return "acknowledged"
        try:
            await self.files.intake(admission, execution)
        except RateLimitException as error:
            if error.code in INTAKE_CAPACITY_CODES:
                await self.operations.capacity_pressure(
                    execution, error.code, error.context.get("used"), error.context.get("limit")
                )
                if error.code == "BULK_BATCH_LIMIT":
                    return "waiting_for_capacity"
            raise
        return "unresolved"

    async def _finish(self, execution, *, waiting_for_capacity=False):
        state = await self.operations.prepare_finish(execution, waiting_for_capacity=waiting_for_capacity)
        if state is None:
            return "reconciling"
        if state.complete and not state.cancelled and not state.blocked:
            async with self._account_slice(execution) as permit:
                async with self.accounts.remote(permit):
                    capture = await self.mappings.remote_capture(
                        execution.owner, execution.tenant_id, state.mapping, state.policy
                    )
                return await self.operations.finish(execution, capture, state, permit)
        return await self.operations.finish(execution, None, state, None)

    async def run_once(self, tenant: str, owner: str, run_id: str):
        if not self.settings.synchronization_enabled:
            return "disabled"
        self.settings.synchronization_options()
        async with self._busy, self.admission.hold("maintenance"):
            with SecurityContextHolder.using(execution_context(owner, None)):
                execution = None
                slot = self.heartbeat.reserve(tenant, owner, run_id)
                if slot is None:
                    return "unavailable"
                try:
                    execution = await self._claim(tenant, owner, run_id)
                    if execution is None:
                        return "unavailable"
                    if not execution.reconciliation_only:
                        self.heartbeat.register(slot, execution)
                        self.heartbeat.attach(execution)
                    timeout = min(
                        self.settings.transfer_timeout_seconds,
                        (execution.expires_at - datetime.now(UTC)).total_seconds() - 10,
                    )
                    if timeout <= 0:
                        raise lost()
                    async with asyncio.timeout(timeout):
                        pending = await self._pending(execution)
                        if not pending and not execution.reconciliation_only:
                            await self.admit_scan(execution)
                            try:
                                await self._page(execution)
                            except RateLimitException as error:
                                if error.code != "SOURCE_FEED_CAPACITY":
                                    raise
                                await self.operations.feed_capacity(execution)
                            pending = await self._pending(execution)
                        waiting_for_capacity = False
                        for admission in pending:
                            if await self.dispatch(admission, execution) == "waiting_for_capacity":
                                # The checkpoint already owns this page. Resume its remaining
                                # observations once a native worker releases a batch slot.
                                waiting_for_capacity = True
                                break
                        status = await self._finish(execution, waiting_for_capacity=waiting_for_capacity)
                    if status not in {"running", "reconciling"} or execution.reconciliation_only:
                        self._lease = None
                        self.heartbeat.release(execution)
                    return status
                except Exception as error:
                    self._lease = None
                    self.heartbeat.discard(slot)
                    if isinstance(error, SourceError) and error.retry_after is not None:
                        await self._defer(tenant, owner, run_id, execution, retry_after=error.retry_after)
                    elif isinstance(error, SourceAccountBusy):
                        await self._defer(
                            tenant, owner, run_id, execution, retry_after=error.retry_after_seconds
                        )
                    else:
                        await self._defer(tenant, owner, run_id, execution)
                    if execution is not None:
                        self.heartbeat.release(execution)
                    raise
                except BaseException:
                    self._lease = None
                    self.heartbeat.discard(slot)
                    if execution is not None:
                        self.heartbeat.release(execution)
                    raise
                finally:
                    self.heartbeat.abandon(slot)
                    if execution is not None:
                        self.heartbeat.detach(execution)

    @scheduled(fixed_delay=timedelta(seconds=1))
    async def tick(self):
        if not self.settings.synchronization_enabled or self._busy.locked():
            return
        try:
            candidate = await self.operations.candidate(self.worker_id)
            if candidate is not None:
                await self.run_once(*candidate)
        except Exception as error:
            logger.warning("source_worker_slice_failed", extra={"error_type": type(error).__name__})
