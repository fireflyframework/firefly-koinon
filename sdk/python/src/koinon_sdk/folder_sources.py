# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Generated wire fields.

Source: backend/src/koinon/integrations/content_sources/mapping_v2_dtos.py
SHA256: f5671f1bd0c3f22bb4ee14a8e37adf4a255a14f576e268e5c6f2b91935989cdc

Source dependency: backend/src/koinon/integrations/content_sources/export_formats.py
SHA256: b00ca302de53dbb3d92421930c13dc055d3b8582b9554a1bd1f225fce55bbd71

Server authorization and semantic validation remain authoritative.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, RootModel

from koinon_sdk._base import InputModel, ResponseModel
from koinon_sdk.bulk import BulkDestination, Digest
from koinon_sdk.content_sources import SourceCapabilitiesOutput, SourceProcessingPresentation
from koinon_sdk.evidence import Identifier
from koinon_sdk.source_mapping import (
    ManualSchedule,
    MappingReviewInput,
    ReplacementResolutionInput,
    SourceSchedule,
)
from koinon_sdk.source_sync import (
    OperationInput,
    SourceControlReceipt,
    SourceDestinationPresentation,
    SourceExistingPolicyReviewInput,
    SourceMappingOperational,
    SourceMappingOutput,
    SourceMappingPresentation,
    SourcePreviewItem,
    SourceReviewRootPresentation,
    SourceRunItem,
)
from koinon_sdk.source_validation import SourceMappingValidationInput, SourceMappingValidationItem

ProcessingMode = Literal["document", "dataset"]
FileExtension = Annotated[
    str, Field(strict=True, min_length=2, max_length=128, pattern="^\\.[a-z0-9]+(?:\\.[a-z0-9]+)?$")
]


class FolderProcessingPolicyInput(InputModel):
    kind: Literal["by_file_type"]
    routing_revision: Digest
    included_formats: list[FileExtension] = Field(min_length=1, max_length=100)


class FolderMappingSelection(InputModel):
    schema_version: Literal[2]
    source_kind: Literal["folder"]
    connection_id: Identifier
    drive_id: str = Field(strict=True, min_length=1, max_length=1024)
    root_id: str = Field(strict=True, min_length=1, max_length=1024)
    destination: BulkDestination
    recursive: bool = Field(strict=True)
    removal_policy: Literal["retire", "pause_for_review"]
    hierarchy: Literal["preserve", "flatten"] = "preserve"
    excluded_ids: list[str] = Field(default_factory=list[str], max_length=1000)
    schedule: SourceSchedule = Field(default_factory=ManualSchedule)
    replacement_resolutions: list[ReplacementResolutionInput] = Field(
        default_factory=list[ReplacementResolutionInput], max_length=16
    )


class FolderMappingReviewInput(FolderMappingSelection):
    processing_policy: FolderProcessingPolicyInput


class FileProcessingRoute(InputModel):
    format: FileExtension
    mode: ProcessingMode
    processor_revision: Digest


class FileExportRoute(InputModel):
    source_mime: str = Field(strict=True, min_length=1, max_length=255)
    export_mime: str = Field(strict=True, min_length=1, max_length=255)
    format: FileExtension
    mode: ProcessingMode


class AcceptedFolderProcessingPolicy(FolderProcessingPolicyInput):
    available_formats: list[FileExtension] = Field(min_length=1, max_length=100)
    routes: list[FileProcessingRoute] = Field(min_length=1, max_length=100)
    exports: list[FileExportRoute] = Field(min_length=3, max_length=3)
    processor_revisions: dict[ProcessingMode, Digest] = Field(min_length=1, max_length=2)
    processing_revision: Digest


class AcceptedFolderMappingPolicy(FolderMappingSelection):
    processing_policy: AcceptedFolderProcessingPolicy


class FolderPolicyReviewInput(FolderMappingReviewInput, OperationInput):
    validation_id: UUID | None = None


class FolderPolicyOperationOutput(ResponseModel):
    schema_name: Literal["koinon.source-policy-operation.v2"] = Field(
        default="koinon.source-policy-operation.v2", alias="schema"
    )
    receipt_id: Identifier
    operation_id: str
    action: Literal["review", "apply"]
    mapping_id: Identifier
    policy_id: Identifier
    expected_policy_revision: int | None
    result_policy_revision: int
    review_digest: Digest
    review_expires_at: datetime
    disposition: Literal["reviewed", "accepted"]


class FolderPolicyReceipt(ResponseModel):
    kind: Literal["policy"] = "policy"
    receipt: FolderPolicyOperationOutput


FolderOperationReceipt = Annotated[FolderPolicyReceipt | SourceControlReceipt, Field(discriminator="kind")]


class FolderExistingPolicyReviewInput(FolderPolicyReviewInput):
    expected_revision: int = Field(strict=True, ge=1, le=2147483646)


