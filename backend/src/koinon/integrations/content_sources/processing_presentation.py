# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Allowlisted processing facts from the installation's bound native components."""

import hashlib
import json

from pyfly.container import Container, service
from pyfly.core import Config
from pyfly.kernel import ServiceUnavailableException

from koinon.integrations.content_sources.api_dtos import (
    SourceProcessingLimits,
    SourceProcessingPresentation,
)
from koinon.jobs.errors import JobConflict
from koinon.knowledge.bulk.upload_formats import upload_formats


def assert_processing_revision(current, recorded):
    if recorded is None or current.revision != recorded:
        raise JobConflict(
            "Processing settings changed; prepare and review the selection again.",
            code="SOURCE_PROCESSING_CHANGED",
        )
    return current


def processing_summary(mode, native, bulk, file_limit, formats):
    """Never reconstruct native settings or report defaults as an active installation."""
    if mode == "document":
        limits = SourceProcessingLimits(
            max_file_bytes=min(file_limit, native.max_bytes),
            max_batch_bytes=bulk.max_batch_bytes,
            max_expanded_bytes=native.file_expanded_max_bytes,
            max_text_bytes=native.file_text_max_bytes,
            max_chunks=native.file_chunks_max,
        )
        behavior = {
            key: getattr(native, key)
            for key in (
                "chunk_size_tokens",
                "chunk_overlap_tokens",
                "chunk_strategy",
                "embedding_dimensions",
                "embedding_zero_vector_on_failure",
                "file_child_rss_max_bytes",
                "file_scratch_max_bytes",
                "file_wall_seconds",
            )
        }
    elif mode == "dataset":
        from koinon.knowledge.bulk.structured_dtos import PARSER_FINGERPRINT

        limits = SourceProcessingLimits(
            max_file_bytes=min(file_limit, native.max_file_bytes or native.max_file_mb * 1024**2),
            max_batch_bytes=bulk.max_batch_bytes,
            max_expanded_bytes=native.ingest_decompressed_max_bytes,
        )
        behavior = {
            key: getattr(native, key)
            for key in (
                "default_locale",
                "sample_n",
                "profile_row_threshold",
                "pii_scanner",
                "pii_policy_samples",
                "ingest_duckdb_memory_limit",
                "ingest_duckdb_threads",
                "ingest_reader_rss_max_bytes",
                "ingest_scratch_max_bytes",
                "ingest_excel_max_cells",
                "ingest_excel_max_rows",
                "ingest_excel_max_columns",
                "ingest_shared_strings_max_bytes",
                "type_infer_sample_rows",
                "max_title_rows",
                "ingest_reader_timeout_seconds",
            )
        }
        behavior["parser"] = PARSER_FINGERPRINT
    else:
        raise ValueError("Unsupported source processing mode")
    # Parser and bulk-child deadlines do not establish one end-to-end replacement deadline.
    behavior["bulk_child_timeout_seconds"] = bulk.processing_timeout_seconds
    extensions = sorted(set(formats))
    canonical = json.dumps(
        {
            "schema": "koinon.source-processing.v1",
            "mode": mode,
            "limits": limits.model_dump(),
            "formats": extensions,
            "behavior": behavior,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return SourceProcessingPresentation(
        revision=hashlib.sha256(canonical.encode()).hexdigest(),
        mode=mode,
        available=bool(extensions),
        formats=extensions,
        limits=limits,
    )


@service(name="content_sources.processing")
class SourceProcessing:
    def __init__(self, container: Container, config: Config):
        self.container, self.config = container, config

    def summaries(self):
        from flycanon.config import CanonSettings
        from flyquery.config import FlyquerySettings

        from koinon.knowledge.bulk.service import FileBatches

        if self.config.get("koinon.knowledge.ingestion") is None:
            return None, "not_configured"
        if not self.container.contains("knowledge.bulk.files"):
            return None, "not_configured"
        files = self.container.resolve(FileBatches)
        files.settings.validate()
        formats = upload_formats()
        result = []
        for mode, settings_type, bean_name in (
            ("document", CanonSettings, "canon.settings"),
            ("dataset", FlyquerySettings, "structured.settings"),
        ):
            if not self.container.contains(bean_name):
                continue
            native = self.container.resolve(settings_type)
            extensions = [
                extension
                for value in formats
                if value.mode == mode and value.available
                for extension in value.extensions
            ]
            result.append(
                processing_summary(
                    mode,
                    native,
                    files.settings,
                    files.storage.effective_file_limit(),
                    extensions,
                )
            )
        return (result, None) if result else (None, "not_configured")

    def require(self, mode):
        values, _ = self.summaries()
        selected = next((value for value in values or () if value.mode == mode and value.available), None)
        if selected is None:
            raise ServiceUnavailableException(
                "Processing is not available in this installation.",
                code="SOURCE_PROCESSING_UNAVAILABLE",
            )
        return selected

    def require_revision(self, mode, recorded):
        return assert_processing_revision(self.require(mode), recorded)
