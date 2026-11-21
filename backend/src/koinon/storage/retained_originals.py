# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Composition and lifecycle for the independent retained-originals bucket."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from koinon_storage.retention import OriginalIdentity, RetainedOriginals, RetainedVersion
from pyfly.container import component
from pyfly.context.lifecycle import pre_destroy
from pyfly.core import Config, config_properties
from pyfly.kernel import ConflictException, ServiceUnavailableException

from koinon.knowledge.bulk.retained_originals import RetentionResource
from koinon.storage.s3 import S3BlobStore
from koinon.storage.settings import AttachmentStorageProfile


@config_properties(prefix="koinon.storage.retained-originals")
@dataclass
class RetainedStorageSettings:
    backend: str = "disabled"
    s3_bucket: str = ""
    s3_prefix: str = ""
    s3_endpoint_url: str = ""
    s3_region: str = ""
    s3_kms_key_id: str = ""
    request_timeout_seconds: int = 10
    max_object_bytes: int = 128 * 1024 * 1024


class RetainedOriginalReader:
    def __init__(self, store: RetainedOriginals):
        self._store = store

    async def verify(self, original: OriginalIdentity, reference: RetainedVersion) -> None:
        await self._store.verify(original, reference)

    async def read_file(
        self, original: OriginalIdentity, reference: RetainedVersion, target: Path, *, max_bytes: int
    ) -> None:
        await self._store.read_file(original, reference, target, max_bytes=max_bytes)


@component(name="storage.retained_originals")
class ManagedRetentionResource(RetentionResource):
    def __init__(self, config: Config):
        self.settings = config.bind(RetainedStorageSettings)
        self._role = config.get("koinon.process.role")
        self._store: S3BlobStore | None = None

    async def open(self) -> tuple[str, RetainedOriginals]:
        if self._role not in {"worker", "claimed"}:
            raise ServiceUnavailableException(
                "Worker retention is unavailable", code="SOURCE_RETENTION_REQUIRED"
            )
        return await self._open_store()

    async def open_reader(self) -> tuple[str, RetainedOriginalReader]:
        if self._role != "folder_verifier":
            raise ServiceUnavailableException(
                "Verifier retention is unavailable", code="SOURCE_RETENTION_REQUIRED"
            )
        route, store = await self._open_store()
        return route, RetainedOriginalReader(store)

    async def _open_store(self) -> tuple[str, RetainedOriginals]:
        value = self.settings
        if value.backend != "s3":
            raise ServiceUnavailableException(
                "Configure managed source original retention", code="SOURCE_RETENTION_REQUIRED"
            )
        profile = AttachmentStorageProfile(
            backend=value.backend,
            s3_bucket=value.s3_bucket,
            s3_prefix=value.s3_prefix,
            s3_endpoint_url=value.s3_endpoint_url,
            s3_region=value.s3_region,
            s3_kms_key_id=value.s3_kms_key_id,
            request_timeout_seconds=value.request_timeout_seconds,
            max_object_bytes=value.max_object_bytes,
        )
        if self._store is None:
            self._store = S3BlobStore(profile)
        elif self._store.settings != profile:
            raise ConflictException("Retained storage configuration changed", code="SOURCE_RETENTION_CHANGED")
        endpoint, region = await self._store.resolved_route()
        route = hashlib.sha256(
            json.dumps(
                [
                    profile.backend,
                    endpoint,
                    region,
                    profile.s3_bucket,
                    profile.s3_prefix,
                    profile.s3_kms_key_id,
                ],
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        return route, self._store.retained_originals()

    @pre_destroy
    async def close(self) -> None:
        if self._store is not None:
            await self._store.close()
