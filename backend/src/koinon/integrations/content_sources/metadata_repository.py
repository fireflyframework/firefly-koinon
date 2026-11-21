# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Publish a scoped provider structure change in the same transaction as its catalog writes."""

import json
from contextlib import asynccontextmanager, nullcontext
from datetime import UTC, datetime

from pyfly.container import repository
from sqlalchemy import select

from koinon.catalog.entities import CatalogEntry
from koinon.catalog.hierarchy_service import CatalogHierarchyService
from koinon.integrations.content_sources.adoption_work import (
    AdoptionWork,
    FolderAdoptionVerifier,
    consume_verified_effect,
)
from koinon.integrations.content_sources.file_intake_port import changed
from koinon.integrations.content_sources.file_processing import FileProcessingChoice
from koinon.integrations.content_sources.file_processing_repository import SourceFileProcessingRepository
from koinon.integrations.content_sources.mapping_preview import available_extensions, import_choice
from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.mapping_v2_dtos import (
    AcceptedFolderMappingPolicy,
    current_folder_processing,
    parse_mapping_policy,
)
from koinon.integrations.content_sources.metadata_publication import (
    CatalogPlacement,
    MetadataOutcome,
    MetadataPublications,
    ObservedOriginal,
    plan_structure_writes,
)
from koinon.integrations.content_sources.source_publication import (
    SourcePublicationWriter,
    SourceWriteOperation,
    observed_item,
)
from koinon.integrations.content_sources.structure_publication_repository import SourceStructurePublications
from koinon.integrations.content_sources.sync_entities import (
    SourceMappingPolicy,
    SourceSyncObservation,
    SourceSyncWork,
)
from koinon.security.authority import primary_authority


class AdoptedOriginal(ObservedOriginal):
    """The original belongs to the earlier accepted folder generation."""


