# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Deterministic folder routing without transfer, authorization or native writes."""

import hashlib
import json
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import TypeAdapter

from koinon.integrations.content_sources.api_dtos import SourceProcessingPresentation
from koinon.integrations.content_sources.dtos import RemoteItem
from koinon.integrations.content_sources.export_formats import requires_export
from koinon.integrations.content_sources.mapping_v2_dtos import (
    AcceptedFolderProcessingPolicy,
    FileExportRoute,
    FileExtension,
    FileProcessingRoute,
    FolderProcessingPolicyInput,
    ProcessingMode,
    fixed_export_routes,
    folder_processing_digest,
)
from koinon.jobs.errors import JobConflict
from koinon.knowledge.bulk.dtos import FileManifestItem, UploadFormat


@dataclass(frozen=True, slots=True)
class RoutingCapabilities:
    routing_revision: str
    routes: tuple[FileProcessingRoute, ...]
    known_routes: tuple[tuple[str, ProcessingMode], ...]
    exports: tuple[FileExportRoute, ...]
    processing: tuple[SourceProcessingPresentation, ...] = ()


def build_folder_processing_capabilities(
    formats: Sequence[UploadFormat],
    processing: Sequence[SourceProcessingPresentation],
) -> RoutingCapabilities:
    """Derive ownership before availability from the installation's actual registry."""
    summaries = {summary.mode: summary for summary in processing}
    if len(summaries) != len(processing):
        raise ValueError("Processing modes must be unique")
    registered: dict[tuple[str, ProcessingMode], bool] = {}
    extension_type = TypeAdapter(FileExtension)
    for entry in formats:
        for value in entry.extensions:
            extension = extension_type.validate_python(value)
            key = (extension, entry.mode)
            if key in registered and registered[key] != entry.available:
                raise ValueError("Conflicting parser availability for one format")
            registered[key] = entry.available
    known: list[tuple[str, ProcessingMode]] = []
    routes = []
    for extension in sorted({extension for extension, _ in registered}):
        mode: ProcessingMode = "dataset" if (extension, "dataset") in registered else "document"
        known.append((extension, mode))
        summary = summaries.get(mode)
        if (
            registered[(extension, mode)]
            and summary is not None
            and summary.available
            and extension in summary.formats
        ):
            routes.append(
                FileProcessingRoute(format=extension, mode=mode, processor_revision=summary.revision)
            )
    if len(routes) > 100:
        raise ValueError("Folder routing exceeds the bounded format contract")
    exports = fixed_export_routes()
    payload = {
        "schema": "koinon.folder-routing.v1",
        "known_routes": known,
        "routes": [route.model_dump(mode="json") for route in routes],
        "exports": [route.model_dump(mode="json") for route in exports],
        "processor_revisions": {mode: summary.revision for mode, summary in summaries.items()},
    }
    revision = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return RoutingCapabilities(
        revision,
        tuple(routes),
        tuple(known),
        tuple(exports),
        tuple(summaries[mode].model_copy(deep=True) for mode in sorted(summaries)),
    )


def accept_folder_processing_policy(
    request: FolderProcessingPolicyInput,
    capabilities: RoutingCapabilities,
) -> AcceptedFolderProcessingPolicy:
    """Derive server-only fields after the caller's current revision is verified."""
    request = FolderProcessingPolicyInput.model_validate(request.model_dump(mode="json"))
    if request.routing_revision != capabilities.routing_revision:
        raise JobConflict("Processing settings changed; review again.", code="SOURCE_PROCESSING_CHANGED")
    routes = [route for route in capabilities.routes if route.format in request.included_formats]
    if [route.format for route in routes] != request.included_formats:
        raise ValueError("Included formats must be available in the current installation")
    payload = {
        **request.model_dump(mode="json"),
        "available_formats": [route.format for route in capabilities.routes],
        "routes": [route.model_dump(mode="json") for route in routes],
        "exports": [route.model_dump(mode="json") for route in capabilities.exports],
        "processor_revisions": {route.mode: route.processor_revision for route in routes},
    }
    payload["processing_revision"] = folder_processing_digest(payload)
    return AcceptedFolderProcessingPolicy.model_validate(payload)


@dataclass(frozen=True, slots=True)
class FileProcessingChoice:
    filename: str
    mode: ProcessingMode | None
    format: str | None
    export_mime: str | None
    routing_revision: str | None
    processor_revision: str | None
    reason: str | None


def resolve_file_processing(
    item: RemoteItem,
    accepted_policy: AcceptedFolderProcessingPolicy,
    capabilities: RoutingCapabilities,
    *,
    published_mode: ProcessingMode | None = None,
) -> FileProcessingChoice:
    """Classify an already authorized file; never authorize or publish its content."""
    filename = unicodedata.normalize("NFC", item.name)

    def rejected(reason: str, extension: str | None = None) -> FileProcessingChoice:
        return FileProcessingChoice(filename, None, extension, None, None, None, reason)

    try:
        FileManifestItem.plain_filename(filename)
        if not 1 <= len(filename) <= 255 or "\x7f" in filename:
            raise ValueError("Unsupported filename")
    except ValueError:
        return rejected("SOURCE_NAME_UNSUPPORTED")
    accepted_policy = AcceptedFolderProcessingPolicy.model_validate(accepted_policy.model_dump(mode="json"))
    if item.kind != "file" or item.version is None:
        return rejected("SOURCE_FORMAT_UNSUPPORTED")
    if item.can_download is False:
        return rejected("SOURCE_DOWNLOAD_DENIED")
    export = None
    if requires_export(item):
        export = next((value for value in capabilities.exports if value.source_mime == item.mime_type), None)
        if export is None:
            return rejected("SOURCE_FORMAT_UNSUPPORTED")
        extension = export.format
        if not filename.lower().endswith(extension):
            filename += extension
        if len(filename) > 255:
            return rejected("SOURCE_NAME_UNSUPPORTED")
    else:
        extension = next(
            (
                value
                for value, _ in sorted(capabilities.known_routes, key=lambda pair: -len(pair[0]))
                if filename.lower().endswith(value)
            ),
            None,
        )
    if extension is None:
        return rejected("SOURCE_FORMAT_UNSUPPORTED")
    route = next((value for value in capabilities.routes if value.format == extension), None)
    if route is None or (export is not None and route.mode != export.mode):
        return rejected("SOURCE_PARSER_UNAVAILABLE", extension)
    if extension not in accepted_policy.available_formats:
        return rejected("SOURCE_FORMAT_REVIEW_REQUIRED", extension)
    if accepted_policy.routing_revision != capabilities.routing_revision:
        return rejected("SOURCE_PROCESSING_CHANGED", extension)
    if extension not in accepted_policy.included_formats:
        return rejected("SOURCE_FORMAT_UNSELECTED", extension)
    accepted_route = next((value for value in accepted_policy.routes if value.format == extension), None)
    if accepted_route != route:
        return rejected("SOURCE_PROCESSING_CHANGED", extension)
    if published_mode is not None and published_mode != route.mode:
        return rejected("SOURCE_PROCESSING_KIND_CHANGED", extension)
    return FileProcessingChoice(
        filename,
        route.mode,
        extension,
        export.export_mime if export else None,
        capabilities.routing_revision,
        route.processor_revision,
        None,
    )
