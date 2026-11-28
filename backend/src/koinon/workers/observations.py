# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Counts-only, bounded operational observations; never a public resource grant."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, cast

import sqlalchemy as sa
from pyfly.container import Container, service
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.transaction import Isolation, Propagation, TransactionTemplate

from koinon.assistants.entities import ChatRun
from koinon.corporate_identity.entities import CorporateProvider
from koinon.corporate_profiles.entities import CorporateProfileSnapshot
from koinon.integrations.content_sources.mapping_entities import SourceMapping
from koinon.integrations.content_sources.sync_entities import SourceSyncRun
from koinon.jobs.entities import Job
from koinon.knowledge.bulk.entities import BulkBatch, BulkItem
from koinon.knowledge.bulk.settings import BulkSettings
from koinon.knowledge.bulk_queries.entities import QueryBatch, QueryBatchItem
from koinon.knowledge.indexes.entities import KnowledgeIndex
from koinon.operations.settings import OperationalSettings
from koinon.organization_people.entities import OrganizationProfileMappingRecord
from koinon.workers.admission import WorkAdmissionSettings

QueueName = Literal[
    "conversation",
    "index",
    "attachment",
    "profile",
    "document_ingest",
    "structured_ingest",
    "callback",
    "communications",
    "bulk_intake",
    "bulk_query",
    "source_sync",
]
_MAX_ROWS = 100000


@dataclass(frozen=True, slots=True)
class QueueObservation:
    queue: QueueName
    ready: int | None
    active: int | None
    retry: int | None
    oldest_ready_age_seconds: float | None
    capacity: int
    capped: bool = False
    available: bool = True

    @property
    def demand(self) -> int | None:
        if not self.available:
            return None
        assert self.ready is not None and self.active is not None
        return self.ready + self.active


@dataclass(frozen=True, slots=True)
class WorkerObservation:
    observed_at: datetime
    queues: tuple[QueueObservation, ...]
    process_capacity: int


def queue_statement(source, ready, active, retry, created, *, limit):
    eligible = sa.select(
        sa.case((ready, 1), else_=0).label("ready"),
        sa.case((active, 1), else_=0).label("active"),
        sa.case((sa.and_(ready, retry), 1), else_=0).label("retry"),
        sa.case((ready, created), else_=None).label("oldest"),
    ).select_from(source)
    eligible = eligible.where(sa.or_(ready, active)).order_by(created).limit(limit + 1).subquery()
    return sa.select(
        sa.func.count().label("total"),
        sa.func.sum(eligible.c.ready).label("ready"),
        sa.func.sum(eligible.c.active).label("active"),
        sa.func.sum(eligible.c.retry).label("retry"),
        sa.func.min(eligible.c.oldest).label("oldest"),
    )


async def measure_queue(
    datasource,
    queue: QueueName,
    source,
    ready,
    active,
    retry,
    created,
    *,
    capacity: int,
    limit: int = _MAX_ROWS,
) -> QueueObservation:
    if (
        type(limit) is not int
        or not 1 <= limit <= _MAX_ROWS
        or type(capacity) is not int
        or not 1 <= capacity <= 100
    ):
        raise ValueError("Use a bounded queue observation and capacity")
    async with TransactionTemplate(
        datasource,
        propagation=Propagation.REQUIRES_NEW,
        isolation=Isolation.SERIALIZABLE,
        read_only=True,
        read_from_primary=True,
    ).transaction() as unit:
        assert unit is not None
        row = (
            (await unit.resource.execute(queue_statement(source, ready, active, retry, created, limit=limit)))
            .mappings()
            .one()
        )
    count = int(row["total"])
    capped = count > limit
    ready_count = min(limit, int(row["ready"] or 0))
    active_count = min(limit - ready_count, int(row["active"] or 0))
    oldest = row["oldest"]
    if isinstance(oldest, str):
        oldest = datetime.fromisoformat(oldest)
    if oldest is not None and oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=UTC)
    age = max(0, (datetime.now(UTC) - oldest).total_seconds()) if oldest is not None else None
    return QueueObservation(
        queue, ready_count, active_count, min(ready_count, int(row["retry"] or 0)), age, capacity, capped
    )


@dataclass(frozen=True)
class QueueSpec:
    name: QueueName
    datasource: str
    table: object
    ready: object
    active: object
    retry: object
    created: object
    capacity: int


def bulk_queue_specifications(now, *, capacity=8):
    due = sa.or_(
        sa.and_(Job.status == "queued", Job.available_at <= now),
        sa.and_(Job.status == "running", Job.lease_until < now),
    )
    result = []
    for name, kind, item, batch in (
        ("bulk_intake", "knowledge.bulk.intake", BulkItem, BulkBatch),
        ("bulk_query", "knowledge.bulk.query", QueryBatchItem, QueryBatch),
    ):
        source = Job.__table__.outerjoin(item, item.job_id == Job.id).outerjoin(
            batch, batch.id == item.batch_id
        )
        ready = sa.and_(
            Job.kind == kind, due, batch.cancelled.is_(False), item.status.in_(("queued", "running"))
        )
        active = sa.and_(Job.kind == kind, Job.status == "running", Job.lease_until > now)
        result.append(
            QueueSpec(
                cast(QueueName, name),
                "primary",
                source,
                ready,
                active,
                Job.attempts > 0,
                Job.created_at,
                capacity,
            )
        )
    return tuple(result)


