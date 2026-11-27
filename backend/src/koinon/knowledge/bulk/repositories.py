# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
from datetime import UTC, datetime, timedelta

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from pyfly.kernel import ConflictException, RateLimitException, ServiceUnavailableException
from sqlalchemy import (
    and_,
    cast,
    exists,
    func,
    literal,
    literal_column,
    or_,
    select,
    text,
    true,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from koinon.assistants.entities import Provider
from koinon.catalog.ancestry_queries import active_folder_roots
from koinon.catalog.entities import CatalogEntry, Membership, Tenant
from koinon.jobs.entities import Job
from koinon.knowledge.bulk.entities import (
    BulkBatch,
    BulkItem,
    BulkQuota,
    BulkRecovery,
    BulkTableReservation,
    BulkUpload,
    BulkUploadState,
    now,
)
from koinon.knowledge.bulk.ports import IntakeUsage
from koinon.knowledge.connections.entities import KnowledgeConnection
from koinon.knowledge.entities import DomainBinding
from koinon.tokens.entities import PersonalToken


def ingestion_embedding_role(mode: str) -> str:
    return "documents.embedding" if mode == "document" else "structured.embedding"


async def resolve_ingestion_connection(
    session, tenant: str, workspace: str, mode: str, *, lock: bool
) -> dict:
    """Resolve the workspace override or tenant default used for bulk ingestion."""
    role = ingestion_embedding_role(mode)
    domain = role.partition(".")[0]
    selected = None
    for scope in (workspace, None):
        assignment = select(KnowledgeConnection).where(
            KnowledgeConnection.tenant_id == tenant,
            KnowledgeConnection.workspace_id == scope,
            KnowledgeConnection.domain == domain,
            KnowledgeConnection.role == role,
        )
        if lock:
            assignment = assignment.with_for_update(read=True)
        selected = await session.scalar(assignment.execution_options(populate_existing=True))
        if selected is not None:
            break
    provider = None
    if selected is not None:
        provider_query = select(
            Provider.id, Provider.enabled, Provider.validated_revision, Provider.revision, Provider.model_ids
        ).where(Provider.id == selected.provider_id, Provider.tenant_id == tenant)
        if lock:
            provider_query = provider_query.with_for_update(read=True)
        provider = (await session.execute(provider_query)).one_or_none()
    if (
        selected is None
        or not selected.enabled
        or selected.mode != "provider"
        or provider is None
        or not provider.enabled
        or provider.validated_revision != provider.revision
        or selected.model_id not in provider.model_ids
        or not selected.dimensions
        or not selected.embedding_fingerprint
    ):
        raise ServiceUnavailableException(
            "A current validated ingestion embedding connection is required",
            code="BULK_CONNECTION_REQUIRED",
        )
    return {
        "connection_id": selected.id,
        "revision": selected.revision,
        "provider_id": provider.id,
        "provider_revision": provider.revision,
        "model_id": selected.model_id,
        "model_options": selected.model_options,
        "dimensions": selected.dimensions,
        "storage_dimensions": selected.storage_dimensions,
        "embedding_fingerprint": selected.embedding_fingerprint,
    }


def _next_worker_tenant(kind, clock, lower, upper, capped):
    # Seek on the job index first. An organization with no open jobs costs no
    # per-tenant probes, even when it sorts between two busy organizations.
    keys = select(Job.tenant_id).where(Job.kind == kind)
    if lower is not None:
        keys = keys.where(Job.tenant_id > lower)
    if upper is not None:
        keys = keys.where(Job.tenant_id <= upper)
    keys = keys.order_by(Job.tenant_id).limit(1)
    queued = keys.where(Job.status == literal_column("'queued'"), Job.available_at <= clock).subquery()
    expired = keys.where(Job.status == literal_column("'running'"), Job.lease_until < clock).subquery()
    possible = union_all(select(queued), select(expired)).subquery()
    first = select(func.min(possible.c.tenant_id)).scalar_subquery()
    tenants = select(Tenant.id).where(Tenant.id >= first)
    if upper is not None:
        tenants = tenants.where(Tenant.id <= upper)
    if capped:
        tenants = tenants.where(Tenant.id.not_in(capped))
    return tenants.order_by(Tenant.id).limit(1).with_for_update(of=Tenant, skip_locked=True).subquery()


def _worker_head(pending, kind, clock, tenant):
    # The queued index supplies the oldest due job. The other index selects
    # expired leases independently of the number of future queued jobs.
    ordered = (
        pending.where(Job.kind == kind, Job.tenant_id == tenant.c.id)
        .correlate(tenant)
        .order_by(Job.available_at, Job.created_at, Job.id)
        .limit(1)
    )
    queued = ordered.where(Job.status == literal_column("'queued'"), Job.available_at <= clock).subquery()
    expired = ordered.where(Job.status == literal_column("'running'"), Job.lease_until < clock).subquery()
    first = union_all(select(queued), select(expired)).subquery()
    return select(first.c.id).order_by(first.c.available_at, first.c.created_at, first.c.id).limit(1)


@repository(name="knowledge.bulk.repository")
class BulkRepository(Repository[BulkBatch, str]):
    def orders_catalog_writes(self) -> bool:
        return self._require_session().get_bind().dialect.name == "postgresql"

    async def order_catalog_write(self) -> None:
        """Queue ordinary intake writers before they take catalog and job row locks."""
        session = self._require_session()
        previous, milliseconds = (
            await session.execute(
                text(
                    "SELECT current_setting('lock_timeout'), setting::integer FROM pg_catalog.pg_settings "
                    "WHERE name='lock_timeout'"
                )
            )
        ).one()
        cap_wait = milliseconds == 0 or milliseconds > 2000
        if cap_wait:
            await session.scalar(select(func.set_config("lock_timeout", "2s", True)))
        # PostgreSQL's two-integer keys occupy a distinct space from bigint keys.
        await session.execute(
            text(
                "SELECT pg_catalog.pg_advisory_xact_lock("
                "hashtext('koinon.bulk'), hashtext('catalog-write.v1'))"
            )
        )
        if cap_wait:
            await session.scalar(select(func.set_config("lock_timeout", previous, True)))

    async def receipt_authority_lock(self, tenant_id: str, subject: str) -> None:
        session = self._require_session()
        await session.scalar(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update())
        await session.execute(
            select(Membership.id)
            .where(
                Membership.tenant_id == tenant_id,
                Membership.subject == subject,
            )
            .order_by(Membership.id)
            .with_for_update(read=True)
        )

    async def receipt_item(self, batch_id: str, item_id: str, *, lock: bool = False):
        query = select(
            BulkItem.id,
            BulkItem.batch_id,
            BulkItem.job_id,
            BulkItem.mode,
            BulkItem.status,
            BulkItem.source_id,
            BulkItem.asset_id,
            BulkItem.sha256,
            BulkItem.size_bytes,
            BulkItem.native_workspace_id,
        ).where(BulkItem.batch_id == batch_id, BulkItem.id == item_id)
        if lock:
            query = query.with_for_update()
        return (await self._require_session().execute(query)).one_or_none()

    async def receipt_execution(self, tenant: str, subject: str, batch_id: str, item_id: str):
        session = self._require_session()
        batch = (
            await session.execute(
                select(
                    BulkBatch.id,
                    BulkBatch.token_id,
                    BulkBatch.workspace_id,
                    BulkBatch.project_id,
                    BulkBatch.parent_id,
                )
                .where(
                    BulkBatch.id == batch_id,
                    BulkBatch.tenant_id == tenant,
                    BulkBatch.subject == subject,
                )
                .with_for_update()
            )
        ).one_or_none()
        item = await self.receipt_item(batch_id, item_id, lock=True)
        job = (
            (
                await session.execute(
                    select(
                        Job.id,
                        Job.status,
                        Job.worker_id,
                        Job.attempts,
                    )
                    .where(
                        Job.id == item.job_id,
                        Job.tenant_id == tenant,
                        Job.resource_id == item.asset_id,
                        Job.kind == "knowledge.bulk.intake",
                    )
                    .with_for_update()
                )
            ).one_or_none()
            if item and item.job_id
            else None
        )
        return job, item, batch

    async def receipt_matches(self, item_id: str, receipt: dict, *, allow_missing: bool) -> bool:
        condition = cast(BulkItem.receipt_json, JSONB) == receipt
        if allow_missing:
            condition = or_(BulkItem.receipt_json.is_(None), condition)
        return bool(
            await self._require_session().scalar(
                select(BulkItem.id).where(
                    BulkItem.id == item_id,
                    condition,
                )
            )
        )

    async def source_receipt_reservation(self, tenant: str, subject: str, batch_id: str, item_id: str):
        from koinon.integrations.content_sources.import_entities import SourceImportAttempt
        from koinon.integrations.content_sources.publication_entities import SourcePublicationBaseline

        return (
            await self._require_session().execute(
                select(
                    BulkItem.id,
                    BulkItem.mode,
                    BulkItem.native_workspace_id,
                    BulkItem.source_id,
                    BulkItem.asset_id,
                    BulkItem.sha256,
                    BulkItem.size_bytes,
                    BulkItem.reservation_json["native_dataset_id"].as_string().label("dataset_id"),
                    BulkItem.reservation_json["native_file_id"].as_string().label("file_id"),
                    BulkItem.reservation_json["catalog_file_version_id"]
                    .as_string()
                    .label("catalog_file_version_id"),
                    SourceImportAttempt.id.label("source_attempt_id"),
                    SourcePublicationBaseline.descriptor_sha256.label("source_publication_sha256"),
                )
                .join(BulkBatch, BulkBatch.id == BulkItem.batch_id)
                .join(
                    SourceImportAttempt,
                    SourceImportAttempt.intake_item_id == BulkItem.id,
                )
                .join(
                    SourcePublicationBaseline,
                    SourcePublicationBaseline.attempt_id == SourceImportAttempt.id,
                )
                .where(
                    BulkBatch.id == batch_id,
                    BulkBatch.tenant_id == tenant,
                    BulkBatch.subject == subject,
                    BulkItem.id == item_id,
                    SourceImportAttempt.tenant_id == tenant,
                    SourcePublicationBaseline.tenant_id == tenant,
                )
            )
        ).one_or_none()

    async def settle_receipt(self, job_id: str, item_id: str, batch_id: str, receipt: dict) -> None:
        session = self._require_session()
        await session.execute(
            update(BulkItem)
            .where(BulkItem.id == item_id)
            .values(
                receipt_json=receipt,
                native_id=receipt["native_asset_id"],
                status="succeeded",
                error_code=None,
            )
        )
        await session.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(
                status="succeeded",
                progress=100,
                worker_id=None,
                lease_until=None,
                result={"batch_id": batch_id, "item_id": item_id},
            )
        )
        await session.execute(
            update(BulkBatch)
            .where(BulkBatch.id == batch_id)
            .values(
                revision=BulkBatch.revision + 1,
            )
        )

    async def source_owned(self, tenant: str, item_id: str) -> bool:
        # Fail closed even if the optional source adapter is missing from composition.
        from koinon.integrations.content_sources.import_entities import SourceImportAttempt
        from koinon.integrations.content_sources.sync_entities import SourceImportedAsset

        session = self._require_session()
        row = (
            await session.execute(
                select(BulkBatch.request_json["_source_admission"], BulkItem.asset_id)
                .join(BulkItem, BulkItem.batch_id == BulkBatch.id)
                .where(BulkBatch.tenant_id == tenant, BulkItem.id == item_id)
            )
        ).first()
        if row is None:
            return False
        return (
            row[0] is not None
            or bool(
                await session.scalar(
                    select(
                        exists().where(
                            SourceImportAttempt.tenant_id == tenant,
                            SourceImportAttempt.intake_item_id == item_id,
                        )
                    )
                )
            )
            or bool(
                await session.scalar(
                    select(
                        exists().where(
                            SourceImportedAsset.tenant_id == tenant, SourceImportedAsset.asset_id == row[1]
                        )
                    )
                )
            )
        )

    async def table_reservations(self, item_id: str) -> list[BulkTableReservation]:
        return list(
            (
                await self._require_session().scalars(
                    select(BulkTableReservation)
                    .where(BulkTableReservation.item_id == item_id)
                    .order_by(BulkTableReservation.ordinal)
                    .limit(17)
                )
            ).all()
        )

    async def add_table_reservation(self, row: BulkTableReservation) -> None:
        self._require_session().add(row)
        await self._require_session().flush()

    async def catalog_locks(self, tenant: str, identifiers: tuple[str, ...]) -> None:
        rows = await self._require_session().scalars(
            select(CatalogEntry)
            .where(CatalogEntry.tenant_id == tenant, CatalogEntry.id.in_(identifiers))
            .order_by(CatalogEntry.id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        rows.all()

    async def authority_lock(self, tenant_id: str, subject: str, token_id: str | None) -> None:
        session = self._require_session()
        await session.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
        await session.execute(
            select(Membership)
            .where(Membership.tenant_id == tenant_id, Membership.subject == subject)
            .order_by(Membership.id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        if token_id:
            await session.scalar(
                select(PersonalToken)
                .where(PersonalToken.id == token_id)
                .with_for_update(read=True)
                .execution_options(populate_existing=True)
            )

    async def quota(self, identifier: str) -> BulkQuota:
        session = self._require_session()
        dialect = session.get_bind().dialect.name
        insert = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
        if insert is None:
            raise ServiceUnavailableException(
                "Bulk storage requires PostgreSQL or SQLite", code="BULK_DATABASE_UNSUPPORTED"
            )
        await session.execute(
            insert(BulkQuota)
            .values(id=identifier, reserved_bytes=0, active_uploads=0)
            .on_conflict_do_nothing(index_elements=["id"])
        )
        return (
            await session.scalars(
                select(BulkQuota)
                .where(BulkQuota.id == identifier)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).one()

    async def keyed(self, tenant: str, key: str) -> BulkBatch | None:
        return await self._require_session().scalar(
            select(BulkBatch)
            .where(BulkBatch.tenant_id == tenant, BulkBatch.key_hash == key)
            .execution_options(populate_existing=True)
        )

    async def admission_counts(self, tenant: str, subject: str) -> tuple[int, int, int]:
        usage = await self.intake_usage(tenant, subject)
        return usage.charged_batches, usage.active_tenant_batches, usage.active_subject_batches

    async def intake_usage(self, tenant: str, subject: str) -> IntakeUsage:
        session = self._require_session()
        if session.get_bind().dialect.name != "sqlite":
            row = (
                (
                    await session.execute(
                        text("SELECT * FROM intake_capacity.usage(:tenant, :subject)"),
                        {"tenant": tenant, "subject": subject},
                    )
                )
                .mappings()
                .one()
            )
            return IntakeUsage(**row)
        # Standalone SQLite bulk intake retains all historical batch charges.
        history = int(
            await session.scalar(
                select(func.count()).select_from(BulkBatch).where(BulkBatch.tenant_id == tenant)
            )
            or 0
        )
        live_items = exists(
            select(BulkItem.id)
            .where(
                BulkItem.batch_id == BulkBatch.id, BulkItem.status.in_(["queued", "running", "reconciling"])
            )
            .correlate(BulkBatch)
        )
        active = and_(
            BulkBatch.tenant_id == tenant,
            BulkBatch.cancelled.is_(False),
            or_(and_(BulkBatch.submitted.is_(False), BulkBatch.expires_at > now()), live_items),
        )
        tenant_active = int(
            await session.scalar(select(func.count()).select_from(BulkBatch).where(active)) or 0
        )
        actor_active = int(
            await session.scalar(
                select(func.count()).select_from(BulkBatch).where(active, BulkBatch.subject == subject)
            )
            or 0
        )
        items = await session.scalar(
            select(func.count()).select_from(BulkItem).join(BulkBatch).where(BulkBatch.tenant_id == tenant)
        )
        return IntakeUsage(history, tenant_active, actor_active, int(items or 0), 100_000)

    async def charge_batch(self, tenant: str, batch_id: str) -> bool:
        session = self._require_session()
        if session.get_bind().dialect.name == "sqlite":
            # The batch itself is counted by the conservative SQLite adapter.
            return False
        try:
            return (
                await session.execute(
                    text("SELECT intake_capacity.charge_batch(:tenant, :batch)"),
                    {"tenant": tenant, "batch": batch_id},
                )
            ).scalar_one()
        except IntegrityError as error:
            driver = error.orig
            # SQLAlchemy's asyncpg adapter chains the original driver exception.
            detail = getattr(driver, "diag", None) or getattr(driver, "__cause__", None)
            if (
                getattr(driver, "sqlstate", None) == "23514"
                and getattr(detail, "constraint_name", None) == "intake_retained_item_limit"
            ):
                raise RateLimitException(
                    "Retained intake items reached the installed limit", code="BULK_RETAINED_ITEM_LIMIT"
                ) from error
            raise

    async def settle_source_batch(
        self, tenant: str, batch_id: str, attempt_id: str, acknowledgement_sha256: str
    ) -> bool:
        return (
            await self._require_session().execute(
                text("SELECT intake_capacity.settle_source_batch(:tenant, :batch, :attempt, :digest)"),
                {
                    "tenant": tenant,
                    "batch": batch_id,
                    "attempt": attempt_id,
                    "digest": acknowledgement_sha256,
                },
            )
        ).scalar_one()

    async def scoped(
        self, tenant: str, subject: str, identifier: str, *, lock: bool = False
    ) -> BulkBatch | None:
        query = select(BulkBatch).where(
            BulkBatch.id == identifier, BulkBatch.tenant_id == tenant, BulkBatch.subject == subject
        )
        if lock:
            query = query.with_for_update()
        return await self._require_session().scalar(query.execution_options(populate_existing=True))

    async def item(self, batch_id: str, identifier: str, *, lock: bool = False) -> BulkItem | None:
        query = select(BulkItem).where(BulkItem.batch_id == batch_id, BulkItem.id == identifier)
        if lock:
            query = query.with_for_update()
        return await self._require_session().scalar(query.execution_options(populate_existing=True))

    async def all_items(self, batch_id: str) -> list[BulkItem]:
        return list(
            (
                await self._require_session().scalars(
                    select(BulkItem)
                    .where(BulkItem.batch_id == batch_id)
                    .order_by(BulkItem.ordinal, BulkItem.id)
                    .limit(101)
                )
            ).all()
        )

    async def counts(self, batch_id: str) -> dict[str, int]:
        return dict(
            (
                await self._require_session().execute(
                    select(BulkItem.status, func.count())
                    .where(BulkItem.batch_id == batch_id)
                    .group_by(BulkItem.status)
                )
            ).all()
        )

    async def page(self, batch_id: str, page: int, page_size: int) -> tuple[list[BulkItem], int]:
        session = self._require_session()
        where = BulkItem.batch_id == batch_id
        total = int(await session.scalar(select(func.count()).select_from(BulkItem).where(where)) or 0)
        rows = await session.scalars(
            select(BulkItem)
            .where(where)
            .order_by(BulkItem.ordinal, BulkItem.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(rows.all()), total

    async def visible_page(
        self,
        tenant: str,
        subject: str,
        token_id: str | None,
        page: int,
        page_size: int,
        *,
        allowed_workspaces,
        allowed_assets,
        allowed_resources,
    ) -> tuple[list[BulkBatch], int]:
        workspace, project, parent, source, asset = [aliased(CatalogEntry) for _ in range(5)]
        predicates = [
            BulkBatch.tenant_id == tenant,
            BulkBatch.subject == subject,
            BulkBatch.token_id == token_id,
        ]
        if allowed_workspaces is not None:
            predicates.append(BulkBatch.workspace_id.in_(allowed_workspaces))
        admitted = None
        if allowed_assets is not None:
            admitted = (
                select(CatalogEntry.id, literal(0).label("depth"))
                .where(CatalogEntry.tenant_id == tenant, CatalogEntry.id.in_(allowed_assets))
                .cte("bulk_admitted", recursive=True)
            )
            child = aliased(CatalogEntry)
            admitted = admitted.union_all(
                select(child.id, admitted.c.depth + 1)
                .join(admitted, child.parent_id == admitted.c.id)
                .where(child.tenant_id == tenant, admitted.c.depth < 15)
            )

        def visible(entry):
            condition = and_(entry.tenant_id == tenant, entry.status != "archived")
            if admitted is not None:
                condition = and_(
                    condition, or_(entry.id.in_(allowed_resources or []), entry.id.in_(select(admitted.c.id)))
                )
            return condition

        destinations = active_folder_roots(
            tenant, select(BulkBatch.parent_id).where(*predicates), visible, name="bulk_destinations"
        )
        valid_item = exists(
            select(asset.id)
            .select_from(asset)
            .join(source, source.id == asset.parent_id)
            .where(
                asset.id == BulkItem.asset_id,
                source.id == BulkItem.source_id,
                asset.kind == BulkItem.mode,
                source.kind == "source",
                source.parent_id == BulkBatch.parent_id,
                asset.workspace_id == BulkBatch.workspace_id,
                source.workspace_id == BulkBatch.workspace_id,
                asset.project_id == BulkBatch.project_id,
                source.project_id == BulkBatch.project_id,
                visible(source),
                visible(asset),
            )
            .correlate(BulkItem, BulkBatch)
        )
        denied_item = exists(
            select(BulkItem.id).where(BulkItem.batch_id == BulkBatch.id, ~valid_item).correlate(BulkBatch)
        )
        statement = (
            select(BulkBatch)
            .join(workspace, workspace.id == BulkBatch.workspace_id)
            .join(project, project.id == BulkBatch.project_id)
            .join(parent, parent.id == BulkBatch.parent_id)
            .join(destinations, destinations.c.root_id == parent.id)
            .where(
                *predicates,
                workspace.kind == "workspace",
                workspace.parent_id.is_(None),
                workspace.workspace_id == workspace.id,
                project.kind == "project",
                project.parent_id == workspace.id,
                project.workspace_id == workspace.id,
                project.project_id == project.id,
                parent.kind.in_(["collection", "corpus"]),
                destinations.c.workspace_id == workspace.id,
                destinations.c.project_id == project.id,
                parent.workspace_id == workspace.id,
                parent.project_id == project.id,
                visible(workspace),
                visible(project),
                visible(parent),
                ~denied_item,
            )
        )
        session = self._require_session()
        total = int(await session.scalar(select(func.count()).select_from(statement.subquery())) or 0)
        rows = await session.scalars(
            statement.order_by(BulkBatch.created_at.desc(), BulkBatch.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
            .execution_options(populate_existing=True)
        )
        return list(rows.all()), total

    async def add_item(self, item: BulkItem) -> None:
        self._require_session().add(item)
        await self._require_session().flush()

    async def upload(self, item: str, key: str) -> BulkUpload | None:
        return await self._require_session().scalar(
            select(BulkUpload)
            .where(BulkUpload.item_id == item, BulkUpload.key_hash == key)
            .execution_options(populate_existing=True)
        )

    async def upload_count(self, item_id: str) -> int:
        return int(
            await self._require_session().scalar(
                select(func.count()).select_from(BulkUpload).where(BulkUpload.item_id == item_id)
            )
            or 0
        )

    async def clock(self) -> datetime:
        session = self._require_session()
        value = await session.scalar(
            select(
                func.clock_timestamp()
                if session.get_bind().dialect.name == "postgresql"
                else func.current_timestamp()
            )
        )
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if not isinstance(value, datetime):
            raise ServiceUnavailableException("Primary clock is unavailable", code="BULK_DATABASE_CLOCK")
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value

    async def expired_staging(self) -> list[tuple[str, str, int]]:
        timestamp = await self.clock()
        rows = await self._require_session().execute(
            select(BulkBatch.tenant_id, BulkUploadState.upload_id, BulkUploadState.generation)
            .select_from(BulkBatch)
            .join(BulkItem, BulkItem.batch_id == BulkBatch.id)
            .join(BulkUpload, BulkUpload.item_id == BulkItem.id)
            .join(BulkUploadState, BulkUploadState.upload_id == BulkUpload.id)
            .where(
                BulkUploadState.operation.in_(["writing", "verifying"]),
                BulkUploadState.lease_until <= timestamp,
            )
            .order_by(BulkUploadState.lease_until, BulkUploadState.upload_id)
            .limit(32)
        )
        return [(row[0], row[1], row[2]) for row in rows]

    async def upload_state(self, identifier: str, *, lock: bool = False) -> BulkUploadState | None:
        query = select(BulkUploadState).where(BulkUploadState.upload_id == identifier)
        if lock:
            query = query.with_for_update()
        return await self._require_session().scalar(query.execution_options(populate_existing=True))

    async def recovery(self, batch: str, key_hash: str) -> BulkRecovery | None:
        return await self._require_session().scalar(
            select(BulkRecovery)
            .where(BulkRecovery.batch_id == batch, BulkRecovery.key_hash == key_hash)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def recovery_by_id(self, identifier: str) -> BulkRecovery | None:
        return await self._require_session().scalar(
            select(BulkRecovery)
            .where(BulkRecovery.id == identifier)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def add_upload_state(self, state: BulkUploadState) -> None:
        self._require_session().add(state)
        await self._require_session().flush()

    async def add_recovery(self, row: BulkRecovery) -> None:
        self._require_session().add(row)
        await self._require_session().flush()

    async def upload_by_id(self, identifier: str, *, lock: bool = False) -> BulkUpload | None:
        query = select(BulkUpload).where(BulkUpload.id == identifier)
        if lock:
            query = query.with_for_update()
        return await self._require_session().scalar(query.execution_options(populate_existing=True))

    async def tenant_upload(self, tenant: str, identifier: str, *, lock: bool = False) -> BulkUpload | None:
        query = (
            select(BulkUpload)
            .join(BulkItem, BulkItem.id == BulkUpload.item_id)
            .join(BulkBatch, BulkBatch.id == BulkItem.batch_id)
            .where(BulkUpload.id == identifier, BulkBatch.tenant_id == tenant)
        )
        if lock:
            query = query.with_for_update(of=BulkUpload)
        return await self._require_session().scalar(query.execution_options(populate_existing=True))

    async def latest_upload(self, item_id: str) -> BulkUpload | None:
        return await self._require_session().scalar(
            select(BulkUpload)
            .where(BulkUpload.item_id == item_id)
            .order_by(BulkUpload.created_at.desc(), BulkUpload.id)
            .limit(1)
        )

    async def add_upload(self, row: BulkUpload) -> None:
        self._require_session().add(row)
        await self._require_session().flush()

    async def flush(self) -> None:
        await self._require_session().flush()

    async def connection(self, tenant: str, workspace: str, mode: str) -> dict:
        return await resolve_ingestion_connection(self._require_session(), tenant, workspace, mode, lock=True)

    async def workspace_matches(self, tenant: str, workspace: str, domain: str, native_id: str) -> bool:
        binding = await self._require_session().scalar(
            select(DomainBinding)
            .where(
                DomainBinding.tenant_id == tenant,
                DomainBinding.catalog_id == workspace,
                DomainBinding.domain == domain,
                DomainBinding.entity_kind == "workspace",
            )
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        return (
            binding is not None
            and binding.workspace_id == workspace
            and binding.native_id == native_id
            and binding.native_workspace_id == native_id
        )

    async def worker_candidates(self, pending, kind, clock, cursor, global_limit, tenant_limit):
        """Visit each eligible tenant once in circular key order under the worker quota lock."""
        session = self._require_session()
        # Literal states also match the partial indexes in PostgreSQL generic prepared plans.
        running = Job.status == literal_column("'running'")
        active = (
            await session.execute(
                select(Job.tenant_id, func.count())
                .where(
                    Job.kind.in_(("knowledge.bulk.intake", "knowledge.bulk.query")),
                    running,
                    Job.lease_until > clock,
                )
                .group_by(Job.tenant_id)
            )
        ).all()
        if sum(count for _, count in active) >= global_limit:
            return
        capped = [tenant for tenant, count in active if count >= tenant_limit]
        ranges = [(cursor, None), (None, cursor)] if cursor is not None else [(None, None)]
        for lower, upper in ranges:
            while True:
                tenant = _next_worker_tenant(kind, clock, lower, upper, capped)
                head = _worker_head(pending, kind, clock, tenant)
                if session.get_bind().dialect.name == "postgresql":
                    eligible = head.lateral("eligible")
                    page = select(tenant.c.id, eligible.c.id).select_from(tenant.outerjoin(eligible, true()))
                else:
                    page = select(tenant.c.id, head.scalar_subquery())
                row = (await session.execute(page)).first()
                if row is None:
                    break
                lower, identifier = row
                if identifier is not None:
                    yield identifier, lower

    async def claim(
        self, worker: str, lease_seconds: int, global_limit: int, tenant_limit: int
    ) -> tuple[Job, BulkItem, BulkBatch] | None:
        session = self._require_session()
        quota = await self.quota("global:workers")
        timestamp = now()
        due = or_(
            and_(Job.status == "queued", Job.available_at <= timestamp),
            and_(Job.status == "running", Job.lease_until < timestamp),
        )
        pending = (
            select(Job.id, Job.available_at, Job.created_at)
            .join(BulkItem, BulkItem.job_id == Job.id)
            .join(BulkBatch, BulkBatch.id == BulkItem.batch_id)
            .where(BulkBatch.cancelled.is_(False), BulkItem.status.in_(["queued", "running"]))
        )
        async for identifier, tenant in self.worker_candidates(
            pending, "knowledge.bulk.intake", timestamp, quota.last_intake_tenant, global_limit, tenant_limit
        ):
            target = await session.scalar(select(BulkItem).where(BulkItem.job_id == identifier))
            if target is None:
                continue
            batch = await session.scalar(
                select(BulkBatch)
                .where(BulkBatch.id == target.batch_id)
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            )
            if batch is None or batch.cancelled:
                continue
            item = await session.scalar(
                select(BulkItem)
                .where(BulkItem.id == target.id)
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            )
            if item is None or item.status not in {"queued", "running"}:
                continue
            job = await session.scalar(
                select(Job)
                .where(Job.id == identifier, due)
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            )
            if job is None:
                continue
            owned = await session.scalar(
                select(func.count())
                .select_from(Job)
                .where(
                    Job.kind.in_(["knowledge.bulk.intake", "knowledge.bulk.query"]),
                    Job.tenant_id == job.tenant_id,
                    Job.status == "running",
                    Job.lease_until > timestamp,
                )
            )
            if int(owned or 0) >= tenant_limit:
                continue
            if job.attempts >= job.max_attempts:
                job.status = "failed"
                job.lease_until = None
                job.worker_id = None
                item.status = "reconciling"
                item.error_code = "BULK_RECOVERY_REQUIRED"
                batch.revision += 1
                continue
            quota.last_intake_tenant = tenant
            job.status = "running"
            job.worker_id = worker
            job.attempts += 1
            job.lease_until = timestamp + timedelta(seconds=lease_seconds)
            job.updated_at = timestamp
            item.status = "running"
            batch.revision += 1
            await session.flush()
            return job, item, batch
        return None

    async def job(self, identifier: str) -> Job | None:
        return await self._require_session().scalar(
            select(Job)
            .where(Job.id == identifier, Job.kind == "knowledge.bulk.intake")
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def claimed(self, item_id: str, worker: str, attempt: int) -> tuple[Job, BulkItem, BulkBatch]:
        item = await self._require_session().scalar(select(BulkItem).where(BulkItem.id == item_id))
        batch = (
            await self._require_session().scalar(select(BulkBatch).where(BulkBatch.id == item.batch_id))
            if item
            else None
        )
        if batch is None:
            raise ConflictException("Bulk worker lost its claimed item", code="BULK_LEASE_LOST")
        return await self.fenced(batch.tenant_id, item_id, worker, attempt)

    async def fenced(
        self, tenant: str, item_id: str, worker: str, attempt: int
    ) -> tuple[Job, BulkItem, BulkBatch]:
        session = self._require_session()
        target = await session.scalar(
            select(BulkItem)
            .join(BulkBatch, BulkBatch.id == BulkItem.batch_id)
            .where(BulkItem.id == item_id, BulkBatch.tenant_id == tenant)
        )
        batch = (
            await session.scalar(
                select(BulkBatch)
                .where(BulkBatch.id == target.batch_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if target
            else None
        )
        item = (
            await session.scalar(
                select(BulkItem)
                .where(BulkItem.id == item_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if target
            else None
        )
        job = (
            await session.scalar(
                select(Job)
                .where(Job.id == item.job_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if item
            else None
        )
        if (
            batch is None
            or item is None
            or job is None
            or batch.cancelled
            or item.status != "running"
            or job.kind != "knowledge.bulk.intake"
            or job.status != "running"
            or job.worker_id != worker
            or job.attempts != attempt
            or job.lease_until is None
            or job.lease_until <= now()
        ):
            raise ConflictException("Bulk worker lost the exact live attempt", code="BULK_LEASE_LOST")
        return job, item, batch