@repository(name="content_sources.metadata_publication_records")
class SqlMetadataPublications(MetadataPublications):
    def __init__(
        self,
        writer: SourcePublicationWriter,
        mappings: SourceMappings,
        adoption: FolderAdoptionVerifier | None = None,
    ):
        self.writer, self.mappings, self.adoption = writer, mappings, adoption

    @asynccontextmanager
    async def _unit(self, admission, execution, catalog_ids=()):
        async with (
            self.writer.prepare(admission, execution=execution),
            primary_authority(read_only=False, fresh=True),
        ):
            if catalog_ids:
                # Acquire the tenant and ordered catalog rows before the observation and work locks.
                await self.writer.authority.source_destination(admission)
                await self.writer.authority.records.catalog_locks(admission.tenant_id, catalog_ids)
            async with self.writer.fence(admission):
                yield self.writer.intake._require_session()

    async def _capture(self, session, admission):
        pin = admission.items[0]
        mapping, origins, run = await self.writer.intake._fence(admission)
        origin = origins[pin.object_id]
        work = await session.get(SourceSyncWork, pin.work_id, with_for_update=True, populate_existing=True)
        observation = await session.get(SourceSyncObservation, pin.observation_id)
        item = observed_item(observation.event_json)
        if (
            work is None
            or (work.tenant_id, work.mapping_id, work.object_id, work.generation, work.remote_version)
            != (admission.tenant_id, admission.mapping_id, pin.object_id, pin.generation, pin.remote_version)
            or work.status != "admitted"
            or work.error_code != "SOURCE_METADATA_PENDING"
            or origin.state != "imported"
            or item.kind != "file"
            or item.can_download is False
            or origin.remote_version != item.version
            or item.item_id != origin.item_id
            or not origin.published_local_revision
        ):
            raise changed()
        resolved = await SourceStructurePublications(session).resolve(
            admission.tenant_id, admission.mapping_id, pin.object_id, origin.published_local_revision
        )
        if resolved is None or not (
            (resolved.content_attempt_id == work.attempt_id and resolved.generation == origin.generation)
            or (
                mapping.schema_version == 2
                and work.attempt_id is None
                and work.processing_resolution_id
                and resolved.generation < origin.generation
            )
        ):
            raise changed()
        receipt = json.loads(resolved.native_receipt_json)
        policy = await session.get(SourceMappingPolicy, run.policy_id)
        request = parse_mapping_policy(policy.policy_json["request"])
        if isinstance(request, AcceptedFolderMappingPolicy):
            choice = import_choice(item, request, current_folder_processing(self.mappings.processing))
            if not isinstance(choice, FileProcessingChoice):
                raise changed()
            await SourceFileProcessingRepository(session).require(work, policy, run, choice)
            mode = choice.mode
        else:
            choice = import_choice(item, request, available_extensions(request.mode))
            mode = request.mode
        if (
            choice.reason is not None
            or mode is None
            or {"document": "canon", "dataset": "structured"}.get(mode) != receipt["domain"]
            or origin.published_sha256 != receipt["sha256"]
            or receipt["size_bytes"] <= 0
        ):
            raise changed()
        original_type = AdoptedOriginal if work.attempt_id is None else ObservedOriginal
        return original_type(
            mapping.connection_id,
            item,
            choice.filename,
            choice.export_mime,
            receipt["size_bytes"],
            receipt["sha256"],
            resolved.effective_revision,
            (resolved.source_id, resolved.asset_id),
        ), resolved

    async def capture(self, admission, execution) -> ObservedOriginal:
        async with self._unit(admission, execution) as session:
            original, _ = await self._capture(session, admission)
            return original

    async def publish(self, admission, execution, original) -> MetadataOutcome:
        if isinstance(original, AdoptedOriginal) and (
            self.adoption is None
            or await self.adoption.verify_work(AdoptionWork.from_execution(admission, execution))
            != "metadata"
        ):
            raise changed()
        async with self._unit(admission, execution, original.catalog_ids) as session:
            current, resolved = await self._capture(session, admission)
            if current != original:
                raise changed()
            work = await session.get(SourceSyncWork, admission.items[0].work_id)
            if work is not None and work.attempt_id is None and work.processing_resolution_id:
                await consume_verified_effect(
                    session,
                    AdoptionWork.from_execution(admission, execution),
                    "metadata",
                    original.sha256,
                    original.size,
                )
            rows = (
                await session.execute(
                    select(
                        CatalogEntry.id,
                        CatalogEntry.name,
                        CatalogEntry.parent_id,
                        CatalogEntry.mutation_revision,
                    ).where(
                        CatalogEntry.tenant_id == admission.tenant_id,
                        CatalogEntry.workspace_id == admission.destination[0],
                        CatalogEntry.project_id == admission.destination[1],
                        CatalogEntry.id.in_(original.catalog_ids),
                    )
                )
            ).all()
            by_id = {row.id: CatalogPlacement(*row) for row in rows}
            revisions = {
                pin["catalog_id"]: pin["mutation_revision"]
                for pin in json.loads(resolved.effective_vector_json)
                if pin["role"] in {"source", "asset"}
            }
            if len(by_id) != 2 or revisions.keys() != by_id.keys():
                raise changed()
            if any(by_id[key].mutation_revision < before for key, before in revisions.items()):
                raise changed()
            if any(by_id[key].mutation_revision > before for key, before in revisions.items()):
                work = await session.get(SourceSyncWork, admission.items[0].work_id)
                work.status, work.error_code = "conflict", "SOURCE_LOCAL_CONFLICT"
                work.updated_at = datetime.now(UTC)
                return "conflict"
            parent = admission.destination[2]
            catalog = self.writer.authority.catalog
            plans = plan_structure_writes(
                by_id[resolved.source_id], by_id[resolved.asset_id], parent, original.filename
            )
            commands = tuple(plan.command for plan in plans)
            writes = tuple(
                SourceWriteOperation(
                    "move" if plan.command.action == "move" else "update",
                    plan.command.catalog_id,
                    plan.parent_id,
                    plan.command.command()["fields"],
                    plan.mutation_revision,
                )
                for plan in plans
            )
            repository = SourceStructurePublications(session)
            pin = admission.items[0]
            proof = await repository.begin(
                run_id=execution.run_id,
                work_id=pin.work_id,
                observation_id=pin.observation_id,
                worker_id=execution.worker_id,
                job_attempt=execution.attempt,
                operations=commands,
            )
            async with self.writer.open(admission, writes) if writes else nullcontext() as permit:
                for write in writes:
                    args = (admission.owner, admission.tenant_id, write.target)
                    if write.action == "move":
                        await CatalogHierarchyService(catalog).move(
                            *args,
                            parent_id=parent,
                            expected_parent_id=write.parent,
                            _source_parent_id=write.parent,
                            _source_write=permit,
                        )
                    else:
                        await catalog.update(
                            *args, write.changes, _source_parent_id=write.parent, _source_write=permit
                        )
            if await repository.finalize(proof.proof_id) != proof:
                raise changed()
            return "acknowledged"
