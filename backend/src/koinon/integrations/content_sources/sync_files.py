# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Download an exact remote original before privately authorized native intake."""

import asyncio
import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from pyfly.container import Provider, service
from pyfly.kernel import ServiceUnavailableException

from koinon.integrations.content_sources.file_intake_port import FileIntakeRecords, changed
from koinon.integrations.content_sources.lifecycle import _no_remote_unit
from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.reader_access import _OperationToken
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.integrations.content_sources.sync_runs import SourceRunLease
from koinon.knowledge.bulk.dtos import BulkAction, FileBatchCreate
from koinon.knowledge.bulk.ports import SourceIntakeAdmission
from koinon.knowledge.bulk.service import FileBatches


class _FileSink:
    def __init__(self, stream, limit):
        self.stream, self.limit = stream, limit
        self.size, self.digest = 0, hashlib.sha256()

    async def write(self, chunk: bytes) -> None:
        if not isinstance(chunk, bytes) or self.size + len(chunk) > self.limit:
            raise changed()
        self.stream.write(chunk)
        self.size += len(chunk)
        self.digest.update(chunk)


def complete_download(item, choice, receipt, sink):
    """Verify the pinned original or the measured export against the bytes received."""
    return (
        (receipt.scope, receipt.item_id, receipt.version, receipt.size_bytes, receipt.mime_type)
        == (item.scope, item.item_id, item.version, sink.size, choice.export_mime or item.mime_type)
        and hmac.compare_digest(receipt.sha256, sink.digest.hexdigest())
        and sink.size > 0
        and (choice.export_mime is not None or item.size_bytes is None or sink.size == item.size_bytes)
    )


@dataclass(frozen=True, slots=True)
class SourceFileJob:
    batch_id: str
    item_id: str
    job_id: str


@service(name="content_sources.files")
class SourceFiles:
    def __init__(
        self,
        records: FileIntakeRecords,
        mappings: SourceMappings,
        files: Provider[FileBatches | None] | None = None,
        settings: ContentSourceSettings | None = None,
    ):
        self.records = records
        self.mappings, self.files = mappings, files
        self.settings = settings or ContentSourceSettings()

    async def intake(self, admission: SourceIntakeAdmission, execution: SourceRunLease) -> SourceFileJob:
        _no_remote_unit()
        files = self.files.get() if self.files is not None else None
        if files is None:
            raise ServiceUnavailableException(
                "Source file intake is unavailable", code="SOURCE_INTAKE_REQUIRED"
            )
        capture = await self.records.capture(admission, execution)
        item = capture.item
        remaining = (execution.expires_at - datetime.now(UTC)).total_seconds() - 10
        if remaining <= 0:
            raise changed()
        timeout = min(self.settings.transport_options()["transfer_timeout"], remaining)
        grant = await self.mappings.connections.read_grant(
            admission.owner, admission.tenant_id, capture.connection_id, item.scope.account
        )
        if grant.revision != admission.connection_revision:
            raise changed()
        limit = files.storage.effective_file_limit()
        with files.storage.scratch.reserve(limit), TemporaryDirectory(prefix="koinon-source-") as directory:
            path = Path(directory) / "original"
            with path.open("xb") as stream:
                sink = _FileSink(stream, limit)
                async with (
                    asyncio.timeout(timeout),
                    self.mappings.browser.source(
                        item.scope, _OperationToken(item.scope.account, grant.token)
                    ) as adapter,
                ):
                    receipt = await adapter.download(
                        item, sink, max_bytes=limit, export_mime=capture.export_mime
                    )
            if not complete_download(item, capture, receipt, sink):
                raise changed()
            await self.mappings.connections.confirm_read_grant(
                admission.owner, admission.tenant_id, capture.connection_id, grant
            )
            request = FileBatchCreate.model_validate(
                {
                    "destination": dict(
                        zip(("workspace_id", "project_id", "parent_id"), admission.destination, strict=True)
                    ),
                    "items": [
                        {
                            "client_item_id": admission.items[0].work_id,
                            "filename": capture.filename,
                            "mode": capture.mode,
                            "size_bytes": sink.size,
                            "sha256": receipt.sha256,
                        }
                    ],
                }
            )
            private = dict(_source_admission=admission, _source_execution=execution)
            batch = await files.create(
                admission.owner,
                admission.tenant_id,
                request,
                "source:" + admission.items[0].work_id,
                **private,
            )
            item_id, _, _ = await self.records.batch_item(admission, execution, batch.id)
            await files.stage(
                admission.owner,
                admission.tenant_id,
                batch.id,
                item_id,
                path,
                "source-original:" + admission.items[0].work_id,
                **private,
            )
        _, revision, _ = await self.records.batch_item(admission, execution, batch.id)
        await files.submit(
            admission.owner,
            admission.tenant_id,
            batch.id,
            BulkAction(expected_revision=revision),
            "source-submit:" + admission.items[0].work_id,
            **private,
        )
        _, _, job_id = await self.records.batch_item(admission, execution, batch.id)
        if job_id is None:
            raise changed()
        return SourceFileJob(batch.id, item_id, job_id)
