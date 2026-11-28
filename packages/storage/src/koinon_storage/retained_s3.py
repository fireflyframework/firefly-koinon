# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Private S3 original-version evidence for a single durable operation.

Create is for a newly admitted attempt. After an uncertain write, recover only
reads. Verification uses the service checksum of one version. A legal hold has
no expiry, and this interface has no settlement or release operation.
"""

import asyncio
import base64
import hashlib
import os
from contextlib import ExitStack, asynccontextmanager, closing
from io import BytesIO
from pathlib import Path

from koinon_storage.client_lifecycle import ClientLifecycle
from koinon_storage.cloud import validate_endpoint, validate_key
from koinon_storage.files import FILE_CHUNK_BYTES, VerifiedSink, source_file
from koinon_storage.retention import (
    OriginalIdentity,
    RetainedVersion,
    RetentionTransportUnavailable,
    RetentionUnavailable,
)


def _temporary_provider_failure(error):
    if isinstance(error, (ConnectionError, TimeoutError)):
        return True
    try:
        from botocore.exceptions import (
            ClientError,
            ConnectionClosedError,
            ConnectTimeoutError,
            EndpointConnectionError,
            ReadTimeoutError,
        )
    except ImportError:
        return False
    if isinstance(error, ClientError):
        return error.response.get("ResponseMetadata", {}).get("HTTPStatusCode") in {429, 500, 502, 503, 504}
    return isinstance(
        error, (ConnectionClosedError, ConnectTimeoutError, EndpointConnectionError, ReadTimeoutError)
    )


def _version(value):
    if not isinstance(value, str) or not value.strip() or value == "null":
        raise RetentionUnavailable("The provider did not establish a non-null S3 version")
    return value


def _check_response(response, version, size):
    if response.get("VersionId") != version or response.get("ContentLength") != size:
        raise RetentionUnavailable("Returned version or byte count differs from the retained original")


def _sync_read(client, arguments, size, sink):
    response = client.get_object(**arguments)
    with closing(response["Body"]) as stream:
        _check_response(response, arguments["VersionId"], size)
        while chunk := stream.read(FILE_CHUNK_BYTES):
            sink.write(chunk)


async def _async_read(client, arguments, size, sink):
    response = await client.get_object(**arguments)
    worker = ClientLifecycle()
    with closing(response["Body"]) as stream:
        _check_response(response, arguments["VersionId"], size)
        while chunk := await stream.read(FILE_CHUNK_BYTES):
            await worker.run(lambda chunk=chunk: sink.write(chunk))


class RetainedS3Originals:
    def __init__(self, session, bucket, prefix, *, kms_key=None, aes256=False, max_bytes=256 * 1024**2):
        self._session = session
        self._bucket = bucket
        self._prefix = validate_key(prefix.rstrip("/"), prefix=True)
        self._encryption = {"ServerSideEncryption": "AES256"} if aes256 else {}
        if kms_key:
            self._encryption = {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": kms_key}
        self._max_bytes = max_bytes

    @classmethod
    def for_sync_client(cls, sdk, lifecycle, bucket, prefix, **options):
        @asynccontextmanager
        async def session():
            with lifecycle.operation():
                client = await lifecycle.run(sdk)

                async def call(method, **kwargs):
                    return await lifecycle.run(lambda: getattr(client, method)(**kwargs))

                async def read(arguments, size, sink):
                    return await lifecycle.run(lambda: _sync_read(client, arguments, size, sink))

                yield client.meta.endpoint_url, call, read

        return cls(session, bucket, prefix, **options)

    @classmethod
    def for_async_client(cls, client_factory, bucket, prefix, **options):
        @asynccontextmanager
        async def session():
            async with await client_factory() as client:

                async def call(method, **kwargs):
                    return await getattr(client, method)(**kwargs)

                async def read(arguments, size, sink):
                    return await _async_read(client, arguments, size, sink)

                yield client.meta.endpoint_url, call, read

        return cls(session, bucket, prefix, **options)

    @asynccontextmanager
    async def _provider_session(self):
        try:
            async with self._session() as (endpoint, call, read):
                validate_endpoint(endpoint)
                yield endpoint, call, read
        except RetentionUnavailable:
            raise
        except Exception as error:
            if _temporary_provider_failure(error):
                raise RetentionTransportUnavailable("Retained storage is temporarily unavailable") from error
            raise RetentionUnavailable(
                "The provider could not establish retained original evidence"
            ) from error

    def _key(self, original):
        if original.size > self._max_bytes:
            raise ValueError("Original exceeds the configured byte limit")
        key_hash = hashlib.sha256(original.key.encode()).hexdigest()
        leaf = f"retained-originals/{original.operation_id.hex}/{key_hash}"
        return validate_key(f"{self._prefix}/{leaf}" if self._prefix else leaf)

    async def require_empty(self, original: OriginalIdentity) -> None:
        key = self._key(original)
        async with self._provider_session() as (_, call, _):
            page = await call("list_object_versions", Bucket=self._bucket, Prefix=key, MaxKeys=2)
            if page.get("IsTruncated") is not False or page.get("Versions") or page.get("DeleteMarkers"):
                raise RetentionUnavailable("A new retained original requires an empty version history")

    async def create(self, original: OriginalIdentity, body: bytes) -> RetainedVersion:
        key = self._key(original)
        if not isinstance(body, bytes) or len(body) != original.size:
            raise ValueError("Original bytes differ from their expected size")
        digest = await asyncio.to_thread(hashlib.sha256, body)
        if digest.hexdigest() != original.sha256:
            raise ValueError("Original bytes differ from their trusted digest")
        return await self._create(original, key, body)

    async def create_file(self, original: OriginalIdentity, path: Path) -> RetainedVersion:
        key = self._key(original)
        worker = ClientLifecycle()
        with ExitStack() as stack:
            source = source_file(path, original.size, allow_empty=True)
            stream, size, digest = await worker.run(lambda: stack.enter_context(source))
            if size != original.size or digest != original.sha256:
                raise ValueError("Input file differs from the trusted original size or digest")
            return await self._create(original, key, stream)

    async def _create(self, original, key, body):
        async with self._provider_session() as (endpoint, call, _):
            response = await call(
                "put_object",
                Bucket=self._bucket,
                Key=key,
                Body=body,
                ContentLength=original.size,
                IfNoneMatch="*",
                Metadata={"operation": original.operation_id.hex},
                ChecksumSHA256=base64.b64encode(bytes.fromhex(original.sha256)).decode(),
                ObjectLockLegalHoldStatus="ON",
                **self._encryption,
            )
            reference = RetainedVersion(
                original, endpoint, self._bucket, key, _version(response.get("VersionId"))
            )
            await self._verify_head(call, reference)
            return reference

    async def recover(self, original: OriginalIdentity) -> RetainedVersion:
        """Reconcile a lost upload response without creating a replacement."""
        key = self._key(original)
        async with self._provider_session() as (endpoint, call, _):
            page = await call("list_object_versions", Bucket=self._bucket, Prefix=key, MaxKeys=2)
            versions = [item for item in page.get("Versions", []) if item.get("Key") == key]
            if page.get("IsTruncated") or len(versions) != 1:
                raise RetentionUnavailable("An ambiguous upload requires a unique retained version")
            reference = RetainedVersion(
                original, endpoint, self._bucket, key, _version(versions[0].get("VersionId"))
            )
            await self._verify_head(call, reference)
            return reference

    async def verify(self, original: OriginalIdentity, reference: RetainedVersion) -> None:
        """Fresh provider evidence, obtained before entering the primary transaction."""
        async with self._provider_session() as (endpoint, call, _):
            await self._verify_reference(original, reference, endpoint, call)

    async def read(self, original: OriginalIdentity, reference: RetainedVersion, *, max_bytes: int) -> bytes:
        with BytesIO() as output:
            await self._download(original, reference, output, max_bytes)
            return output.getvalue()

    async def read_file(
        self, original: OriginalIdentity, reference: RetainedVersion, target: Path, *, max_bytes: int
    ) -> None:
        target = Path(target)
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, "wb") as output:
                await self._download(original, reference, output, max_bytes)
        except BaseException:
            target.unlink(missing_ok=True)
            raise

    async def _download(self, original, reference, output, max_bytes):
        if type(max_bytes) is not int or not 0 <= original.size <= max_bytes:
            raise ValueError("Original exceeds the authorized read bound")
        async with self._provider_session() as (endpoint, call, read):
            await self._verify_reference(original, reference, endpoint, call)
            args = {"Bucket": self._bucket, "Key": reference.key, "VersionId": reference.version_id}
            sink = VerifiedSink(output, original)
            await read(args, original.size, sink)
            await ClientLifecycle().run(lambda: sink.finish(sync_to_disk=not isinstance(output, BytesIO)))

    async def _verify_reference(self, original, reference, endpoint, call):
        key = self._key(original)
        if reference.original != original or reference.namespace != self._bucket or reference.key != key:
            raise RetentionUnavailable("Retained reference belongs to a different original or store")
        _version(reference.version_id)
        if reference.endpoint != endpoint:
            raise RetentionUnavailable("Retained reference belongs to a different provider endpoint")
        await self._verify_head(call, reference)

    async def _verify_head(self, call, reference):
        original = reference.original
        head = await call(
            "head_object",
            Bucket=self._bucket,
            Key=reference.key,
            VersionId=reference.version_id,
            ChecksumMode="ENABLED",
        )
        if (
            head.get("VersionId") != reference.version_id
            or head.get("ContentLength") != original.size
            or head.get("ObjectLockLegalHoldStatus") != "ON"
            or head.get("Metadata", {}).get("operation") != original.operation_id.hex
            or head.get("ChecksumType", "FULL_OBJECT") != "FULL_OBJECT"
            or head.get("ChecksumSHA256") != base64.b64encode(bytes.fromhex(original.sha256)).decode()
        ):
            raise RetentionUnavailable(
                "Exact version lacks the required original checksum, size or legal hold"
            )
