# Copyright 2024-2026 Firefly Software Foundation
# Modifications Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""S3 ObjectStore backend (prod). Requires ``uv sync --extra s3``.

boto3 is synchronous, so each call is offloaded onto a worker thread with
``asyncio.to_thread`` -- the same pattern the local backend uses -- to keep the
event loop free. AWS credentials are resolved by boto3 from the standard
environment (``AWS_ACCESS_KEY_ID`` / ``AWS_SECRET_ACCESS_KEY`` / profiles /
instance roles); only the bucket, key prefix and optional endpoint/region are
configured here.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any

from koinon_storage.client_lifecycle import ClientLifecycle
from koinon_storage.cloud import ObjectIntegrityError
from koinon_storage.files import MAX_OBJECT_BYTES, StoredObjectReference, source_file
from koinon_storage.retained_s3 import RetainedS3Originals
from koinon_storage.retention import RetainedOriginals
from pyfly.context.lifecycle import pre_destroy

from flycanon.core.services.storage.object_store import ObjectStore, ObjectTooLargeError
from flycanon.core.services.storage.recorded_parts import RecordedS3Route

# Guarded like the qdrant/chroma vector-store backends: importing this module
# without the ``s3`` extra installed must not crash; the factory raises a clear
# error only when an S3 store is actually requested.
try:
    import boto3
    from botocore.config import Config
    from botocore.exceptions import ClientError

    _HAS_BOTO3 = True
except ImportError:  # pragma: no cover -- exercised via the s3 extra being absent
    boto3 = None  # type: ignore[assignment]
    ClientError = Exception  # type: ignore[assignment, misc]
    _HAS_BOTO3 = False


