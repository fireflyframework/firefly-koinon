# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Owner-authorized mapping commands keep remote I/O outside local effects."""

import asyncio
import base64
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pyfly.container import service
from pyfly.kernel import InvalidRequestException
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from koinon.catalog.entities import CatalogEntry
from koinon.integrations.content_sources.dtos import Account, RemoteItem, SourceScope
from koinon.integrations.content_sources.entities import PersonalSourceConnection
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.folder_execution_gate import prepare_folder_execution
from koinon.integrations.content_sources.folder_execution_readiness import FolderExecutionReadiness
from koinon.integrations.content_sources.folder_publication import FolderPublicationHistory
from koinon.integrations.content_sources.lifecycle import SourceConnectionService, _no_remote_unit
from koinon.integrations.content_sources.mapping_ancestry import FolderAncestry
from koinon.integrations.content_sources.mapping_entities import SourceMapping, SourceObject
from koinon.integrations.content_sources.mapping_repository import SourceMappingRepository
from koinon.integrations.content_sources.mapping_v2_dtos import (
    FolderPolicyOperationOutput,
    FolderPolicyReceipt,
    parse_mapping_policy,
)
from koinon.integrations.content_sources.processing_presentation import SourceProcessing
from koinon.integrations.content_sources.provider_ports import ContentSourceFactory
from koinon.integrations.content_sources.publication_authority import MappingPublicationAuthority
from koinon.integrations.content_sources.reader_access import _OperationToken
from koinon.integrations.content_sources.sync_controls import (
    SourceControlRepository,
    control_digest,
    require_scheduled_command,
)
from koinon.integrations.content_sources.sync_dtos import (
    ControlAction,
    SourceControlInput,
    SourceControlOutput,
    SourceControlReceipt,
    SourceDestinationPresentation,
    SourceDestinationSegment,
    SourceMappingOutput,
    SourceMappingPresentation,
    SourcePolicyOperationOutput,
    SourcePolicyReceipt,
    SourceRunItem,
    SourceRunItemPage,
    SourceRunOutput,
)
from koinon.integrations.content_sources.sync_entities import (
    SourceControlOperation,
    SourceFolderPublication,
    SourceMappingPolicy,
    SourcePolicyOperation,
    SourceSyncObservation,
    SourceSyncRun,
    SourceSyncState,
    SourceSyncWork,
)
from koinon.integrations.content_sources.sync_presentation import operational_projection, operational_runs
from koinon.integrations.content_sources.sync_scheduler_claims import ScheduledClaim
from koinon.integrations.content_sources.sync_scheduler_repository import scheduler_transaction_limits
from koinon.jobs.entities import Job
from koinon.jobs.errors import JobConflict
from koinon.knowledge.bulk.authority import BulkAuthority
from koinon.knowledge.bulk.dtos import BulkDestination
from koinon.knowledge.bulk.ports import INTAKE_CAPACITY_CODES
from koinon.security.authority import primary_authority


