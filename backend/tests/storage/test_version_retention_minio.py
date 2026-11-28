# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""S3 retention port conformance on an isolated, source-pinned MinIO server."""

import asyncio
import hashlib
import json
from contextlib import ExitStack
from dataclasses import replace
from uuid import uuid4

import pytest
from koinon_storage.retention import OriginalIdentity, RetentionUnavailable

pytestmark = pytest.mark.integration


def adapter(stack, kind, bucket, config, fault=None):
    import boto3

    def lose_success(http_response, **kwargs):
        assert http_response.status_code == 200
        raise fault("Upload committed before delivery of its response")

    if kind == "structured":
        from flyquery.core.services.storage.adapters.s3 import S3ObjectStore

        native = S3ObjectStore(
            f"s3://{bucket}/native",
            config["endpoint_url"],
            config["aws_access_key_id"],
            config["aws_secret_access_key"],
        )
        if fault:
            native._session.register("after-call.s3.PutObject", lose_success)
    else:
        client = boto3.client("s3", **config)
        stack.callback(client.close)
        if fault:
            client.meta.events.register("after-call.s3.PutObject", lose_success)
        if kind == "canon":
            from flycanon.core.services.storage.s3 import S3ObjectStore

            native = S3ObjectStore(bucket, "native", client=client, owns_client=False)
        else:
            from koinon.storage.s3 import S3BlobStore
            from koinon.storage.settings import AttachmentStorageProfile

            native = S3BlobStore(
                AttachmentStorageProfile(backend="s3", s3_bucket=bucket, s3_prefix="native"),
                client=client,
                owns_client=False,
            )
    return native.retained_originals()


@pytest.mark.parametrize("kind", ["attachments", "canon", "structured"])
@pytest.mark.parametrize("fault", [ConnectionResetError, asyncio.CancelledError])
async def test_lost_put_response_and_unknown_commit_preserve_original_version(minio, kind, fault):
    from botocore.exceptions import ClientError

    client, config = minio
    data = b"fixture from a mixed folder"
    original = OriginalIdentity(uuid4(), "folder/item.pdf", len(data), hashlib.sha256(data).hexdigest())
    bucket = "retained-bucket"
    error = asyncio.CancelledError if fault is asyncio.CancelledError else RetentionUnavailable
    with ExitStack() as first, pytest.raises(error) as lost:
        await adapter(first, kind, bucket, config, fault=fault).create(original, data)
    if fault is ConnectionResetError:
        assert isinstance(lost.value.__cause__, ConnectionResetError)

    with ExitStack() as second:
        resumed = adapter(second, kind, bucket, config)
        ref = await resumed.recover(original)
        exact = {"Bucket": bucket, "Key": ref.key, "VersionId": ref.version_id}
        assert ref.version_id and ref.version_id != "null"
        assert client.get_object_legal_hold(**exact)["LegalHold"]["Status"] == "ON"
        response = client.get_object(**exact)
        with response["Body"] as stream:
            assert stream.read() == data
        with pytest.raises(RetentionUnavailable):
            await resumed.recover(replace(original, sha256="0" * 64))

    # The application may restart repeatedly while waiting for primary commit.
    # A newer current version or a delete marker cannot replace the held original.
    client.put_object(Bucket=bucket, Key=ref.key, Body=b"later bytes")
    client.delete_object(Bucket=bucket, Key=ref.key)
    with pytest.raises(ClientError):
        client.delete_object(**exact)
    with ExitStack() as third:
        restarted = adapter(third, kind, bucket, config)
        await restarted.verify(original, ref)
        assert await restarted.read(original, ref, max_bytes=len(data)) == data
        with pytest.raises(ValueError):
            await restarted.read(original, ref, max_bytes=len(data) - 1)
        with pytest.raises(RetentionUnavailable):
            await restarted.recover(original)
        with pytest.raises(RetentionUnavailable):
            await adapter(third, kind, "ordinary-bucket", config).create(original, data)
    assert client.list_object_versions(Bucket="ordinary-bucket").get("Versions", []) == []


