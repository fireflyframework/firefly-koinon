# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Product-supported representations for provider-native files."""

from typing import Literal, NamedTuple

from koinon.integrations.content_sources.dtos import RemoteItem

ProcessingMode = Literal["document", "dataset"]


class ExportFormat(NamedTuple):
    source_mime: str
    export_mime: str
    extension: str
    mode: ProcessingMode


EXPORT_FORMATS = (
    ExportFormat(
        "application/vnd.google-apps.document",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".docx",
        "document",
    ),
    ExportFormat(
        "application/vnd.google-apps.presentation",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".pptx",
        "document",
    ),
    ExportFormat(
        "application/vnd.google-apps.spreadsheet",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xlsx",
        "dataset",
    ),
)


def requires_export(item: RemoteItem) -> bool:
    return item.scope.account.provider == "google_drive" and item.mime_type.startswith(
        "application/vnd.google-apps."
    )


def export_format(item: RemoteItem) -> ExportFormat | None:
    if not requires_export(item):
        return None
    return next((route for route in EXPORT_FORMATS if route.source_mime == item.mime_type), None)