@service(name="operations.worker_backlog")
class WorkerBacklog:
    def __init__(
        self,
        datasources: DataSourceRegistry,
        settings: OperationalSettings,
        container: Container,
        admission: WorkAdmissionSettings,
    ):
        self.datasources, self.settings, self.container = datasources, settings, container
        self.admission = admission

    async def snapshot(self, *, limit: int = _MAX_ROWS) -> WorkerObservation:
        now = datetime.now(UTC)
        rows = []

        async def observe(name, source, table, ready, active, retry, created, capacity):
            capacity = min(capacity, self.admission.capacity_for(name))
            if source not in self.datasources.names():
                rows.append(QueueObservation(name, None, None, None, None, capacity, available=False))
                return
            rows.append(
                await measure_queue(
                    self.datasources.get(source),
                    name,
                    table,
                    ready,
                    active,
                    retry,
                    created,
                    capacity=capacity,
                    limit=limit,
                )
            )

        from flycanon.config import CanonSettings
        from flyquery.config import FlyquerySettings

        canon = self.container.resolve(CanonSettings) if self.container.contains_type(CanonSettings) else None
        structured = (
            self.container.resolve(FlyquerySettings)
            if self.container.contains_type(FlyquerySettings)
            else None
        )
        bulk = (
            self.container.resolve(BulkSettings)
            if self.container.contains_type(BulkSettings)
            else BulkSettings()
        )
        for spec in queue_specifications(now, self.settings, canon=canon, structured=structured, bulk=bulk):
            await observe(
                spec.name,
                spec.datasource,
                spec.table,
                spec.ready,
                spec.active,
                spec.retry,
                spec.created,
                spec.capacity,
            )
        return WorkerObservation(now, tuple(rows), self.admission.process_capacity)