class FolderMappingValidationInput(FolderMappingReviewInput):
    operation_id: UUID
    mapping_id: Identifier | None = None
    expected_revision: int | None = Field(default=None, strict=True, ge=1)


class VersionedMappingValidationInput(RootModel[FolderMappingValidationInput | SourceMappingValidationInput]):
    pass


class VersionedExistingPolicyReviewInput(
    RootModel[FolderExistingPolicyReviewInput | SourceExistingPolicyReviewInput]
):
    pass


class FolderProcessingCapabilities(ResponseModel):
    routing_revision: Digest
    routes: list[FileProcessingRoute]
    processing: list[SourceProcessingPresentation]
    exports: list[FileExportRoute]


class FolderCapabilitiesOutput(SourceCapabilitiesOutput):
    folder_processing: FolderProcessingCapabilities | None = None
    folder_creation_available: bool = False


class FolderPreviewItem(SourcePreviewItem):
    resolved_mode: ProcessingMode | None = None
    resolved_format: FileExtension | None = None
    processing_revision: Digest | None = None


class FolderValidationItem(SourceMappingValidationItem):
    resolved_mode: ProcessingMode | None = None
    resolved_format: FileExtension | None = None
    processing_revision: Digest | None = None


class FolderValidationItemPage(ResponseModel):
    validation_id: UUID
    revision: int
    items: list[FolderValidationItem]
    visible_count: int
    next_cursor: str | None
    total: int | None = None


class FolderReviewPage(ResponseModel):
    review_id: Identifier
    normalized_policy: AcceptedFolderMappingPolicy | MappingReviewInput
    next_occurrence_at: datetime | None
    validation_id: UUID | None = None
    root_kind: Literal["file", "folder"] = "folder"
    policy_revision: int
    review_digest: Digest
    expires_at: datetime
    items: list[FolderPreviewItem]
    next_cursor: str | None
    enumeration_complete: bool
    total: int | None
    observed_count: int | None
    known_bytes: int | None
    unknown_size_count: int | None
    can_apply: bool
    destination: SourceDestinationPresentation
    processing: list[SourceProcessingPresentation] | None = None
    processing_unavailable_reason: Literal["not_configured", "unavailable"] | None = None
    missing_processing_roles: list[Literal["documents.embedding", "structured.embedding"]] = Field(
        default_factory=list[Literal["documents.embedding", "structured.embedding"]], max_length=2
    )
    source_root: SourceReviewRootPresentation | None = None


class FolderMappingOutput(ResponseModel):
    schema_version: Literal[2] = 2
    id: Identifier
    revision: int
    policy_revision: int | None
    latest_review_revision: int
    control_revision: int | None
    connection_id: Identifier
    policy: AcceptedFolderMappingPolicy
    presentation: SourceMappingPresentation
    status: Literal["reviewed", "active", "paused", "reconnect_required", "retired"]
    next_run_at: datetime | None
    can_pause: bool
    can_resume: bool
    can_retire: bool
    can_sync: bool
    operational: SourceMappingOperational | None = None
    operational_unavailable_reason: Literal["access_denied", "reconnect_required", "unavailable"] | None = (
        None
    )


class LegacyMappingOutput(SourceMappingOutput):
    schema_version: Literal[1] = 1
    compatibility: Literal["legacy_file", "legacy_single_mode"]


VersionedMappingOutput = Annotated[
    FolderMappingOutput | LegacyMappingOutput, Field(discriminator="schema_version")
]


class MappingSummary(ResponseModel):
    id: Identifier
    status: Literal["reviewed", "active", "paused", "reconnect_required", "retired"]
    connection_id: Identifier
    policy_revision: int | None
    latest_review_revision: int
    control_revision: int | None
    next_run_at: datetime | None
    presentation: SourceMappingPresentation
    operational: SourceMappingOperational | None = None
    operational_unavailable_reason: Literal["access_denied", "reconnect_required", "unavailable"] | None = (
        None
    )


class FolderMappingSummary(MappingSummary):
    schema_version: Literal[2] = 2
    policy: AcceptedFolderMappingPolicy


class LegacyMappingSummary(MappingSummary):
    schema_version: Literal[1] = 1
    compatibility: Literal["legacy_file", "legacy_single_mode"]
    policy: MappingReviewInput


class FolderMappingPage(ResponseModel):
    items: list[Annotated[FolderMappingSummary | LegacyMappingSummary, Field(discriminator="schema_version")]]
    next_cursor: str | None


class FolderFilePublication(ResponseModel):
    remote_version: str = Field(min_length=1, max_length=2048)
    published_at: datetime
    searchable: bool


class FolderRunItem(SourceRunItem):
    last_publication: FolderFilePublication | None = None
    resolved_mode: ProcessingMode | None = None
    resolved_format: FileExtension | None = None
    processing_revision: Digest | None = None
    export_mime: str | None = None


class FolderRunItemPage(ResponseModel):
    items: list[FolderRunItem] = Field(max_length=100)
    next_cursor: str | None
