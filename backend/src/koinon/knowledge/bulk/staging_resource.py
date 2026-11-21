# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Admission, verification and shutdown for one owned bulk staging resource."""

import asyncio
import hashlib
import hmac
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from koinon_storage.files import StoredObjectReference
from pyfly.context.lifecycle import pre_destroy
from pyfly.kernel import ConflictException, RateLimitException, ServiceUnavailableException

from koinon.knowledge.bulk.settings import BulkSettings
from koinon.storage.ports import BlobStore, FileBlobStore, admit
from koinon.storage.scratch import ScratchAdmission


@dataclass(frozen=True, slots=True)
class StagingLocation:
    identity: str
    store: BlobStore
    accepts_legacy_receipts: bool


class StagingResource(Protocol):
    """Open the configured immutable route and release its owned transport."""

    def open(self) -> StagingLocation: ...
    async def close(self) -> None: ...


@dataclass
class LocalWriterPermit:
    release: Callable[[], None] = field(repr=False)
    closed: bool = False

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.release()


class BulkStaging:
    def __init__(self, settings: BulkSettings, scratch: ScratchAdmission, resource: StagingResource):
        self.settings = settings
        self.scratch = scratch
        self.resource = resource
        self._active = 0
        self._writers = 0
        self._shutdown: asyncio.Task[None] | None = None
        self._idle = asyncio.Event()
        self._idle.set()

    def effective_file_limit(self) -> int:
        return min(self.settings.max_file_bytes, self.scratch.capacity_bytes // 2)

    def _location(self) -> StagingLocation:
        if self._shutdown is not None:
            raise ServiceUnavailableException("Bulk staging is draining", code="BULK_STORAGE_DRAINING")
        self.settings.validate()
        return self.resource.open()

    def configured(self) -> BlobStore:
        return self._location().store

    def identity(self) -> str:
        return self._location().identity

    def writer_permit(self) -> LocalWriterPermit:
        self.configured()
        if self._writers >= self.settings.max_local_storage_operations:
            raise RateLimitException("Local staging writer capacity is full", code="BULK_STORAGE_IO_LIMIT")
        self._writers += 1

        def release() -> None:
            self._writers -= 1

        return LocalWriterPermit(release)

    async def _bounded[T](self, operation: Callable[[], Awaitable[T]]) -> T:
        if self._active >= self.settings.max_local_storage_operations:
            raise RateLimitException("Local staging I/O capacity is full", code="BULK_STORAGE_IO_LIMIT")
        self._active += 1
        self._idle.clear()
        try:
            return await self._finish(asyncio.ensure_future(operation()))
        finally:
            self._active -= 1
            if not self._active:
                self._idle.set()

    @staticmethod
    async def _finish[T](task: asyncio.Future[T]) -> T:
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
            with suppress(BaseException):
                task.result()
            raise

    async def put(self, key: str, content: bytes, digest: str) -> None:
        store = self.configured()
        await self._bounded(
            lambda: admit(store, key, content, sha256=digest, max_bytes=self.settings.max_file_bytes)
        )

    async def put_file(self, key, path, digest):
        store = self.configured()
        if not isinstance(store, FileBlobStore):
            raise ServiceUnavailableException(
                "Pinned file storage is unavailable", code="BULK_FILE_STORAGE_REQUIRED"
            )
        reference = await self._bounded(lambda: store.create_file(key, path))
        if reference.sha256 != digest:
            raise ConflictException("Original differs from admitted digest", code="BULK_ORIGINAL_INTEGRITY")
        return reference

    async def verify_file(self, key, size, digest, *, storage_identity):
        location = self._location()
        if storage_identity != location.identity:
            raise ConflictException("Retained staging profile differs", code="BULK_STORAGE_CHANGED")
        store = location.store
        if not isinstance(store, FileBlobStore):
            raise ServiceUnavailableException(
                "Pinned file storage is unavailable", code="BULK_FILE_STORAGE_REQUIRED"
            )
        return await self._bounded(lambda: store.capture_file(key, size, digest))

    async def read_file(self, original, path):
        location = self._location()
        if original.storage_identity != location.identity:
            raise ConflictException("Retained staging profile differs", code="BULK_STORAGE_CHANGED")
        store = location.store
        if original.object_reference_json is None:
            if original.size_bytes > 32 * 1024**2:
                raise ConflictException(
                    "Large original requires a pinned file receipt", code="BULK_ORIGINAL_INTEGRITY"
                )
            content = await self.read(
                original.object_key,
                original.size_bytes,
                original.sha256,
                storage_identity=original.storage_identity,
            )
            Path(path).write_bytes(content)
            return None
        if not isinstance(store, FileBlobStore):
            raise ServiceUnavailableException(
                "Pinned file storage is unavailable", code="BULK_FILE_STORAGE_REQUIRED"
            )
        reference = StoredObjectReference.from_dict(original.object_reference_json)
        if (reference.key, reference.size_bytes, reference.sha256) != (
            original.object_key,
            original.size_bytes,
            original.sha256,
        ):
            raise ConflictException("Original receipt differs", code="BULK_ORIGINAL_INTEGRITY")
        await self._bounded(
            lambda: store.download_file(reference, path, max_bytes=self.settings.max_file_bytes)
        )
        return reference

    async def read(self, key: str, size: int, digest: str, *, storage_identity: str | None = None) -> bytes:
        location = self._location()
        if (storage_identity is not None and storage_identity != location.identity) or (
            storage_identity is None and not location.accepts_legacy_receipts
        ):
            raise ConflictException("Retained staging profile differs", code="BULK_STORAGE_CHANGED")
        if type(size) is not int or not 1 <= size <= self.settings.max_file_bytes:
            raise ConflictException("Stored original exceeds its bound", code="BULK_ORIGINAL_INTEGRITY")
        content = await self._bounded(lambda: location.store.get_bounded(key, size))
        if len(content) != size or not hmac.compare_digest(hashlib.sha256(content).hexdigest(), digest):
            raise ConflictException(
                "Original failed its immutable byte receipt", code="BULK_ORIGINAL_INTEGRITY"
            )
        return content

    async def _drain(self) -> None:
        await self._idle.wait()
        await self.resource.close()

    @pre_destroy
    async def close(self) -> None:
        if self._shutdown is None:
            self._shutdown = asyncio.create_task(self._drain())
        await self._finish(self._shutdown)
