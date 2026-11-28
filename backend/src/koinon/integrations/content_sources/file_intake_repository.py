# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Capture the admitted item and reviewed processor under one fresh primary write fence."""

from pyfly.container import Provider, repository
from pyfly.kernel import ServiceUnavailableException
from sqlalchemy import select

from koinon.integrations.content_sources.dtos import Account, SourceScope
from koinon.integrations.content_sources.file_intake_port import FileCapture, FileIntakeRecords, changed
from koinon.integrations.content_sources.file_processing import FileProcessingChoice
from koinon.integrations.content_sources.file_processing_repository import SourceFileProcessingRepository
from koinon.integrations.content_sources.import_entities import SourceImportAttempt
from koinon.integrations.content_sources.mapping_entities import SourceMapping, SourceObject
from koinon.integrations.content_sources.mapping_preview import available_extensions, import_choice
from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.mapping_v2_dtos import (
    AcceptedFolderMappingPolicy,
    current_folder_processing,
    parse_mapping_policy,
)
from koinon.integrations.content_sources.source_publication import SourcePublicationWriter, observed_item
from koinon.integrations.content_sources.sync_entities import (
    SourceMappingPolicy,
    SourceSyncObservation,
    SourceSyncRun,
    SourceSyncWork,
)
from koinon.integrations.content_sources.sync_runs import SourceRunLease
from koinon.knowledge.bulk.ports import SourceIntakeAdmission
from koinon.knowledge.bulk.service import FileBatches
from koinon.security.authority import primary_authority


@repository(name="content_sources.file_intake_records")
class SqlFileIntakeRecords(FileIntakeRecords):
    def __init__(
        self,
        writer: SourcePublicationWriter,
        mappings: SourceMappings,
        files: Provider[FileBatches | None] | None = None,
    ):
        self.writer, self.mappings, self.files = writer, mappings, files

    async def capture(self, admission: SourceIntakeAdmission, execution: SourceRunLease) -> FileCapture:
        if len(admission.items) != 1:
            raise changed()
        async with (
            self.writer.prepare(admission, execution=execution),
            primary_authority(read_only=False, fresh=True),
            self.writer.fence(admission),
        ):
            session = self.writer.intake._require_session()
            pin = admission.items[0]
            mapping = await session.get(SourceMapping, admission.mapping_id)
            run = await session.get(SourceSyncRun, admission.run_id)
            policy = await session.get(SourceMappingPolicy, run.policy_id)
            observation = await session.get(SourceSyncObservation, pin.observation_id)
            work = await session.get(SourceSyncWork, pin.work_id)
            origin = await session.get(SourceObject, pin.object_id)
            item = observed_item(observation.event_json)
            request = parse_mapping_policy(policy.policy_json["request"])
            folder = isinstance(request, AcceptedFolderMappingPolicy)
            choice = import_choice(
                item,
                request,
                current_folder_processing(self.mappings.processing)
                if folder
                else available_extensions(request.mode),
            )
            if folder:
                await SourceFileProcessingRepository(session).require(work, policy, run, choice)
            expected_scope = SourceScope(
                Account(mapping.provider, mapping.external_subject, mapping.external_tenant), mapping.drive_id
            )
            prior = await session.scalar(
                select(SourceImportAttempt.id)
                .where(
                    SourceImportAttempt.tenant_id == admission.tenant_id,
                    SourceImportAttempt.object_id == pin.object_id,
                )
                .limit(1)
            )
            if (
                item.kind != "file"
                or item.version is None
                or item.scope != expected_scope
                or item.item_id != origin.item_id
                or choice.reason is not None
                or work.status != "admitted"
                or work.attempt_id is not None
                or prior is not None
            ):
                raise changed()
            if isinstance(request, AcceptedFolderMappingPolicy):
                if not isinstance(choice, FileProcessingChoice) or choice.mode is None:
                    raise changed()
                mode = choice.mode
            else:
                mode = request.mode
            files = self.files.get() if self.files is not None else None
            if files is not None:
                await files.check_source_batch_slot(admission)
            return FileCapture(mapping.connection_id, item, mode, choice.filename, choice.export_mime)

    async def batch_item(
        self, admission: SourceIntakeAdmission, execution: SourceRunLease, batch_id: str
    ) -> tuple[str, int, str | None]:
        files = self.files.get() if self.files is not None else None
        if files is None:
            raise ServiceUnavailableException(
                "Source file intake is unavailable", code="SOURCE_INTAKE_REQUIRED"
            )
        async with (
            self.writer.prepare(admission, execution=execution),
            primary_authority(read_only=False, fresh=True),
            self.writer.fence(admission),
        ):
            batch = await files._scope(
                admission.owner, admission.tenant_id, batch_id, write=True, _source_admission=admission
            )
            items = await files.records.all_items(batch_id)
            if len(items) != 1:
                raise changed()
            item = await files._item_for_write(
                admission.owner, admission.tenant_id, batch, items[0].id, _source_admission=admission
            )
            return item.id, batch.revision, item.job_id