def queue_specifications(now, settings, *, canon=None, structured=None, bulk=None, schema=None):
    if schema not in (None, "public"):
        raise ValueError("Queue observations use the native public schema")
    rows = []

    def append(name, datasource, table, ready, active, retry, created, capacity):
        rows.append(QueueSpec(name, datasource, table, ready, active, retry, created, capacity))

    ready = sa.or_(
        sa.and_(ChatRun.status == "queued", ChatRun.available_at <= now),
        sa.and_(ChatRun.status == "running", ChatRun.lease_until <= now),
    )
    active = sa.and_(ChatRun.status == "running", ChatRun.lease_until > now)
    append(
        "conversation",
        "primary",
        ChatRun,
        sa.and_(ready, ChatRun.attempts < 2),
        active,
        ChatRun.attempts > 0,
        ChatRun.created_at,
        settings.worker_concurrency,
    )
    ready = sa.and_(
        sa.or_(
            sa.and_(Job.status == "queued", Job.available_at <= now),
            sa.and_(Job.status == "running", Job.lease_until <= now),
        ),
        Job.attempts < Job.max_attempts,
    )
    active = sa.and_(Job.status == "running", Job.lease_until > now)
    runs = SourceSyncRun.__table__.join(
        SourceMapping,
        sa.and_(
            SourceMapping.id == SourceSyncRun.mapping_id, SourceMapping.tenant_id == SourceSyncRun.tenant_id
        ),
    ).join(
        Job,
        sa.and_(
            Job.id == SourceSyncRun.job_id,
            Job.tenant_id == SourceSyncRun.tenant_id,
            Job.resource_id == SourceSyncRun.mapping_id,
        ),
    )
    live_run = sa.and_(
        Job.kind == "content.source.reconcile",
        SourceSyncRun.status.in_(("queued", "running", "reconciling")),
    )
    append(
        "source_sync",
        "primary",
        runs,
        sa.and_(
            live_run,
            Job.status.in_(("queued", "running")),
            Job.available_at <= now,
            Job.attempts < Job.max_attempts,
            sa.or_(Job.lease_until.is_(None), Job.lease_until <= now),
        ),
        sa.and_(live_run, active, Job.worker_id.is_not(None)),
        Job.attempts > 0,
        Job.created_at,
        1,
    )
    indexes = Job.__table__.join(KnowledgeIndex, KnowledgeIndex.job_id == Job.id)
    relevant = sa.and_(
        Job.kind == "knowledge.index", KnowledgeIndex.status.in_(("queued", "building", "awaiting_index"))
    )
    append(
        "index",
        "primary",
        indexes,
        sa.and_(ready, relevant),
        sa.and_(active, relevant),
        Job.attempts > 0,
        Job.created_at,
        1,
    )
    relevant = Job.kind.in_(("chat.attachment.extract", "chat.attachment.expire", "chat.attachment.purge"))
    append(
        "attachment",
        "primary",
        Job,
        sa.and_(ready, relevant),
        sa.and_(active, relevant),
        Job.attempts > 0,
        Job.created_at,
        1,
    )
    profile = CorporateProfileSnapshot
    mapping = OrganizationProfileMappingRecord
    # EXISTS avoids counting one profile twice when it has several enabled mappings.
    policy = sa.exists(
        sa.select(mapping.tenant_id).where(
            mapping.tenant_id == profile.tenant_id,
            mapping.provider_id == profile.provider_id,
            mapping.enabled.is_(True),
            mapping.profile_sync_json.is_not(None),
        )
    )
    provider = sa.exists(
        sa.select(CorporateProvider.id).where(
            CorporateProvider.id == profile.provider_id,
            CorporateProvider.tenant_id == profile.tenant_id,
            CorporateProvider.status == "active",
        )
    )
    base = sa.and_(provider, policy, profile.external_subject.is_not(None), profile.status != "conflict")
    ready = sa.and_(
        base,
        profile.next_due_at <= now,
        sa.or_(profile.lease_until.is_(None), profile.lease_until <= now),
    )
    active = sa.and_(base, profile.status == "running", profile.lease_until > now)
    append("profile", "primary", profile, ready, active, profile.lease_generation > 0, profile.next_due_at, 2)
    from flycanon.models.entities.ingest_job import IngestJobRow

    doc = IngestJobRow
    cutoff = now - timedelta(seconds=canon.ingest_timeout_s if canon else 600)
    valid = sa.and_(doc.kind == "ingest", doc.attempts <= (canon.ingest_max_attempts if canon else 3))
    ready = sa.and_(
        valid, sa.or_(doc.status == "queued", sa.and_(doc.status == "running", doc.started_at <= cutoff))
    )
    active = sa.and_(doc.kind == "ingest", doc.status == "running", doc.started_at > cutoff)
    append("document_ingest", "canon_admin", doc, ready, active, doc.attempts > 0, doc.created_at, 1)
    jobs = sa.table(
        "flyquery_ingest_jobs",
        sa.column("status", sa.String),
        sa.column("attempts", sa.Integer),
        sa.column("started_at", sa.DateTime(timezone=True)),
        sa.column("created_at", sa.DateTime(timezone=True)),
        schema=schema,
    )
    cutoff = now - timedelta(seconds=structured.processing_lease_s if structured else 1800)
    ready = sa.and_(
        jobs.c.attempts < (structured.ingest_max_attempts if structured else 3),
        sa.or_(jobs.c.status == "PENDING", sa.and_(jobs.c.status == "RUNNING", jobs.c.started_at <= cutoff)),
    )
    active = sa.and_(jobs.c.status == "RUNNING", jobs.c.started_at > cutoff)
    append(
        "structured_ingest",
        "structured_admin",
        jobs,
        ready,
        active,
        jobs.c.attempts > 0,
        jobs.c.created_at,
        1,
    )
    from flyquery.core.services.callbacks.callback_repository import _OUTBOX

    callback_table = (
        sa.table(_OUTBOX.name, *(sa.column(column.name, column.type) for column in _OUTBOX.c), schema=schema)
        if schema
        else _OUTBOX
    )
    callback = callback_table.c
    ready = sa.and_(callback.status == "PENDING", callback.next_attempt_at <= now)
    active = sa.and_(
        callback.status == "PENDING",
        callback.next_attempt_at > now,
        callback.last_attempt_at.is_not(None),
        callback.last_status_code.is_(None),
        callback.last_error.is_(None),
    )
    append(
        "callback",
        "structured_admin",
        callback_table,
        ready,
        active,
        callback.attempts > 0,
        callback.created_at,
        1,
    )
    communications = communications_source(now)
    append(
        "communications",
        "primary",
        communications,
        communications.c.ready,
        communications.c.active,
        communications.c.retry,
        communications.c.created_at,
        1,
    )
    rows.extend(bulk_queue_specifications(now, capacity=bulk.max_workers_global if bulk else 8))
    return tuple(rows)


def communications_source(now):
    from koinon.communications.entities import DigestSubscriptionRecord, OutboxRecord

    event, subscription = OutboxRecord, DigestSubscriptionRecord
    ready = sa.or_(
        sa.and_(event.status.in_(("queued", "deferred")), event.next_attempt_at <= now),
        sa.and_(event.status.in_(("preparing", "sending")), event.lease_until <= now),
    )
    active = sa.and_(event.status.in_(("preparing", "sending")), event.lease_until > now)
    deliveries = sa.select(
        ready.label("ready"),
        active.label("active"),
        (event.attempt_count > 0).label("retry"),
        event.created_at.label("created_at"),
    )
    launches = sa.select(
        sa.and_(subscription.enabled.is_(True), subscription.next_due_at <= now).label("ready"),
        sa.literal(False).label("active"),
        sa.literal(False).label("retry"),
        subscription.next_due_at.label("created_at"),
    )
    return sa.union_all(deliveries, launches).subquery()
