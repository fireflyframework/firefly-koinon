# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Reconcile file structure only after proving that the observed original still matches."""

import asyncio
import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, Protocol

from pyfly.container import service

from koinon.integrations.content_sources.dtos import Account, RemoteItem
from koinon.integrations.content_sources.file_intake_port import changed
from koinon.integrations.content_sources.lifecycle import SourceReadGrant, _no_remote_unit
from koinon.integrations.content_sources.provider_ports import ContentSourceFactory
from koinon.integrations.content_sources.reader_access import _OperationToken
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.integrations.content_sources.structure_publication_dtos import StructureWrite
from koinon.integrations.content_sources.sync_runs import SourceRunLease
from koinon.knowledge.bulk.ports import SourceIntakeAdmission

MetadataOutcome = Literal["acknowledged", "conflict"]


@dataclass(frozen=True, slots=True)
class ObservedOriginal:
    connection_id: str
    item: RemoteItem
    filename: str
    export_mime: str | None
    size: int
    sha256: str
    revision: str
    catalog_ids: tuple[str, str]


@dataclass(frozen=True, slots=True)
class CatalogPlacement:
    id: str
    name: str
    parent_id: str
    mutation_revision: int


@dataclass(frozen=True, slots=True)
class ExpectedStructureWrite:
    command: StructureWrite
    parent_id: str
    mutation_revision: int


def plan_structure_writes(
    source: CatalogPlacement, asset: CatalogPlacement, destination: str, filename: str
) -> tuple[ExpectedStructureWrite, ...]:
    if asset.parent_id != source.id:
        raise changed()
    changes = []
    moving = source.parent_id != destination
    if moving:
        changes.append(
            ExpectedStructureWrite(
                StructureWrite(catalog_id=source.id, action="move", value=destination),
                source.parent_id,
                source.mutation_revision,
            )
        )
    for entry in (source, asset):
        if entry.name != filename:
            changes.append(
                ExpectedStructureWrite(
                    StructureWrite(catalog_id=entry.id, action="rename", value=filename),
                    destination if entry.id == source.id else entry.parent_id,
                    entry.mutation_revision + int(entry.id == source.id and moving),
                )
            )
    return tuple(changes)


class MetadataReadGrants(Protocol):
    async def read_grant(
        self, actor: str, tenant: str, identifier: str, account: Account
    ) -> SourceReadGrant: ...

    async def confirm_read_grant(self, actor: str, tenant: str, identifier: str, grant: SourceReadGrant): ...


class MetadataPublications(Protocol):
    async def capture(
        self, admission: SourceIntakeAdmission, execution: SourceRunLease
    ) -> ObservedOriginal: ...

    async def publish(
        self, admission: SourceIntakeAdmission, execution: SourceRunLease, original: ObservedOriginal
    ) -> MetadataOutcome: ...


class _DigestSink:
    def __init__(self, limit: int):
        self.limit = limit
        self.size = 0
        self.digest = hashlib.sha256()

    async def write(self, chunk: bytes) -> None:
        if not isinstance(chunk, bytes) or self.size + len(chunk) > self.limit:
            raise changed()
        self.size += len(chunk)
        self.digest.update(chunk)


@service(name="content_sources.metadata")
class SourceMetadata:
    def __init__(
        self,
        records: MetadataPublications,
        connections: MetadataReadGrants,
        browser: ContentSourceFactory,
        settings: ContentSourceSettings,
    ):
        self.records, self.connections, self.browser, self.settings = records, connections, browser, settings

    async def reconcile(self, admission: SourceIntakeAdmission, execution: SourceRunLease) -> MetadataOutcome:
        _no_remote_unit()
        original = await self.records.capture(admission, execution)
        item = original.item
        grant = await self.connections.read_grant(
            admission.owner, admission.tenant_id, original.connection_id, item.scope.account
        )
        if grant.revision != admission.connection_revision:
            raise changed()
        remaining = (execution.expires_at - datetime.now(UTC)).total_seconds() - 10
        if remaining <= 0:
            raise changed()
        sink = _DigestSink(original.size)
        async with (
            asyncio.timeout(min(remaining, self.settings.transport_options()["transfer_timeout"])),
            self.browser.source(item.scope, _OperationToken(item.scope.account, grant.token)) as adapter,
        ):
            receipt = await adapter.download(
                item, sink, max_bytes=original.size, export_mime=original.export_mime
            )
        if (
            (receipt.scope, receipt.item_id, receipt.version, receipt.mime_type)
            != (item.scope, item.item_id, item.version, original.export_mime or item.mime_type)
            or not sink.size == receipt.size_bytes == original.size
            or (original.export_mime is None and item.size_bytes is not None and item.size_bytes != sink.size)
            or not hmac.compare_digest(sink.digest.hexdigest(), original.sha256)
            or not hmac.compare_digest(receipt.sha256, original.sha256)
        ):
            raise changed()
        await self.connections.confirm_read_grant(
            admission.owner, admission.tenant_id, original.connection_id, grant
        )
        return await self.records.publish(admission, execution, original)