class S3ObjectStore(ObjectStore):
    """Bucket-relative ObjectStore backed by boto3.

    Keys are placed under ``prefix`` within ``bucket``. ``endpoint_url`` allows
    pointing at MinIO or other S3-compatible services; ``region`` is forwarded
    to the client when set.
    """

    def __init__(
        self,
        bucket: str,
        prefix: str = "",
        endpoint_url: str | None = None,
        region: str | None = None,
        *,
        client: Any = None,
        owns_client: bool = True,
        max_object_bytes: int = MAX_OBJECT_BYTES,
        installation_version: str = "",
        installation_sha256: str = "",
    ) -> None:
        if client is None and not _HAS_BOTO3:
            raise RuntimeError("S3ObjectStore requires the 's3' extra; run: uv sync --extra s3")
        if type(max_object_bytes) is not int or not 1 <= max_object_bytes <= MAX_OBJECT_BYTES:
            raise ValueError("Invalid S3 file byte limit")
        self._max_object_bytes = max_object_bytes
        self._bucket = bucket
        self._prefix = prefix.strip("/")
        self._lifecycle = ClientLifecycle()
        self._owns_client = owns_client if client is not None else True
        if client is None:
            assert boto3 is not None
            options = {}
            if installation_version or installation_sha256:
                options["config"] = Config(
                    connect_timeout=5, read_timeout=10, retries={"total_max_attempts": 2}
                )
            client = boto3.client("s3", endpoint_url=endpoint_url, region_name=region, **options)
        self._client = client
        self._recorded_route = (
            RecordedS3Route(client, bucket, self._prefix, installation_version, installation_sha256)
            if installation_version or installation_sha256 else None
        )

    def retained_originals(self) -> RetainedOriginals:
        return RetainedS3Originals.for_sync_client(
            lambda: self._client, self._lifecycle, self._bucket, self._prefix
        )

    def _full_key(self, key: str) -> str:
        if ".." in key.split("/") or key.startswith("/"):
            raise ValueError(f"illegal key {key!r}")
        if not self._prefix:
            return key
        return f"{self._prefix}/{key}"

    async def put(self, key: str, data: bytes, content_type: str | None = None) -> None:
        full = self._full_key(key)
        kwargs: dict[str, object] = {
            "Bucket": self._bucket,
            "Key": full,
            "Body": data,
        }
        if content_type is not None:
            kwargs["ContentType"] = content_type
        await self._lifecycle.run(lambda: self._client.put_object(**kwargs))

    @property
    def records_artifact_versions(self) -> bool:
        return self._recorded_route is not None

    async def put_artifact(self, key, data, content_type=None):
        if self._recorded_route is None or not data:
            return await super().put_artifact(key, data, content_type)
        full = self._full_key(key)
        route = self._recorded_route

        def write():
            route.check_installation()
            result = self._client.put_object(Bucket=self._bucket, Key=full, Body=data,
                                             ContentType=content_type or "application/octet-stream")
            return route.write_receipt(key, data, result)

        return await self._lifecycle.run(write)

    async def create_file(
        self, key: str, path: str | Path, content_type: str | None = None
    ) -> StoredObjectReference:
        """Write once on the identified route and verify retention for the exact version."""
        route = self._recorded_route
        if route is None:
            raise ObjectIntegrityError("Pinned file creates require an identified storage installation")
        full = self._full_key(key)

        def create():
            with source_file(path, self._max_object_bytes) as (source, size, digest):
                return route.create_file(key, full, source, size, digest, content_type)

        return await self._lifecycle.run(create)

    async def verify_recorded_version(self, reference, *, until):
        if self._recorded_route is None:
            raise ObjectIntegrityError("Historical reads require an identified storage installation")
        await self._lifecycle.run(
            partial(self._recorded_route.verify, self._full_key(reference.key), reference, until)
        )

    async def download_file(self, reference, path, *, max_bytes):
        if self._recorded_route is None:
            raise ObjectIntegrityError("The configured route cannot read the recorded version")
        try:
            await self._lifecycle.run(
                partial(
                    self._recorded_route.download, self._full_key(reference.key), reference, path, max_bytes
                )
            )
        except ClientError as error:
            raise ObjectIntegrityError("Storage could not read the writer-recorded version") from error

    async def get(self, key: str) -> bytes:
        return await self._lifecycle.run(lambda: self.get_sync(key))

    async def get_bounded(self, key: str, max_bytes: int) -> bytes:
        if max_bytes < 0:
            raise ValueError("The byte limit cannot be negative")
        full = self._full_key(key)

        def read():
            try:
                response = self._client.get_object(Bucket=self._bucket, Key=full)
            except ClientError as error:
                if _is_not_found(error):
                    raise FileNotFoundError(key) from error
                raise
            stream = response["Body"]
            try:
                content = stream.read(max_bytes + 1)
                if len(content) > max_bytes:
                    raise ObjectTooLargeError("Original exceeds the configured byte limit")
                return content
            finally:
                stream.close()

        return await self._lifecycle.run(read)

    def get_sync(self, key: str) -> bytes:
        with self._lifecycle.operation():
            full = self._full_key(key)
            try:
                response = self._client.get_object(Bucket=self._bucket, Key=full)
            except ClientError as error:
                if _is_not_found(error):
                    raise FileNotFoundError(key) from error
                raise
            stream = response["Body"]
            try:
                return stream.read()
            finally:
                stream.close()

    async def delete(self, key: str) -> None:
        full = self._full_key(key)
        await self._lifecycle.run(partial(self._client.delete_object, Bucket=self._bucket, Key=full))

    async def exists(self, key: str) -> bool:
        full = self._full_key(key)
        try:
            await self._lifecycle.run(partial(self._client.head_object, Bucket=self._bucket, Key=full))
        except ClientError as exc:
            if _is_not_found(exc):
                return False
            raise
        return True

    @pre_destroy
    async def close(self) -> None:
        def release():
            if self._owns_client:
                self._client.close()

        await self._lifecycle.close(release)


def _is_not_found(exc: Exception) -> bool:
    """Whether a boto3 ClientError represents a missing key / 404."""
    error = getattr(exc, "response", {}).get("Error", {})
    return error.get("Code") in ("404", "NoSuchKey", "NotFound")
