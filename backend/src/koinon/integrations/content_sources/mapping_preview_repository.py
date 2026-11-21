# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Read the bounded preview namespace and compare publications inside the caller's tenant transaction."""

from pyfly.container import repository
from pyfly.kernel import ConflictException
from sqlalchemy import select

from koinon.catalog.entities import CatalogEntry
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.import_entities import SourceImportAttempt
from koinon.integrations.content_sources.mapping_entities import SourceObject
from koinon.integrations.content_sources.mapping_preview_port import (
    MappingPreviewRecords,
    PreviewNamespace,
    PreviewOrigin,
    PreviewSibling,
)
from koinon.integrations.content_sources.publication_baselines import SourcePublicationBaselines
from koinon.integrations.content_sources.sync_entities import SourceFolderBinding, SourceImportedAsset
from koinon.knowledge.bulk.repositories import BulkRepository


@repository(name="content_sources.mapping_preview_records")
class SqlMappingPreviewRecords(MappingPreviewRecords):
    def __init__(self, records: BulkRepository):
        self.records = records

    async def namespace(
        self,
        tenant: str,
        mapping_id: str | None,
        destination_parent: str,
        item_ids: set[str],
        folder_ids: set[str],
    ) -> PreviewNamespace:
        session = self.records._require_session()
        folders, origins, sources = {}, {}, {}
        if mapping_id is not None:
            folders = {
                row.remote_folder_id: row.local_folder_id
                for row in (
                    await session.scalars(
                        select(SourceFolderBinding).where(
                            SourceFolderBinding.tenant_id == tenant,
                            SourceFolderBinding.mapping_id == mapping_id,
                            SourceFolderBinding.remote_folder_id.in_(folder_ids),
                        )
                    )
                ).all()
            }
            origins = {
                row.item_id: PreviewOrigin(
                    row.id,
                    row.published_local_revision,
                    row.published_native_version_id,
                    row.published_sha256,
                )
                for row in (
                    await session.scalars(
                        select(SourceObject).where(
                            SourceObject.tenant_id == tenant,
                            SourceObject.mapping_id == mapping_id,
                            SourceObject.item_id.in_(item_ids),
                        )
                    )
                ).all()
            }
            sources = dict(
                (
                    await session.execute(
                        select(SourceImportAttempt.object_id, SourceImportedAsset.source_id)
                        .join(
                            SourceImportedAsset,
                            SourceImportedAsset.initial_attempt_id == SourceImportAttempt.id,
                        )
                        .where(
                            SourceImportAttempt.tenant_id == tenant,
                            SourceImportedAsset.tenant_id == tenant,
                            SourceImportAttempt.mapping_id == mapping_id,
                            SourceImportAttempt.object_id.in_([origin.id for origin in origins.values()]),
                        )
                    )
                ).all()
            )
        parents = {destination_parent, *folders.values()}
        siblings = (
            await session.execute(
                select(
                    CatalogEntry.id,
                    CatalogEntry.parent_id,
                    CatalogEntry.name,
                    CatalogEntry.mutation_revision,
                )
                .where(CatalogEntry.tenant_id == tenant, CatalogEntry.parent_id.in_(parents))
                .limit(100001)
            )
        ).all()
        if len(siblings) > 100000:
            raise SourceError("size_exceeded")
        return PreviewNamespace(
            folders, origins, sources, tuple(PreviewSibling(*sibling) for sibling in siblings)
        )

    async def current_domain(
        self,
        tenant: str,
        mapping_id: str,
        destination: tuple[str, str],
        origin: PreviewOrigin,
    ) -> str:
        header = await SourcePublicationBaselines(self.records._require_session()).current_origin(
            tenant, mapping_id, destination, origin
        )
        if header.acknowledgement_json is None:
            raise ConflictException("Current publication is unavailable.", code="SOURCE_LOCAL_CONFLICT")
        return header.acknowledgement_json["native_receipt"]["domain"]