async def test_worker_can_create_and_verify_without_delete_or_hold_release(minio):
    import boto3
    from botocore.exceptions import ClientError

    _, config = minio
    original = OriginalIdentity(uuid4(), "owned/document", 1, hashlib.sha256(b"A").hexdigest())
    with ExitStack() as stack:
        bucket = "retained-bucket"
        prefix = f"native/retained-originals/{original.operation_id.hex}/"
        resource = f"arn:aws:s3:::{bucket}/{prefix}*"
        policy = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": ["s3:GetObjectVersion", "s3:GetObject", "s3:GetObjectLegalHold"],
                    "Resource": resource,
                },
                {
                    "Effect": "Allow",
                    "Action": ["s3:PutObject", "s3:PutObjectLegalHold"],
                    "Resource": resource,
                    "Condition": {"StringEquals": {"s3:object-lock-legal-hold": "ON"}},
                },
                {
                    "Effect": "Allow",
                    "Action": "s3:ListBucketVersions",
                    "Resource": f"arn:aws:s3:::{bucket}",
                    "Condition": {"StringLike": {"s3:prefix": prefix + "*"}},
                },
            ],
        }
        sts = boto3.client("sts", **config)
        stack.callback(sts.close)
        credentials = sts.assume_role(
            RoleArn="arn:aws:iam::123456789012:role/retained-writer",
            RoleSessionName="retained-writer",
            DurationSeconds=900,
            Policy=json.dumps(policy),
        )["Credentials"]
        limited = {
            **config,
            "aws_access_key_id": credentials["AccessKeyId"],
            "aws_secret_access_key": credentials["SecretAccessKey"],
            "aws_session_token": credentials["SessionToken"],
        }
        worker = adapter(stack, "canon", bucket, limited)
        ref = await worker.create(original, b"A")
        assert await worker.recover(original) == ref
        assert await worker.read(original, ref, max_bytes=1) == b"A"
        api = boto3.client("s3", **limited)
        stack.callback(api.close)
        args = {"Bucket": ref.namespace, "Key": ref.key, "VersionId": ref.version_id}
        for function in (
            lambda: api.put_object_legal_hold(**args, LegalHold={"Status": "OFF"}),
            lambda: api.delete_object(**args),
            lambda: api.put_object(Bucket=bucket, Key=ref.key, Body=b"unprotected"),
        ):
            with pytest.raises(ClientError) as denied:
                function()
            assert denied.value.response["Error"]["Code"] == "AccessDenied"
        await worker.verify(original, ref)


@pytest.mark.parametrize("kind", ["attachments", "canon", "structured"])
async def test_file_transport_creates_and_replays_pinned_bytes_in_admitted_scratch(minio, tmp_path, kind):
    _, config = minio
    source = tmp_path / "input"
    chunk = bytes(range(256)) * 256
    digest = hashlib.sha256()
    with source.open("wb") as stream:
        for _ in range(17):
            stream.write(chunk)
            digest.update(chunk)
    original = OriginalIdentity(uuid4(), "folder/table.parquet", source.stat().st_size, digest.hexdigest())
    with ExitStack() as first:
        store = adapter(first, kind, "retained-bucket", config)
        with pytest.raises(ValueError):
            await store.create_file(replace(original, sha256="1" * 64), source)
        ref = await store.create_file(original, source)
    source.unlink()
    with ExitStack() as second:
        store = adapter(second, kind, "retained-bucket", config)
        assert await store.recover(original) == ref
        with pytest.raises(ValueError):
            await store.read_file(original, ref, source, max_bytes=original.size - 1)
        assert not source.exists()
        await store.read_file(original, ref, source, max_bytes=original.size)
        with source.open("rb") as result:
            assert hashlib.file_digest(result, "sha256").hexdigest() == original.sha256
        with pytest.raises(FileExistsError):
            await store.read_file(original, ref, source, max_bytes=original.size)
        assert source.stat().st_size == original.size