@service(name="content_sources.mappings")
class SourceMappings:
    api_version = 1
    run_item_type = SourceRunItem
    run_item_page_type = SourceRunItemPage

    async def _run_routes(self, tenant, mapping_id, work_ids):
        if self.api_version == 1 or not work_ids:
            return {}
        from koinon.integrations.content_sources.sync_entities import SourceFileProcessingResolution

        resolution = SourceFileProcessingResolution
        rows = await self.controls._require_session().execute(
            select(SourceSyncWork.id, resolution)
            .join(resolution, resolution.id == SourceSyncWork.processing_resolution_id)
            .where(
                SourceSyncWork.tenant_id == tenant,
                SourceSyncWork.mapping_id == mapping_id,
                SourceSyncWork.id.in_(work_ids),
                resolution.tenant_id == tenant,
                resolution.mapping_id == mapping_id,
                resolution.object_id == SourceSyncWork.object_id,
                resolution.generation == SourceSyncWork.generation,
                resolution.remote_version == SourceSyncWork.remote_version,
            )
        )
        return {
            identifier: {
                "resolved_mode": row.resolved_mode,
                "resolved_format": row.resolved_format,
                "processing_revision": row.processing_revision,
                "export_mime": row.export_mime,
            }
            for identifier, row in rows
        }

    def _check_api_schema(self, mapping):
        if self.api_version == 1 and getattr(mapping, "schema_version", 1) == 2:
            from pyfly.kernel import ConflictException

            raise ConflictException("Use the current content-source API.", code="SOURCE_API_VERSION_REQUIRED")

    async def require_api_mapping(self, actor, tenant, identifier):
        await self.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(fresh=True):
            mapping, _, _, _ = await self._read_scope(actor, tenant, identifier)
            return mapping.schema_version

    def __init__(
        self,
        authority: BulkAuthority,
        connections: SourceConnectionService,
        browser: ContentSourceFactory,
        mappings: SourceMappingRepository,
        controls: SourceControlRepository,
        processing: SourceProcessing,
        execution_readiness: FolderExecutionReadiness | None = None,
        publication_history: FolderPublicationHistory | None = None,
    ):
        self.authority, self.connections, self.browser = authority, connections, browser
        self.processing = processing
        self.mappings, self.controls = mappings, controls
        self.execution_readiness = execution_readiness
        self.publication_history: FolderPublicationHistory = (
            mappings if publication_history is None else publication_history
        )

    @staticmethod
    def destination(mapping):
        return BulkDestination(
            workspace_id=mapping.workspace_id, project_id=mapping.project_id, parent_id=mapping.parent_id
        )

    def _page_purpose(self):
        return "source-status-page" if self.api_version == 1 else "v2:source-status-page"

    async def _mapping_output(self, mapping, stored_policy, **values):
        return SourceMappingOutput(**values)

    def _mapping_summary(self, mapping, policy):
        return {}

    def _page(self, actor, tenant, scope, cursor, limit):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise InvalidRequestException(
                "Use a page size from 1 through 100", code="SOURCE_INVALID_PARAMETER"
            )
        if cursor is None:
            return None
        try:
            if not isinstance(cursor, str) or len(cursor) > 4096:
                raise ValueError
            payload = self.connections.vault.decrypt(
                tenant,
                actor,
                scope,
                self._page_purpose(),
                base64.b64decode(cursor, altchars=b"-_", validate=True),
            )
            if datetime.fromisoformat(payload["expires"]) <= datetime.now(UTC) or not isinstance(
                payload["after"], str
            ):
                raise ValueError
            return payload["after"]
        except Exception:
            raise SourceError("invalid_cursor") from None

    def _next(self, actor, tenant, scope, after):
        return base64.urlsafe_b64encode(
            self.connections.vault.encrypt(
                tenant,
                actor,
                scope,
                self._page_purpose(),
                {"after": after, "expires": (datetime.now(UTC) + timedelta(minutes=15)).isoformat()},
            )
        ).decode()

    async def _read_scope(self, actor, tenant, identifier, *, check_api=True):
        mapping = await self.mappings.owned(tenant, actor, identifier)
        if mapping is None:
            raise SourceError("access_denied")
        await self.authority.destination(actor, tenant, self.destination(mapping), write=False)
        if check_api:
            self._check_api_schema(mapping)
        session = self.controls._require_session()
        state = await session.get(SourceSyncState, identifier)
        latest = await session.scalar(
            select(SourceMappingPolicy)
            .where(SourceMappingPolicy.tenant_id == tenant, SourceMappingPolicy.mapping_id == identifier)
            .order_by(SourceMappingPolicy.revision.desc())
            .limit(1)
        )
        policy = await session.get(SourceMappingPolicy, state.accepted_policy_id) if state else latest
        if latest is None or policy is None or policy.owner != actor:
            raise SourceError("unavailable")
        return mapping, state, policy, latest

    @asynccontextmanager
    async def authorized(self, actor, tenant, identifier):
        _no_remote_unit()
        await self.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(fresh=True):
            mapping, _, policy, _ = await self._read_scope(actor, tenant, identifier)
            original = (mapping.revision, policy.id, policy.policy_sha256)
        capture = await self.remote_capture(actor, tenant, mapping, policy, processing_required=False)
        await self.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(fresh=True):
            mapping, state, policy, latest = await self._read_scope(actor, tenant, identifier)
            connection = await self.connections.connections.owned(tenant, actor, mapping.connection_id)
            if (
                connection is None
                or connection.revision != capture.connection_revision
                or connection.status != "connected"
                or connection.refresh_operation is not None
                or original != (mapping.revision, policy.id, policy.policy_sha256)
            ):
                raise SourceError("authority_changed")
            yield mapping, state, policy, latest

    async def get(self, actor, tenant, identifier):
        _no_remote_unit()
        await self.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(fresh=True):
            mapping, _, policy, latest = await self._read_scope(actor, tenant, identifier)
            connection = await self.connections.connections.owned(tenant, actor, mapping.connection_id)
            if connection is None:
                raise SourceError("access_denied")
            snapshot = (mapping.revision, mapping.status, policy.id, policy.policy_sha256, latest.revision)
            connection_revision = connection.revision
        presentation = SourceMappingPresentation()
        try:
            root, connection_revision = await self.connections.presentation.source_root(
                actor, tenant, mapping, policy, self.connections, self.browser
            )
            presentation = SourceMappingPresentation(source_root=root)
        except SourceError as error:
            presentation = SourceMappingPresentation(
                unavailable_reason=(
                    "access_denied"
                    if error.code == "access_denied"
                    else "reconnect_required"
                    if error.code == "reconnect_required"
                    else "unavailable"
                )
            )
        await self.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(fresh=True):
            mapping, state, policy, latest = await self._read_scope(actor, tenant, identifier)
            connection = await self.connections.connections.owned(tenant, actor, mapping.connection_id)
            if (
                snapshot
                != (mapping.revision, mapping.status, policy.id, policy.policy_sha256, latest.revision)
                or connection is None
                or connection.revision != connection_revision
            ):
                raise SourceError("authority_changed")
            if presentation.unavailable_reason is None:
                destination = await self.connections.presentation.destination(
                    actor, tenant, self.destination(mapping)
                )
                presentation = presentation.model_copy(update={"destination": destination})
            active = await self.controls._require_session().scalar(
                select(SourceSyncRun.id)
                .where(
                    SourceSyncRun.tenant_id == tenant,
                    SourceSyncRun.mapping_id == identifier,
                    SourceSyncRun.status.in_(("queued", "running", "reconciling")),
                )
                .limit(1)
            )
            operational = None
            if presentation.unavailable_reason is None:
                runs = await operational_runs(self.controls._require_session(), tenant, (mapping.id,))
                operational = operational_projection(
                    mapping, state, policy, runs.get(mapping.id, (None,) * 4), now=datetime.now(UTC)
                )
            return await self._mapping_output(
                mapping,
                policy,
                id=mapping.id,
                revision=mapping.revision,
                policy_revision=policy.revision if state else None,
                latest_review_revision=latest.revision,
                control_revision=state.revision if state else None,
                connection_id=mapping.connection_id,
                policy=parse_mapping_policy(policy.policy_json["request"]),
                presentation=presentation,
                operational=operational,
                operational_unavailable_reason=presentation.unavailable_reason
                if operational is None
                else None,
                status=mapping.status,
                next_run_at=state.next_run_at if state else None,
                can_pause=state is not None and mapping.status == "active",
                can_resume=state is not None and mapping.status == "paused",
                can_retire=state is not None and mapping.status != "retired",
                can_sync=state is not None
                and mapping.status == "active"
                and active is None
                and presentation.unavailable_reason is None,
            )

    async def list(self, actor, tenant, *, cursor=None, limit=25):
        _no_remote_unit()
        await self.connections._authorize(actor, tenant)
        if self.api_version == 1:
            async with primary_authority(fresh=True):
                if await self.mappings.has_folder_policy(tenant, actor):
                    from pyfly.kernel import ConflictException

                    raise ConflictException(
                        "Use the current content-source API.", code="SOURCE_API_VERSION_REQUIRED"
                    )
        after = self._page(actor, tenant, "mappings", cursor, limit)
        async with primary_authority(fresh=True):
            rows = await self._mapping_page_rows(actor, tenant, after=after, limit=limit + 1)
            snapshots = {}
            for mapping, state, latest, accepted, connection in rows[:limit]:
                await self.authority.destination(actor, tenant, self.destination(mapping), write=False)
                policy = accepted if state else latest
                if policy is None or connection is None or latest is None:
                    raise SourceError("unavailable")
                snapshots[mapping.id] = (
                    mapping.revision,
                    mapping.status,
                    policy.id,
                    policy.policy_sha256,
                    latest.revision,
                    connection.revision,
                )
            candidates = tuple(rows[:limit])
            continuation = (
                self._next(actor, tenant, "mappings", rows[limit - 1][0].id) if len(rows) > limit else None
            )
        presentations, revisions = {}, {}
        slots = asyncio.Semaphore(4)

        async def capture(row):
            mapping, state, latest, accepted, connection = row
            async with slots:
                try:
                    root, revision = await self.connections.presentation.source_root(
                        actor, tenant, mapping, accepted if state else latest, self.connections, self.browser
                    )
                    presentations[mapping.id] = SourceMappingPresentation(source_root=root)
                    revisions[mapping.id] = revision
                except SourceError as error:
                    presentations[mapping.id] = SourceMappingPresentation(
                        unavailable_reason=(
                            "access_denied"
                            if error.code == "access_denied"
                            else "reconnect_required"
                            if error.code == "reconnect_required"
                            else "unavailable"
                        )
                    )
                    revisions[mapping.id] = connection.revision

        try:
            async with asyncio.timeout(120):
                results = await asyncio.gather(*(capture(row) for row in candidates), return_exceptions=True)
                for result in results:
                    if isinstance(result, BaseException):
                        raise result
        except TimeoutError:
            raise SourceError("timeout") from None
        await self.connections._authorize(actor, tenant)
        async with primary_authority(fresh=True):
            current = await self._mapping_page_rows(actor, tenant, identifiers=tuple(snapshots), limit=limit)
            if len(current) != len(candidates):
                raise SourceError("authority_changed")
            items = []
            projected = await operational_runs(self.controls._require_session(), tenant, tuple(snapshots))
            for mapping, state, latest, accepted, connection in current:
                policy = accepted if state else latest
                snapshot = snapshots[mapping.id]
                if (
                    policy is None
                    or connection is None
                    or latest is None
                    or snapshot[:5]
                    != (mapping.revision, mapping.status, policy.id, policy.policy_sha256, latest.revision)
                    or connection.revision != revisions[mapping.id]
                ):
                    raise SourceError("authority_changed")
                chain = await self.authority.destination(
                    actor, tenant, self.destination(mapping), write=False
                )
                presentation = presentations[mapping.id]
                if presentation.unavailable_reason is None:
                    presentation = presentation.model_copy(
                        update={
                            "destination": SourceDestinationPresentation(
                                segments=[
                                    SourceDestinationSegment(id=row.id, kind=row.kind, name=row.name)
                                    for row in reversed(chain)
                                ]
                            )
                        }
                    )
                operational = (
                    operational_projection(
                        mapping, state, policy, projected.get(mapping.id, (None,) * 4), now=datetime.now(UTC)
                    )
                    if presentation.unavailable_reason is None
                    else None
                )
                items.append(
                    {
                        **self._mapping_summary(mapping, policy),
                        "id": mapping.id,
                        "status": mapping.status,
                        "connection_id": mapping.connection_id,
                        "policy_revision": mapping.revision if state else None,
                        "latest_review_revision": latest.revision,
                        "control_revision": state.revision if state else None,
                        "next_run_at": state.next_run_at.isoformat() if state and state.next_run_at else None,
                        "presentation": presentation.model_dump(mode="json"),
                        "operational": operational.model_dump(mode="json") if operational else None,
                        "operational_unavailable_reason": presentation.unavailable_reason
                        if operational is None
                        else None,
                    }
                )
            return {"items": items, "next_cursor": continuation}

    async def _mapping_page_rows(self, actor, tenant, *, after=None, identifiers=None, limit):
        latest, accepted = aliased(SourceMappingPolicy), aliased(SourceMappingPolicy)
        latest_revision = (
            select(func.max(SourceMappingPolicy.revision))
            .where(
                SourceMappingPolicy.tenant_id == tenant,
                SourceMappingPolicy.mapping_id == SourceMapping.id,
            )
            .correlate(SourceMapping)
            .scalar_subquery()
        )
        query = (
            select(SourceMapping, SourceSyncState, latest, accepted, PersonalSourceConnection)
            .outerjoin(
                SourceSyncState,
                (SourceSyncState.mapping_id == SourceMapping.id) & (SourceSyncState.tenant_id == tenant),
            )
            .outerjoin(
                latest,
                (latest.mapping_id == SourceMapping.id)
                & (latest.tenant_id == tenant)
                & (latest.revision == latest_revision),
            )
            .outerjoin(
                accepted, (accepted.id == SourceSyncState.accepted_policy_id) & (accepted.tenant_id == tenant)
            )
            .outerjoin(
                PersonalSourceConnection,
                (PersonalSourceConnection.id == SourceMapping.connection_id)
                & (PersonalSourceConnection.tenant_id == tenant)
                & (PersonalSourceConnection.owner == actor),
            )
            .where(SourceMapping.tenant_id == tenant, SourceMapping.owner == actor)
        )
        if after is not None:
            query = query.where(SourceMapping.id > after)
        if identifiers is not None:
            query = query.where(SourceMapping.id.in_(identifiers))
        return list(
            (
                await self.controls._require_session().execute(
                    query.order_by(SourceMapping.id).limit(limit).execution_options(populate_existing=True)
                )
            ).all()
        )

    async def run_mapping(self, actor, tenant, identifier):
        await self.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(fresh=True):
            row = await self.controls._require_session().scalar(
                select(SourceSyncRun)
                .join(SourceMapping, SourceMapping.id == SourceSyncRun.mapping_id)
                .where(
                    SourceSyncRun.id == identifier,
                    SourceSyncRun.tenant_id == tenant,
                    SourceMapping.tenant_id == tenant,
                    SourceMapping.owner == actor,
                )
            )
            if row is None:
                raise SourceError("access_denied")
            await self._read_scope(actor, tenant, row.mapping_id)
            return row.mapping_id

    async def initial_operation(self, actor, tenant, operation_id, action):
        if action != "review":
            raise SourceError("access_denied")
        try:
            if str(UUID(operation_id)) != operation_id:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise SourceError("access_denied") from None
        await self.connections._authorize(actor, tenant)
        async with primary_authority(fresh=True):
            mapping_id = await self.controls._require_session().scalar(
                select(SourcePolicyOperation.mapping_id).where(
                    SourcePolicyOperation.tenant_id == tenant,
                    SourcePolicyOperation.owner == actor,
                    SourcePolicyOperation.operation_id == operation_id,
                    SourcePolicyOperation.action == "review",
                )
            )
        if mapping_id is None:
            raise SourceError("access_denied")
        return await self.operation(actor, tenant, mapping_id, operation_id, action)

    async def operation(self, actor, tenant, mapping_id, operation_id, action):
        try:
            if str(UUID(operation_id)) != operation_id:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise SourceError("access_denied") from None
        if action not in {"review", "apply", "sync", "pause", "resume", "cancel", "retry", "retire"}:
            raise SourceError("access_denied")
        await self.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(fresh=True):
            await self._read_scope(actor, tenant, mapping_id, check_api=False)
            model = SourcePolicyOperation if action in {"review", "apply"} else SourceControlOperation
            row = await self.controls._require_session().scalar(
                select(model).where(
                    model.tenant_id == tenant,
                    model.owner == actor,
                    model.mapping_id == mapping_id,
                    model.operation_id == operation_id,
                    model.action == action,
                )
            )
            if row is None or getattr(row, "api_version", 1) != self.api_version:
                raise SourceError("access_denied")
            if isinstance(row, SourcePolicyOperation):
                result_type = (
                    FolderPolicyOperationOutput if self.api_version == 2 else SourcePolicyOperationOutput
                )
                receipt = result_type.model_validate(row.result_json)
                if (receipt.mapping_id, receipt.policy_id, receipt.result_policy_revision) != (
                    row.mapping_id,
                    row.policy_id,
                    row.result_policy_revision,
                ):
                    raise SourceError("access_denied")
                receipt_type = FolderPolicyReceipt if self.api_version == 2 else SourcePolicyReceipt
                result = receipt_type.model_validate(
                    {"receipt": receipt.model_dump(mode="json", by_alias=True)}
                )
            else:
                receipt = SourceControlOutput.model_validate(row.result_json)
                if receipt.control_revision != row.result_revision:
                    raise SourceError("access_denied")
                result = SourceControlReceipt(receipt=receipt)
            if (receipt.receipt_id, receipt.operation_id, receipt.action) != (row.id, operation_id, action):
                raise SourceError("access_denied")
            return result

    @staticmethod
    def _run_output(run, state, *, job=None):
        # Only quota facts are visible here. Raw source observation counts require item-level access.
        counters = {}
        pressure = (run.counters_json or {}).get("intake_capacity")
        if isinstance(pressure, dict) and pressure.get("code") in INTAKE_CAPACITY_CODES:
            counters[pressure["code"]] = 1
            if type(pressure.get("used")) is int and type(pressure.get("limit")) is int:
                counters.update(capacity_used=pressure["used"], capacity_limit=pressure["limit"])
        return SourceRunOutput(
            id=run.id,
            mapping_id=run.mapping_id,
            policy_revision=run.mapping_revision,
            control_revision=state.revision,
            status=run.status,
            stopping=run.cancel_requested_at is not None,
            retry_of_run_id=run.retry_of_run_id,
            counters=counters,
            enumeration_complete=run.enumeration_complete,
            created_at=run.created_at,
            finished_at=run.finished_at,
            can_cancel=run.status in {"queued", "running", "reconciling"} and run.cancel_requested_at is None,
            can_retry=run.status in {"failed", "partial", "reconnect_required", "cancelled"},
            trigger_kind=run.trigger_kind
            if run.trigger_kind in {"manual", "interval", "calendar", "retry"}
            else "unknown",
            updated_at=run.updated_at,
            completion_outcome=run.completion_outcome,
            source_checked_at=run.source_checked_at,
            retry_not_before=job.available_at
            if job is not None
            and job.status == "queued"
            and run.status in {"queued", "reconciling"}
            and job.available_at > datetime.now(UTC)
            else None,
            outcomes=None,
        )

    async def run(self, actor, tenant, identifier):
        mapping_id = await self.run_mapping(actor, tenant, identifier)
        # Counts derive from source observations and require current source authorization.
        async with self.authorized(actor, tenant, mapping_id) as (_, state, _, _):
            row = await self.controls._require_session().get(SourceSyncRun, identifier)
            if row is None or state is None:
                raise SourceError("unavailable")
            job = await self.controls._require_session().get(Job, row.job_id)
            return self._run_output(row, state, job=job)

    async def runs(self, actor, tenant, mapping_id, *, cursor=None, limit=25):
        async with self.authorized(actor, tenant, mapping_id) as (_, state, _, _):
            after = self._page(actor, tenant, "runs:" + mapping_id, cursor, limit)
            if state is None:
                return {"items": [], "next_cursor": None}
            query = select(SourceSyncRun).where(
                SourceSyncRun.tenant_id == tenant, SourceSyncRun.mapping_id == mapping_id
            )
            if after is not None:
                query = query.where(SourceSyncRun.id > after)
            rows = list(
                (
                    await self.controls._require_session().scalars(
                        query.order_by(SourceSyncRun.id).limit(limit + 1)
                    )
                ).all()
            )
            return {
                "items": [self._run_output(row, state).model_dump(mode="json") for row in rows[:limit]],
                "next_cursor": self._next(actor, tenant, "runs:" + mapping_id, rows[limit - 1].id)
                if len(rows) > limit
                else None,
            }

    async def run_items(self, actor, tenant, run_id, *, cursor=None, limit=25):
        """Scan bounded identities first; hydrate no history for denied provider items."""
        mapping_id = await self.run_mapping(actor, tenant, run_id)
        after = self._page(actor, tenant, "run-items:" + run_id, cursor, limit)
        async with self.authorized(actor, tenant, mapping_id) as (mapping, _, policy, _):
            snapshot = (mapping.revision, policy.id, policy.policy_sha256)
            account = Account(mapping.provider, mapping.external_subject, mapping.external_tenant)
            scope = SourceScope(account, mapping.drive_id)
            connection_id, root = mapping.connection_id, mapping.root_id
            query = (
                select(
                    SourceSyncWork.id,
                    SourceSyncWork.object_id,
                    SourceSyncWork.generation,
                    SourceSyncWork.remote_version,
                    SourceObject.item_id,
                )
                .join(SourceObject, SourceObject.id == SourceSyncWork.object_id)
                .where(
                    SourceSyncWork.tenant_id == tenant,
                    SourceSyncWork.mapping_id == mapping_id,
                    SourceObject.tenant_id == tenant,
                    select(SourceSyncObservation.id)
                    .where(
                        SourceSyncObservation.tenant_id == tenant,
                        SourceSyncObservation.run_id == run_id,
                        SourceSyncObservation.work_id == SourceSyncWork.id,
                    )
                    .exists(),
                )
            )
            if after is not None:
                query = query.where(SourceSyncWork.id > after)
            candidates = (
                await self.controls._require_session().execute(
                    query.order_by(SourceSyncWork.id).limit(limit + 1)
                )
            ).all()
        continuation = (
            self._next(actor, tenant, "run-items:" + run_id, candidates[limit - 1].id)
            if len(candidates) > limit
            else None
        )
        candidates = candidates[:limit]
        grant = await self.connections.read_grant(actor, tenant, connection_id, account)
        allowed, folders = {}, {}
        slots = asyncio.Semaphore(4)
        try:
            async with (
                asyncio.timeout(120),
                self.browser.source(scope, _OperationToken(account, grant.token)) as adapter,
            ):

                async def read(candidate):
                    try:
                        async with slots:
                            item = await adapter.get_item(candidate.item_id)
                            if item.kind == "file":
                                item = await adapter.check_access(candidate.item_id)
                            if item.scope != scope or item.item_id != candidate.item_id:
                                raise SourceError("scope_mismatch")
                            if item.version != candidate.remote_version:
                                raise SourceError("version_changed")
                            if len(item.parents) != 1:
                                raise SourceError("invalid_response")
                            allowed[candidate.id] = item
                    except SourceError as error:
                        if error.code != "access_denied" and not error.definitive_read_denial:
                            raise

                async def complete(calls):
                    results = await asyncio.gather(*calls, return_exceptions=True)
                    for result in results:
                        if isinstance(result, BaseException):
                            raise result

                await complete(read(candidate) for candidate in candidates)

                async def folder(identifier):
                    if identifier not in folders:
                        folders[identifier] = await adapter.get_item(identifier)
                    return folders[identifier]

                class AuthorizedFolders:
                    async def root(self) -> RemoteItem:
                        return await adapter.root()

                    async def get_item(self, item_id: str) -> RemoteItem:
                        return await folder(item_id)

                # Each path segment comes from an authorized current folder read.
                paths = {}
                for identifier, item in tuple(allowed.items()):
                    try:
                        proof = await FolderAncestry(AuthorizedFolders(), scope, max_depth=256).capture(
                            (item.parents[0],)
                        )
                        reverse = (item.parents[0], *proof.ancestors(item.parents[0]))
                        if root not in reverse:
                            allowed.pop(identifier)
                            continue
                        parents = tuple(reversed(reverse[: reverse.index(root)]))
                        paths[identifier] = [*(folders[parent].name for parent in parents), item.name]
                    except SourceError as error:
                        if error.code == "access_denied" or error.definitive_read_denial:
                            allowed.pop(identifier)
                        else:
                            raise

                # Changed metadata or a late denied ancestor cannot escape with a previous proof.
                async def confirm(item):
                    async with slots:
                        current = (
                            await adapter.check_access(item.item_id)
                            if item.kind == "file"
                            else await adapter.get_item(item.item_id)
                        )
                        if current != item:
                            raise SourceError("version_changed")

                await complete(confirm(item) for item in (*allowed.values(), *folders.values()))
        except TimeoutError:
            raise SourceError("timeout") from None
        await self.connections.confirm_read_grant(actor, tenant, connection_id, grant)
        async with self.authorized(actor, tenant, mapping_id) as (mapping, _, policy, _):
            if snapshot != (mapping.revision, policy.id, policy.policy_sha256):
                raise SourceError("authority_changed")
            connection = await self.connections.connections.owned(tenant, actor, connection_id)
            if connection is None or connection.revision != grant.revision:
                raise SourceError("authority_changed")
            rows = await self.mappings.run_item_states(tenant, mapping_id, run_id, tuple(allowed))
            routes = await self._run_routes(tenant, mapping_id, tuple(allowed))
            folder_history = self.api_version == 2 and mapping.schema_version == 2
            publications = (
                await self.publication_history.file_publications(
                    tenant,
                    actor,
                    mapping_id,
                    tuple(identifier for identifier, item in allowed.items() if item.kind == "file"),
                )
                if folder_history
                else {}
            )
            published_folders = await self._published_folders(tenant, tuple(allowed))
            expected = {candidate.id: candidate for candidate in candidates}
            output = []
            for row in rows:
                (
                    work,
                    origin_generation,
                    origin_version,
                    origin_state,
                    published_version,
                    published_hash,
                    attempt_id,
                    source_id,
                    asset_id,
                    digest,
                    native_version,
                    bulk_status,
                    catalog_status,
                    bulk_error,
                ) = row
                candidate, item = expected[work.id], allowed[work.id]
                if (work.object_id, work.generation, work.remote_version) != (
                    candidate.object_id,
                    candidate.generation,
                    candidate.remote_version,
                ) or (origin_generation, origin_version) != (candidate.generation, candidate.remote_version):
                    raise SourceError("authority_changed")
                status = self._item_status(
                    work,
                    item.kind,
                    native_version,
                    published_version,
                    digest,
                    published_hash,
                    bulk_status,
                    catalog_status,
                    origin_state,
                )
                detail = routes.get(work.id, {})
                if folder_history and item.kind == "file":
                    publication = publications.get(work.id)
                    detail = {**detail, "last_publication": publication}
                    if status == "searchable" and (
                        publication is None
                        or not publication.searchable
                        or publication.remote_version != work.remote_version
                    ):
                        status = "indeterminate"
                if item.kind == "folder" and work.status == "imported":
                    status = "synchronized" if work.id in published_folders else "indeterminate"
                safe_codes = {
                    "SOURCE_FORMAT_UNSUPPORTED",
                    "SOURCE_FORMAT_UNSELECTED",
                    "SOURCE_PARSER_UNAVAILABLE",
                    "SOURCE_DOWNLOAD_DENIED",
                    "SOURCE_NAME_UNSUPPORTED",
                    "SOURCE_HIERARCHY_FLATTENED",
                    "SOURCE_LOCAL_CONFLICT",
                    "SOURCE_MEMBER_REVIEW_REQUIRED",
                    "SOURCE_METADATA_PENDING",
                    "SOURCE_PROCESSING_FAILED",
                    "SOURCE_NO_TABLES",
                    "SOURCE_NATIVE_OUTCOME_UNRESOLVED",
                    "SOURCE_RETENTION_EVIDENCE_REQUIRED",
                    "SOURCE_RETENTION_UNAVAILABLE",
                    "SOURCE_PROCESSING_KIND_CHANGED",
                    "SOURCE_PROCESSING_CHANGED",
                    "SOURCE_FORMAT_REVIEW_REQUIRED",
                }
                error_code = work.error_code
                if (
                    error_code is None
                    and bulk_status in {"failed", "reconciling"}
                    and bulk_error == "BULK_NO_TABLES"
                ):
                    error_code = "SOURCE_NO_TABLES"
                if error_code is None and bulk_status == "reconciling":
                    if bulk_error == "SOURCE_RETENTION_EVIDENCE_REQUIRED":
                        error_code = bulk_error
                    elif bulk_error == "BULK_PROCESSING_FAILED":
                        error_code = "SOURCE_NATIVE_OUTCOME_UNRESOLVED"
                output.append(
                    self.run_item_type(
                        **detail,
                        id=work.id,
                        object_id=work.object_id,
                        generation=work.generation,
                        remote_version=work.remote_version,
                        kind=item.kind if item.kind in {"file", "folder"} else "unknown",
                        name=item.name,
                        relative_path=paths[work.id],
                        status=status,
                        error_code=(error_code if error_code in safe_codes else "SOURCE_ITEM_FAILED")
                        if error_code
                        else None,
                        source_id=source_id,
                        asset_id=asset_id,
                        attempt_id=attempt_id,
                        updated_at=work.updated_at,
                    )
                )
            if len(output) != len(allowed):
                raise SourceError("authority_changed")
            return self.run_item_page_type(items=output, next_cursor=continuation)

    async def _published_folders(self, tenant, identifiers):
        return set(
            await self.controls._require_session().scalars(
                select(SourceFolderPublication.work_id)
                .join(CatalogEntry, CatalogEntry.id == SourceFolderPublication.local_folder_id)
                .join(SourceObject, SourceObject.id == SourceFolderPublication.object_id)
                .where(
                    SourceFolderPublication.tenant_id == tenant,
                    SourceFolderPublication.work_id.in_(identifiers),
                    CatalogEntry.status == "ready",
                    CatalogEntry.mutation_revision == SourceFolderPublication.canonical_revision,
                    SourceObject.published_sha256 == SourceFolderPublication.canonical_sha256,
                )
            )
        )

    @staticmethod
    def _item_status(
        work,
        kind,
        native_version,
        published_version,
        digest,
        published_hash,
        bulk_status,
        catalog_status,
        origin_state,
    ):
        if work.status in {"skipped", "conflict", "retired", "failed"}:
            return work.status
        if bulk_status == "reconciling":
            return "indeterminate"
        if (
            kind == "file"
            and work.status == "imported"
            and native_version
            and native_version == published_version
            and digest == published_hash
            and catalog_status == "ready"
            and origin_state == "imported"
        ):
            return "searchable"
        if work.status == "imported" or bulk_status == "succeeded":
            return "indeterminate"
        if bulk_status == "awaiting_upload":
            return "downloading"
        if bulk_status in {"staged", "queued", "running"}:
            return "processing"
        if bulk_status == "failed":
            return "failed"
        return "observed"

    async def _scope(self, actor, tenant, identifier, *, write=False, check_api=True):
        mapping = await self.mappings.owned(tenant, actor, identifier)
        if mapping is None:
            raise SourceError("access_denied")
        await self.authority.destination(actor, tenant, self.destination(mapping), write=write)
        if check_api:
            self._check_api_schema(mapping)
        state = await self.controls._require_session().get(SourceSyncState, identifier)
        if state is None or state.tenant_id != tenant:
            raise SourceError("unavailable")
        policy = await self.controls._require_session().get(SourceMappingPolicy, state.accepted_policy_id)
        if (
            policy is None
            or policy.tenant_id != tenant
            or policy.owner != actor
            or policy.accepted_at is None
        ):
            raise SourceError("access_denied")
        return mapping, state, policy

    async def _receipt(self, actor, tenant, operation):
        return await self.controls._require_session().scalar(
            select(SourceControlOperation).where(
                SourceControlOperation.tenant_id == tenant,
                SourceControlOperation.owner == actor,
                SourceControlOperation.operation_id == operation,
            )
        )

    async def remote_capture(self, actor, tenant, mapping, policy, *, processing_required=True):
        authority = MappingPublicationAuthority(
            self.connections, self.browser, self.processing, self.connections.connections
        )
        return await authority.remote_capture(
            actor, tenant, mapping, policy, processing_required=processing_required
        )

    async def execute(
        self,
        actor: str,
        tenant: str,
        mapping_id: str,
        action: ControlAction,
        request: SourceControlInput,
        *,
        target_run_id: str | None = None,
        _occurrence: datetime | None = None,
        _claim: ScheduledClaim | None = None,
    ) -> SourceControlOutput:
        _no_remote_unit()
        await self.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(fresh=True):
            if _occurrence is not None:
                await scheduler_transaction_limits(self.controls._require_session())
            mapping, _, policy = await self._scope(actor, tenant, mapping_id, check_api=False)
            require_scheduled_command(mapping, request, _occurrence, _claim, self.api_version)
            receipt = await self._receipt(actor, tenant, request.operation_id)
            if receipt is not None:
                if receipt.api_version != self.api_version or receipt.payload_sha256 != control_digest(
                    mapping_id, action, request, target_run_id, _occurrence, api_version=self.api_version
                ):
                    raise JobConflict(
                        "Operation UUID belongs to another source command", code="IDEMPOTENCY_CONFLICT"
                    )
                return SourceControlOutput.model_validate(receipt.result_json)
            self._check_api_schema(mapping)
        hold_folder_execution = None
        if mapping.schema_version == 2 and action in {"sync", "resume", "retry"}:
            selected = parse_mapping_policy(policy.policy_json["request"])
            hold_folder_execution = await prepare_folder_execution(self.execution_readiness, selected, tenant)
        capture = (
            await self.remote_capture(actor, tenant, mapping, policy)
            if action in {"sync", "resume", "retry"}
            else None
        )
        await self.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(read_only=False):
            if _occurrence is not None:
                await scheduler_transaction_limits(self.controls._require_session())
            await self._scope(actor, tenant, mapping_id, write=True)
            previous = await self._receipt(actor, tenant, request.operation_id)
            result = await self.controls.apply(
                tenant,
                actor,
                mapping_id,
                action,
                request,
                target_run_id=target_run_id,
                capture=capture,
                _occurrence=_occurrence,
                _claim=_claim,
                api_version=self.api_version,
                hold_folder_execution=hold_folder_execution,
            )
            if previous is None:
                await self.authority.catalog._audit(
                    actor,
                    tenant,
                    "source." + action,
                    mapping_id,
                    {
                        "operation_id": request.operation_id,
                        "receipt_id": result.receipt_id,
                        "control_revision": result.control_revision,
                        "outcome": result.disposition,
                    },
                )
                if _claim is not None:
                    await self.controls._verify_scheduled_expiry(_claim)
            return result
