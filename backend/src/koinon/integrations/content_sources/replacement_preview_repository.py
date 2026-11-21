# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Read the current replacement preview baseline in a fresh primary transaction."""

from pyfly.container import service
from pyfly.kernel import ConflictException
from sqlalchemy import select, text

from koinon.integrations.content_sources.dtos import Account, SourceScope
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.import_entities import SourceImportAttempt
from koinon.integrations.content_sources.mapping_dtos import MappingReviewInput
from koinon.integrations.content_sources.mapping_entities import SourceObject
from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.mapping_v2_dtos import (
    AcceptedFolderMappingPolicy,
    current_folder_processing,
    parse_mapping_policy,
    require_mapping_processing,
)
from koinon.integrations.content_sources.processing_presentation import SourceProcessing
from koinon.integrations.content_sources.publication_baselines import SourcePublicationBaselines
from koinon.integrations.content_sources.publication_entities import SourcePublicationBaseline
from koinon.integrations.content_sources.read_authority import source_authority
from koinon.integrations.content_sources.replacement_datasets import dataset_baseline
from koinon.integrations.content_sources.replacement_operations import changed
from koinon.integrations.content_sources.replacement_preview_port import ReplacementPreviewCapture
from koinon.integrations.content_sources.sync_dtos import (
    SourcePreviousMember,
)
from koinon.integrations.content_sources.sync_entities import (
    SourceSyncRun,
)
from koinon.security.authority import primary_authority


@service(name="content_sources.replacement_preview_records")
class SqlReplacementPreviewRecords:
    def __init__(self, mappings: SourceMappings, processing: SourceProcessing):
        self.mappings, self.processing = mappings, processing

    async def capture(self, actor, tenant, mapping_id, object_id, request):
        """Capture immutable read evidence; no reservation or publication capability is created."""
        await self.mappings.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(read_only=False, fresh=True):
            mapping, _, policy = await self.mappings._scope(
                actor, tenant, mapping_id, write=True, check_api=False
            )
            selected = parse_mapping_policy(policy.policy_json["request"])
            require_mapping_processing(
                selected, self.processing, policy.policy_json.get("processing_revision")
            )
            if (
                mapping.revision != request.expected_revision
                or mapping.status == "retired"
                or isinstance(selected, MappingReviewInput)
                and selected.mode != "dataset"
            ):
                raise changed()
            session = self.mappings.controls._require_session()
            origin = await session.scalar(
                select(SourceObject)
                .where(
                    SourceObject.id == object_id,
                    SourceObject.mapping_id == mapping_id,
                    SourceObject.tenant_id == tenant,
                )
                .execution_options(populate_existing=True)
            )
            if origin is None:
                raise SourceError("access_denied")
            if origin.remote_kind != "file" or origin.remote_version != request.remote_version:
                raise changed()
            previous = await SourcePublicationBaselines(session).current_origin(
                tenant,
                mapping_id,
                (mapping.workspace_id, mapping.project_id),
                origin,
            )
            if (
                previous.acknowledgement_json is None
                or previous.acknowledgement_json["native_receipt"]["domain"] != "structured"
            ):
                raise changed()
            pending = await session.scalar(
                select(SourceImportAttempt.id)
                .outerjoin(
                    SourcePublicationBaseline,
                    SourcePublicationBaseline.attempt_id == SourceImportAttempt.id,
                )
                .where(
                    SourceImportAttempt.tenant_id == tenant,
                    SourceImportAttempt.mapping_id == mapping_id,
                    SourceImportAttempt.object_id == object_id,
                    SourceImportAttempt.id != previous.attempt_id,
                    SourcePublicationBaseline.acknowledgement_sha256.is_(None),
                )
                .limit(1)
            )
            if pending is not None:
                raise ConflictException(
                    "The previous native result must be reconciled before preview.",
                    code="SOURCE_NATIVE_OUTCOME_UNRESOLVED",
                )
            if previous.descriptor_json is None:
                raise changed()
            previous_run = await session.get(SourceSyncRun, previous.descriptor_json["observation"]["run_id"])
            if previous_run is None or (previous_run.tenant_id, previous_run.mapping_id) != (
                tenant,
                mapping_id,
            ):
                raise changed()
            baseline = dataset_baseline(previous, previous_run.policy_id)
            baseline_digest = await session.scalar(
                text("SELECT public.koinon_json_sha256(CAST(:baseline AS jsonb))"),
                {"baseline": baseline.model_dump_json(by_alias=True)},
            )
            members = []
            for member in baseline.members:
                local = await self.mappings.authority.catalog.get(actor, tenant, member.catalog_table_id)
                if local.kind != "table" or local.parent_id != previous.asset_id or local.status != "ready":
                    raise changed()
                members.append(
                    SourcePreviousMember(
                        table_id=str(member.table_id),
                        catalog_table_id=member.catalog_table_id,
                        locator=member.member_key,
                        name=local.name,
                    )
                )
            connection = await self.mappings.connections.connections.owned(
                tenant, actor, mapping.connection_id
            )
            if (
                connection is None
                or connection.status != "connected"
                or connection.refresh_operation is not None
            ):
                raise SourceError("reconnect_required")
            authority, authority_digest = source_authority(connection)
            if authority_digest != policy.authority_sha256 or authority != policy.policy_json["authority"]:
                raise SourceError("authority_changed")
            return ReplacementPreviewCapture(
                identity=(
                    mapping.revision,
                    policy.id,
                    policy.policy_sha256,
                    origin.generation,
                    origin.remote_version,
                    origin.published_local_revision,
                    connection.revision,
                ),
                connection=mapping.connection_id,
                scope=SourceScope(
                    Account(mapping.provider, mapping.external_subject, mapping.external_tenant),
                    mapping.drive_id,
                ),
                item_id=origin.item_id,
                selected=selected,
                root_ancestry=tuple(policy.root_ancestry_json),
                authority_sha256=authority_digest,
                baseline_sha256=baseline_digest,
                previous_members=tuple(members),
                capabilities=current_folder_processing(self.processing)
                if isinstance(selected, AcceptedFolderMappingPolicy)
                else None,
            )
