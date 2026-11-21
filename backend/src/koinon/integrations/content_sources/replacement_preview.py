# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Preview a replacement against the same source, processing policy and publication capture."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from pyfly.container import Provider, service
from pyfly.kernel import ServiceUnavailableException

from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.file_processing import FileProcessingChoice
from koinon.integrations.content_sources.lifecycle import _no_remote_unit
from koinon.integrations.content_sources.mapping_ancestry import FolderAncestry
from koinon.integrations.content_sources.mapping_preview import available_extensions, import_choice
from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.processing_presentation import SourceProcessing
from koinon.integrations.content_sources.reader_access import _OperationToken
from koinon.integrations.content_sources.replacement_datasets import discover
from koinon.integrations.content_sources.replacement_operations import changed
from koinon.integrations.content_sources.replacement_preview_port import ReplacementPreviewRecords
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.integrations.content_sources.sync_dtos import (
    SourceDiscoveredMember,
    SourceReplacementPreview,
)
from koinon.integrations.content_sources.sync_files import _FileSink, complete_download
from koinon.knowledge.bulk.service import FileBatches
from koinon.knowledge.bulk.structured_pipeline import StructuredBulkPipeline


@service(name="content_sources.replacement_previews")
class SourceReplacementPreviews:
    """Request-owned discovery has no publication writer or content-update dependency."""

    def __init__(
        self,
        mappings: SourceMappings,
        files: Provider[FileBatches | None],
        structured: Provider[StructuredBulkPipeline | None],
        settings: ContentSourceSettings,
        processing: SourceProcessing,
        records: ReplacementPreviewRecords,
    ):
        self.mappings, self.files, self.structured = mappings, files, structured
        self.settings, self.processing = settings, processing
        self.records = records

    @staticmethod
    async def _preview_remote(adapter, capture, remote_version):
        item = await adapter.get_item(capture.item_id)
        if item.kind == "file" and await adapter.check_access(capture.item_id) != item:
            raise changed()
        proof = await FolderAncestry(adapter, capture.scope).capture(
            (capture.selected.root_id, capture.item_id)
        )
        parents = proof.ancestors(capture.item_id)
        root = capture.selected.root_id
        root_kind = proof.root_kind(root)
        selected = (
            item.item_id == root
            if root_kind == "file"
            else (root in parents if capture.selected.recursive else bool(parents) and parents[0] == root)
        )
        if (
            item.scope != capture.scope
            or item.item_id != capture.item_id
            or item.kind != "file"
            or item.version != remote_version
            or not selected
            or any(value in capture.selected.excluded_ids for value in (item.item_id, *parents))
            or capture.root_ancestry != (root, *proof.ancestors(root))
        ):
            raise changed()
        choice = import_choice(
            item, capture.selected, capture.capabilities or available_extensions("dataset")
        )
        if choice.reason is not None or isinstance(choice, FileProcessingChoice) and choice.mode != "dataset":
            raise changed()
        return item, proof, choice

    async def preview(self, actor, tenant, browser_session, mapping_id, object_id, request):
        _no_remote_unit()
        sessions = self.mappings.connections.sessions
        await sessions.require_with_expiry(actor, browser_session)
        processing = self.processing
        files, pipeline = self.files.get(), self.structured.get() if self.structured else None
        if files is None or pipeline is None or processing is None:
            raise ServiceUnavailableException(
                "Dataset preview is unavailable.", code="SOURCE_PROCESSING_UNAVAILABLE"
            )
        try:
            async with asyncio.timeout(120):
                policy = processing.require("dataset")
                capture = await self.records.capture(actor, tenant, mapping_id, object_id, request)
                grant = await self.mappings.connections.read_grant(
                    actor, tenant, capture.connection, capture.scope.account
                )
                if grant.revision != capture.identity[-1]:
                    raise changed()
                limit = min(files.storage.effective_file_limit(), policy.limits.max_file_bytes)
                with (
                    files.storage.scratch.reserve(limit),
                    TemporaryDirectory(prefix="koinon-source-preview-") as directory,
                ):
                    path = Path(directory) / "original"
                    async with self.mappings.browser.source(
                        capture.scope,
                        _OperationToken(capture.scope.account, grant.token),
                    ) as adapter:
                        item, proof, choice = await self._preview_remote(
                            adapter, capture, request.remote_version
                        )
                        with path.open("xb") as stream:
                            sink = _FileSink(stream, limit)
                            async with asyncio.timeout(self.settings.transport_options()["transfer_timeout"]):
                                receipt = await adapter.download(
                                    item, sink, max_bytes=limit, export_mime=choice.export_mime
                                )
                        if not complete_download(item, choice, receipt, sink):
                            raise changed()
                        discovery = await discover(
                            choice.filename, path.read_bytes(), pipeline.operations.configuration()
                        )
                        if (item, proof, choice) != await self._preview_remote(
                            adapter, capture, request.remote_version
                        ):
                            raise changed()
                await self.mappings.connections.confirm_read_grant(actor, tenant, capture.connection, grant)
                await sessions.require_with_expiry(actor, browser_session)
                current = await self.records.capture(actor, tenant, mapping_id, object_id, request)
                if current != capture or processing.require("dataset").revision != policy.revision:
                    raise changed()
                await sessions.require_with_expiry(actor, browser_session)
                from flyquery.core.services.ingestion.reader import ProposedTable

                from koinon.knowledge.bulk.structured_replacement import discover_members

                members = discover_members(
                    discovery.file_format,
                    tuple(ProposedTable(**value.model_dump()) for value in discovery.proposed),
                )
                return SourceReplacementPreview(
                    object_id=object_id,
                    remote_version=request.remote_version,
                    mapping_revision=request.expected_revision,
                    processing_revision=policy.revision,
                    content_sha256=discovery.content_sha256,
                    baseline_sha256=capture.baseline_sha256,
                    new_locator_set_sha256=discovery.locator_set_sha256,
                    parser_fingerprint=discovery.parser_fingerprint,
                    previous_members=list(current.previous_members),
                    new_members=[
                        SourceDiscoveredMember(
                            locator=value.locator, name=value.name, ambiguous=value.ambiguous
                        )
                        for value in members
                    ],
                )
        except TimeoutError:
            raise SourceError("timeout") from None
