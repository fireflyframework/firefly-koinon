# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A caller supplies only work identity; the verifier independently obtains every proof."""

import asyncio
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, Protocol
from uuid import NAMESPACE_URL, uuid5

from koinon_storage.retention import OriginalIdentity, RetainedVersion

from koinon.integrations.content_sources.adoption_documents import (
    DocumentManifest,
    NativeCompleteness,
    verify_document,
)
from koinon.integrations.content_sources.adoption_work import (
    AdoptionWork,
    FolderAdoptionVerifier,
    PausedVerificationWork,
    VerificationWork,
)
from koinon.integrations.content_sources.adoption_workbooks import replay_workbook
from koinon.integrations.content_sources.file_intake_port import changed
from koinon.knowledge.bulk.structured_dtos import StructuredCommitReceipt


@dataclass(frozen=True, slots=True)
class ObservedProviderFile:
    provider: str
    subject: str
    external_tenant: str | None
    drive_id: str
    item_id: str
    remote_version: str
    connection_revision: int
    sha256: str
    size: int


class AdoptionProvider[W: VerificationWork](Protocol):
    async def observe(self, work: W) -> ObservedProviderFile: ...


class OriginalReader(Protocol):
    async def read_file(
        self, original: OriginalIdentity, reference: RetainedVersion, target: Path, *, max_bytes: int
    ) -> None: ...

    async def verify(self, original: OriginalIdentity, reference: RetainedVersion) -> None: ...


class ReadOnlyRetention(Protocol):
    async def open_reader(self) -> tuple[str, OriginalReader]: ...


class AdoptionRecords[W: VerificationWork](Protocol):
    async def candidate(self, work: W) -> dict | None: ...

    async def workbook(self, work: W) -> dict: ...

    async def document(self, candidate: dict) -> tuple[DocumentManifest, dict]: ...

    async def finish(
        self,
        work: W,
        candidate: dict,
        stamp: dict,
        complete: NativeCompleteness,
        remote: ObservedProviderFile,
    ) -> Literal["settled", "replace", "metadata", "unavailable"]: ...


class _PublicationVerification[W: VerificationWork]:
    def __init__(
        self, records: AdoptionRecords[W], retention: ReadOnlyRetention, provider: AdoptionProvider[W]
    ):
        self.records, self.retention, self.provider = records, retention, provider

    async def _verify(self, work: W) -> Literal["settled", "replace", "metadata", "unavailable"]:
        candidate = await self.records.candidate(work)
        if candidate is None or isinstance(work, PausedVerificationWork) and candidate["action"] != "settle":
            return "unavailable"
        producer = candidate["producer"]
        if producer["native_domain"] not in ("canon", "structured"):
            return "unavailable"
        route, store = await self.retention.open_reader()
        attempt = producer["attempt_id"]
        original = OriginalIdentity(
            uuid5(NAMESPACE_URL, f"urn:koinon:retained-original:{attempt}"),
            f"sources/{attempt}",
            producer["size_bytes"],
            producer["sha256"],
        )
        if not 0 < original.size <= 128 * 1024**2 or route != candidate["route"]:
            raise changed()
        reference = RetainedVersion(
            original, candidate["endpoint"], candidate["namespace"], candidate["key"], candidate["version_id"]
        )
        with TemporaryDirectory(prefix="koinon-folder-verification-") as directory:
            path = Path(directory) / "original"
            await store.read_file(original, reference, path, max_bytes=original.size)
            if producer["native_domain"] == "canon":
                manifest, stamp = await self.records.document(candidate)
                complete = await verify_document(path, manifest)
            else:
                workbook = await self.records.workbook(work)
                stamp = workbook["stamp"]
                receipt = StructuredCommitReceipt.model_validate(workbook["receipt"])
                if (str(receipt.dataset_id), receipt.sha256, receipt.size_bytes) != (
                    producer["native_asset_id"],
                    original.sha256,
                    original.size,
                ):
                    raise changed()
                await replay_workbook(path, workbook["extraction"], receipt)
                complete = NativeCompleteness(stamp["operation_id"], stamp["manifest_sha256"])
        # Refresh the external and retained-object observations immediately before the local commit.
        remote = await self.provider.observe(work)
        async with asyncio.timeout(30):
            if (
                remote.provider,
                remote.subject,
                remote.external_tenant,
                remote.drive_id,
                remote.item_id,
                remote.remote_version,
                remote.connection_revision,
            ) != (
                candidate["provider"],
                candidate["remote_subject"],
                candidate["remote_tenant"],
                candidate["drive_id"],
                candidate["item_id"],
                candidate["remote_version"],
                candidate["connection_revision"],
            ):
                raise changed()
            if candidate["action"] != "replace" and (remote.sha256, remote.size) != (
                original.sha256,
                original.size,
            ):
                raise changed()
            await store.verify(original, reference)
            return await self.records.finish(work, candidate, stamp, complete, remote)


class NativeFolderVerification(_PublicationVerification[AdoptionWork], FolderAdoptionVerifier):
    async def verify_work(
        self, work: AdoptionWork
    ) -> Literal["settled", "replace", "metadata", "unavailable"]:
        return await self._verify(work)


class PausedFolderVerification(_PublicationVerification[PausedVerificationWork]):
    async def verify(self, work: PausedVerificationWork) -> bool:
        return await self._verify(work) == "settled"
