# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Short database fences; external observations must precede entry to this unit."""

from datetime import UTC, datetime
from typing import Literal

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import and_, func, or_, select, true

from koinon.catalog.entities import CatalogEntry
from koinon.integrations.content_sources.dtos import Account
from koinon.integrations.content_sources.entities import PersonalSourceConnection
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.import_entities import SourceImportAttempt
from koinon.integrations.content_sources.mapping_dtos import MappingCandidate
from koinon.integrations.content_sources.mapping_entities import SourceMapping, SourceObject
from koinon.integrations.content_sources.sync_entities import (
    SourceImportedVersion,
    SourceSyncCompletionEvidence,
    SourceSyncWork,
)
from koinon.knowledge.bulk.entities import BulkItem

ObservationState = Literal["pending", "deleted", "removed", "excluded"]


@repository(name="content_sources.mapping_repository")
class SourceMappingRepository(Repository[SourceMapping, str]):
    async def run_item_states(self, tenant: str, mapping_id: str, run_id: str, identifiers: tuple[str, ...]):
        """Resolve the producer referenced by the work or by this run's verified adoption."""
        adoption = SourceSyncCompletionEvidence
        return (
            await self._require_session().execute(
                select(
                    SourceSyncWork,
                    SourceObject.generation,
                    SourceObject.remote_version,
                    SourceObject.state,
                    SourceObject.published_native_version_id,
                    SourceObject.published_sha256,
                    SourceImportAttempt.id.label("producer_attempt_id"),
                    SourceImportAttempt.source_id,
                    SourceImportAttempt.asset_id,
                    SourceImportAttempt.sha256,
                    SourceImportedVersion.native_version_id,
                    BulkItem.status,
                    CatalogEntry.status,
                    BulkItem.error_code,
                )
                .join(SourceObject, SourceObject.id == SourceSyncWork.object_id)
                .outerjoin(
                    adoption,
                    and_(
                        adoption.run_id == run_id,
                        adoption.work_id == SourceSyncWork.id,
                        adoption.publication_adoption_id == SourceSyncWork.id,
                        adoption.tenant_id == SourceSyncWork.tenant_id,
                        adoption.mapping_id == SourceSyncWork.mapping_id,
                        adoption.object_id == SourceSyncWork.object_id,
                        adoption.generation == SourceSyncWork.generation,
                        adoption.processing_resolution_id == SourceSyncWork.processing_resolution_id,
                    ),
                )
                .outerjoin(
                    SourceImportAttempt,
                    SourceImportAttempt.id == func.coalesce(SourceSyncWork.attempt_id, adoption.attempt_id),
                )
                .outerjoin(SourceImportedVersion, SourceImportedVersion.attempt_id == SourceImportAttempt.id)
                .outerjoin(BulkItem, BulkItem.id == SourceImportAttempt.intake_item_id)
                .outerjoin(CatalogEntry, CatalogEntry.id == SourceImportAttempt.asset_id)
                .where(
                    SourceSyncWork.tenant_id == tenant,
                    SourceSyncWork.mapping_id == mapping_id,
                    SourceSyncWork.id.in_(identifiers),
                )
                .order_by(SourceSyncWork.id)
            )
        ).all()

    async def file_publications(self, tenant: str, actor: str, mapping_id: str, work_ids: tuple[str, ...]):
        """Read acknowledged publications for a bounded page of provider-authorized files."""
        from koinon.integrations.content_sources.mapping_v2_dtos import FolderFilePublication

        if not work_ids:
            return {}
        session = self._require_session()
        if session.get_bind().dialect.name != "postgresql":
            return {}
        publication = (
            func.public.koinon_folder_publication_status(
                SourceSyncWork.tenant_id, SourceSyncWork.mapping_id, SourceSyncWork.object_id, actor
            )
            .table_valued("remote_version", "published_at", "searchable")
            .lateral()
        )
        rows = await session.execute(
            select(
                SourceSyncWork.id,
                publication.c.remote_version,
                publication.c.published_at,
                publication.c.searchable,
            )
            .select_from(SourceSyncWork)
            .join(publication, true())
            .where(
                SourceSyncWork.tenant_id == tenant,
                SourceSyncWork.mapping_id == mapping_id,
                SourceSyncWork.id.in_(work_ids),
            )
        )
        return {
            row.id: FolderFilePublication(
                remote_version=row.remote_version, published_at=row.published_at, searchable=row.searchable
            )
            for row in rows
        }

    async def has_folder_policy(self, tenant: str, owner: str) -> bool:
        """Check the authorized owner population before any legacy page is selected."""
        return (
            await self._require_session().scalar(
                select(SourceMapping.id)
                .where(
                    SourceMapping.tenant_id == tenant,
                    SourceMapping.owner == owner,
                    SourceMapping.schema_version == 2,
                )
                .limit(1)
            )
            is not None
        )

    async def review_candidates(
        self, tenant: str, account: Account, drive_id: str, *, at: datetime
    ) -> tuple[MappingCandidate, ...]:
        # Callers hold canonical tenant authority while admitting or revalidating this inventory.
        statement = (
            select(SourceMapping)
            .where(
                SourceMapping.tenant_id == tenant,
                SourceMapping.provider == account.provider,
                SourceMapping.external_subject == account.subject,
                SourceMapping.external_tenant == account.tenant_id,
                SourceMapping.drive_id == drive_id,
                SourceMapping.status != "retired",
                or_(
                    SourceMapping.status != "reviewed",
                    SourceMapping.reviewed_expires_at.is_(None),
                    SourceMapping.reviewed_expires_at > at,
                ),
            )
            .order_by(SourceMapping.id)
            .limit(100)
            .execution_options(populate_existing=True)
        )
        rows = list((await self._require_session().scalars(statement)).all())
        # Leave one slot for the proposed root. Never silently truncate overlap candidates.
        if len(rows) >= 100:
            raise SourceError("size_exceeded")
        candidates = []
        for row in rows:
            recursive = row.request_json.get("recursive")
            if not isinstance(recursive, bool):
                raise SourceError("scope_mismatch")
            candidates.append(
                MappingCandidate(row.id, row.revision, row.root_id, row.request_sha256, recursive, row.status)
            )
        return tuple(candidates)

    async def owned(self, tenant: str, owner: str, identifier: str) -> SourceMapping | None:
        return await self._require_session().scalar(
            select(SourceMapping).where(
                SourceMapping.id == identifier,
                SourceMapping.tenant_id == tenant,
                SourceMapping.owner == owner,
            )
        )

    async def lock_active(
        self, tenant: str, identifier: str, revision: int, connection_revision: int
    ) -> SourceMapping | None:
        session = self._require_session()
        # Connection first: disconnect/rotation cannot commit between this check and the object fence.
        connection = await session.scalar(
            select(PersonalSourceConnection)
            .join(SourceMapping, SourceMapping.connection_id == PersonalSourceConnection.id)
            .where(
                SourceMapping.id == identifier,
                SourceMapping.tenant_id == tenant,
                PersonalSourceConnection.tenant_id == tenant,
                PersonalSourceConnection.owner == SourceMapping.owner,
            )
            .with_for_update(of=PersonalSourceConnection)
            .execution_options(populate_existing=True)
        )
        if connection is None:
            return None
        mapping = await session.scalar(
            select(SourceMapping)
            .where(SourceMapping.id == identifier, SourceMapping.tenant_id == tenant)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            mapping is None
            or mapping.status != "active"
            or mapping.revision != revision
            or connection.tenant_id != tenant
            or connection.owner != mapping.owner
            or connection.id != mapping.connection_id
            or connection.provider != mapping.provider
            or connection.external_subject != mapping.external_subject
            or connection.external_tenant != mapping.external_tenant
            or connection.issuer != mapping.issuer
            or connection.config_fingerprint != mapping.config_fingerprint
            or connection.status != "connected"
            or connection.secret_ciphertext is None
            or connection.refresh_operation is not None
            or connection.revision != connection_revision
        ):
            return None
        return mapping

    async def observe(
        self,
        tenant: str,
        mapping_id: str,
        mapping_revision: int,
        object_id: str,
        generation: int,
        *,
        connection_revision: int,
        version: str | None,
        state: ObservationState,
    ) -> bool:
        if state not in {"pending", "deleted", "removed", "excluded"}:
            raise ValueError("Invalid source observation state")
        if state == "pending" and not version:
            raise ValueError("A pending source observation requires a remote version")
        if await self.lock_active(tenant, mapping_id, mapping_revision, connection_revision) is None:
            return False
        session = self._require_session()
        item = await session.scalar(
            select(SourceObject)
            .where(
                SourceObject.id == object_id,
                SourceObject.tenant_id == tenant,
                SourceObject.mapping_id == mapping_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if item is None or item.generation != generation or item.state == "excluded":
            return False
        if (
            item.remote_version == version
            and (item.state == state or (state == "pending" and item.state in {"imported", "failed"}))
            and item.mapping_revision == mapping_revision
        ):
            return True
        if item.generation >= 2147483647:
            return False
        item.generation += 1
        item.mapping_revision = mapping_revision
        item.remote_version = version
        item.state = state
        item.updated_at = datetime.now(UTC)
        await session.flush()
        return True
