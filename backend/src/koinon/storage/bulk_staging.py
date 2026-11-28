# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Select and own the local, Azure or GCS backing store for bulk staging."""

import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from pathlib import Path

from pyfly.container import component
from pyfly.kernel import ConflictException, ServiceUnavailableException

from koinon.knowledge.bulk.settings import BulkSettings
from koinon.knowledge.bulk.staging_resource import StagingLocation, StagingResource
from koinon.storage.cloud import CloudBlobStore
from koinon.storage.local import LocalBlobStore
from koinon.storage.settings import AttachmentStorageProfile


class _CreateOnlyLocal(LocalBlobStore):
    async def put(self, key: str, data: bytes, content_type: str | None = None) -> None:
        await self.put_immutable(key, data, content_type)


@component(name="storage.bulk_staging")
class ManagedStagingResource(StagingResource):
    def __init__(self, settings: BulkSettings):
        self.settings = settings
        self._location: StagingLocation | None = None
        self._release: Callable[[], Awaitable[None]] | None = None
        self._closed = False

    def open(self) -> StagingLocation:
        if self._closed:
            raise ServiceUnavailableException("Bulk staging is draining", code="BULK_STORAGE_DRAINING")
        values = self.settings
        profile = AttachmentStorageProfile(
            backend=values.storage_backend,
            root=values.storage_root,
            azure_account_url=values.azure_account_url,
            azure_container=values.azure_container,
            azure_prefix=values.azure_prefix,
            gcs_bucket=values.gcs_bucket,
            gcs_project=values.gcs_project,
            gcs_prefix=values.gcs_prefix,
            gcs_endpoint_url=values.gcs_endpoint_url,
            request_timeout_seconds=values.storage_request_timeout_seconds,
            max_object_bytes=values.max_file_bytes,
        )
        if profile.backend == "local":
            path = Path(profile.root or "")
            if (
                not profile.root
                or not path.is_absolute()
                or path != path.resolve()
                or not path.is_dir()
                or path.is_symlink()
                or path.stat().st_mode & 0o077
            ):
                raise ServiceUnavailableException(
                    "Configure existing private durable staging storage", code="BULK_STORAGE_REQUIRED"
                )
        identity_values = asdict(profile)
        identity_values.pop("request_timeout_seconds")
        identity_values.pop("max_object_bytes")
        identity = hashlib.sha256(
            json.dumps(identity_values, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        if self._location is None:
            if profile.backend == "local":
                store = _CreateOnlyLocal(profile.root)
            else:
                store = CloudBlobStore(profile)
                self._release = store.close
            self._location = StagingLocation(identity, store, profile.backend == "local")
        elif identity != self._location.identity:
            raise ConflictException("Bulk storage profile changed", code="BULK_STORAGE_CHANGED")
        return self._location

    async def close(self) -> None:
        self._closed = True
        if self._release is not None:
            await self._release()
