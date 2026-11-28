# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Separate folder-policy contracts; derived routes are never client input."""

import hashlib
import json
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    ConfigDict,
    Field,
    RootModel,
    SerializerFunctionWrapHandler,
    field_serializer,
    field_validator,
    model_serializer,
    model_validator,
)

from koinon.integrations.content_sources.api_dtos import (
    SourceCapabilitiesOutput,
    SourceProcessingPresentation,
)
from koinon.integrations.content_sources.export_formats import EXPORT_FORMATS, ProcessingMode
from koinon.integrations.content_sources.mapping_dtos import (
    ManualSchedule,
    MappingReviewInput,
    ReplacementResolutionInput,
    SourceSchedule,
)
from koinon.integrations.content_sources.mapping_validation_dtos import (
    SourceMappingValidationInput,
    SourceMappingValidationItem,
)
from koinon.integrations.content_sources.sync_dtos import (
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
from koinon.knowledge.bulk.dtos import BulkDestination, Digest, Identifier, Input, Output

FileExtension = Annotated[
    str, Field(strict=True, min_length=2, max_length=128, pattern=r"^\.[a-z0-9]+(?:\.[a-z0-9]+)?$")
]


class FolderProcessingPolicyInput(Input):
    kind: Literal["by_file_type"]
    routing_revision: Digest
    included_formats: list[FileExtension] = Field(min_length=1, max_length=100)

    @field_validator("included_formats")
    @classmethod
    def canonical_formats(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("Use unique lowercase file extensions")
        return sorted(value)


class FolderMappingSelection(Input):
    schema_version: Literal[2]
    source_kind: Literal["folder"]
    connection_id: Identifier
    drive_id: str = Field(strict=True, min_length=1, max_length=1024)
    root_id: str = Field(strict=True, min_length=1, max_length=1024)
    destination: BulkDestination
    recursive: bool = Field(strict=True)
    removal_policy: Literal["retire", "pause_for_review"]
    hierarchy: Literal["preserve", "flatten"] = "preserve"
    excluded_ids: list[str] = Field(default_factory=list, max_length=1000)
    schedule: SourceSchedule = Field(default_factory=ManualSchedule)
    replacement_resolutions: list[ReplacementResolutionInput] = Field(default_factory=list, max_length=16)

    @field_validator("schema_version", mode="before")
    @classmethod
    def exact_schema_version(cls, value: object) -> int:
        if type(value) is not int or value != 2:
            raise ValueError("Folder policy requires integer schema version 2")
        return value

    @field_validator("drive_id", "root_id")
    @classmethod
    def remote_identifier(cls, value: str) -> str:
        return MappingReviewInput.valid_remote_identifier(value)

    @field_validator("excluded_ids")
    @classmethod
    def exclusions(cls, value: list[str]) -> list[str]:
        return MappingReviewInput.valid_exclusions(value)

    @model_validator(mode="after")
    def bounded_replacements(self):
        identifiers = [value.object_id for value in self.replacement_resolutions]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("Replacement resolutions require unique dataset objects")
        encoded = json.dumps(
            [value.model_dump(mode="json") for value in self.replacement_resolutions],
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        if len(encoded.encode("utf-8")) > 256 * 1024:
            raise ValueError("Replacement resolutions exceed their bounded review size")
        return self


class FolderMappingReviewInput(FolderMappingSelection):
    processing_policy: FolderProcessingPolicyInput


class FileProcessingRoute(Input):
    format: FileExtension
    mode: ProcessingMode
    processor_revision: Digest


class FileExportRoute(Input):
    source_mime: str = Field(strict=True, min_length=1, max_length=255)
    export_mime: str = Field(strict=True, min_length=1, max_length=255)
    format: FileExtension
    mode: ProcessingMode


def fixed_export_routes() -> list[FileExportRoute]:
    return [
        FileExportRoute(
            source_mime=route.source_mime,
            export_mime=route.export_mime,
            format=route.extension,
            mode=route.mode,
        )
        for route in EXPORT_FORMATS
    ]


def folder_processing_digest(value: dict) -> str:
    payload = {key: item for key, item in value.items() if key != "processing_revision"}
    encoded = json.dumps(
        {"schema": "koinon.folder-processing.v1", "policy": payload},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class AcceptedFolderProcessingPolicy(FolderProcessingPolicyInput):
    available_formats: list[FileExtension] = Field(min_length=1, max_length=100)
    routes: list[FileProcessingRoute] = Field(min_length=1, max_length=100)
    exports: list[FileExportRoute] = Field(min_length=3, max_length=3)
    processor_revisions: dict[ProcessingMode, Digest] = Field(min_length=1, max_length=2)
    processing_revision: Digest

    @model_validator(mode="after")
    def consistent_resolution_contract(self):
        if self.available_formats != sorted(set(self.available_formats)):
            raise ValueError("Available formats must be unique and canonically sorted")
        if [route.format for route in self.routes] != self.included_formats:
            raise ValueError("Selected routes must exactly match included formats in canonical order")
        if not set(self.included_formats).issubset(self.available_formats):
            raise ValueError("Included formats must belong to the accepted available formats")
        revisions = {route.mode: route.processor_revision for route in self.routes}
        if revisions != self.processor_revisions or any(
            route.processor_revision != revisions[route.mode] for route in self.routes
        ):
            raise ValueError("Selected routes must match their exact processor revisions")
        if self.exports != fixed_export_routes():
            raise ValueError("Only the exact supported provider export routes are permitted")
        if self.processing_revision != folder_processing_digest(self.model_dump(mode="json")):
            raise ValueError("The processing revision must match the canonical accepted contract")
        return self


class AcceptedFolderMappingPolicy(FolderMappingSelection):
    processing_policy: AcceptedFolderProcessingPolicy


def parse_mapping_policy(value: dict) -> MappingReviewInput | AcceptedFolderMappingPolicy:
    """Read persisted policy semantics without inventing a legacy mode for a folder."""
    if value.get("schema_version") == 2:
        return AcceptedFolderMappingPolicy.model_validate(value)
    return MappingReviewInput.model_validate(value)


class FolderPolicyReviewInput(FolderMappingReviewInput, OperationInput):
    validation_id: UUID | None = None


class FolderPolicyOperationOutput(Output):
    model_config = ConfigDict(extra="forbid", frozen=True, serialize_by_alias=True)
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

    @model_serializer(mode="wrap")
    def wire_contract(self, handler: SerializerFunctionWrapHandler):
        # The application serializer supplies by_alias=False; the durable receipt
        # discriminant is part of this contract regardless of global naming options.
        value = handler(self)
        value.pop("schema_name", None)
        value["schema"] = self.schema_name
        return value


class FolderPolicyReceipt(Output):
    kind: Literal["policy"] = "policy"
    receipt: FolderPolicyOperationOutput

    @field_serializer("receipt")
    def wire_receipt(self, value: FolderPolicyOperationOutput):
        return value.model_dump(mode="json", by_alias=True)


FolderOperationReceipt = Annotated[FolderPolicyReceipt | SourceControlReceipt, Field(discriminator="kind")]


class FolderExistingPolicyReviewInput(FolderPolicyReviewInput):
    expected_revision: int = Field(strict=True, ge=1, le=2147483646)


class FolderMappingValidationInput(FolderMappingReviewInput):
    operation_id: UUID
    mapping_id: Identifier | None = None
    expected_revision: int | None = Field(default=None, strict=True, ge=1)

    @model_validator(mode="after")
    def mapping_revision_pair(self):
        if (self.mapping_id is None) != (self.expected_revision is None):
            raise ValueError("An existing mapping requires its expected revision")
        return self

    def selection(self) -> FolderMappingReviewInput:
        return FolderMappingReviewInput.model_validate(
            self.model_dump(exclude={"operation_id", "mapping_id", "expected_revision"})
        )


class VersionedMappingValidationInput(RootModel[FolderMappingValidationInput | SourceMappingValidationInput]):
    """Retain flat versioned JSON through the framework's model body resolver."""


class VersionedExistingPolicyReviewInput(
    RootModel[FolderExistingPolicyReviewInput | SourceExistingPolicyReviewInput]
):
    """Accept explicit folder policies and compatible legacy policy edits."""


class FolderProcessingCapabilities(Output):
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


class FolderValidationItemPage(Output):
    validation_id: UUID
    revision: int
    items: list[FolderValidationItem]
    visible_count: int
    next_cursor: str | None
    total: int | None = None


class FolderReviewPage(Output):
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
        default_factory=list, max_length=2
    )
    source_root: SourceReviewRootPresentation | None = None


class FolderMappingOutput(Output):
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


class MappingSummary(Output):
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


class FolderMappingPage(Output):
    items: list[Annotated[FolderMappingSummary | LegacyMappingSummary, Field(discriminator="schema_version")]]
    next_cursor: str | None


class FolderFilePublication(Output):
    remote_version: str = Field(min_length=1, max_length=2048)
    published_at: datetime
    searchable: bool


class FolderRunItem(SourceRunItem):
    last_publication: FolderFilePublication | None = None
    resolved_mode: ProcessingMode | None = None
    resolved_format: FileExtension | None = None
    processing_revision: Digest | None = None
    export_mime: str | None = None


class FolderRunItemPage(Output):
    items: list[FolderRunItem] = Field(max_length=100)
    next_cursor: str | None


def current_folder_processing(processing):
    from pyfly.kernel import ServiceUnavailableException

    from koinon.integrations.content_sources.file_processing import build_folder_processing_capabilities
    from koinon.knowledge.bulk.upload_formats import upload_formats

    summaries, reason = processing.summaries() if processing is not None else (None, "not_configured")
    if summaries is None or reason is not None:
        raise ServiceUnavailableException("Processing is unavailable.", code="SOURCE_PROCESSING_UNAVAILABLE")
    return build_folder_processing_capabilities(upload_formats(), summaries)


def normalize_mapping_policy(selected, processing):
    from koinon.integrations.content_sources.file_processing import accept_folder_processing_policy
    from koinon.jobs.errors import JobConflict

    if getattr(selected, "schema_version", 1) == 1:
        return selected
    current = current_folder_processing(processing)
    proposed = selected.processing_policy
    accepted = accept_folder_processing_policy(
        FolderProcessingPolicyInput(
            kind=proposed.kind,
            routing_revision=proposed.routing_revision,
            included_formats=proposed.included_formats,
        ),
        current,
    )
    if isinstance(selected, AcceptedFolderMappingPolicy) and accepted != selected.processing_policy:
        raise JobConflict("Processing settings changed; review again.", code="SOURCE_PROCESSING_CHANGED")
    return AcceptedFolderMappingPolicy.model_validate(
        {**selected.model_dump(mode="json"), "processing_policy": accepted.model_dump(mode="json")}
    )


def require_mapping_processing(selected, processing, expected=None):
    from koinon.jobs.errors import JobConflict

    if getattr(selected, "schema_version", 1) == 1:
        return (
            processing.require(selected.mode).revision
            if expected is None
            else processing.require_revision(selected.mode, expected).revision
        )
    current = normalize_mapping_policy(selected, processing).processing_policy.processing_revision
    if expected is not None and expected != current:
        raise JobConflict("Processing settings changed; review again.", code="SOURCE_PROCESSING_CHANGED")
    return current
