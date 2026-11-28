# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Canon creates pinned file originals through its identified S3 storage route."""

import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

import pytest
from flycanon.core.services.storage.s3 import S3ObjectStore
from koinon_storage.cloud import ObjectCollisionError

pytestmark = pytest.mark.integration


async def test_file_create_replays_only_identical_content_and_reads_the_exact_version(minio, tmp_path):
    client, _ = minio
    bucket, prefix = "retained-bucket", uuid4().hex
    marker = json.dumps({"account": "test", "installation": str(uuid4())}).encode()
    until = datetime.now(UTC) + timedelta(days=1)
    client.put_object_lock_configuration(
        Bucket=bucket,
        ObjectLockConfiguration={
            "ObjectLockEnabled": "Enabled",
            "Rule": {"DefaultRetention": {"Mode": "COMPLIANCE", "Days": 2}},
        },
    )
    version = client.put_object(Bucket=bucket, Key=f"{prefix}/.koinon/installation", Body=marker)["VersionId"]
    store = S3ObjectStore(
        bucket,
        prefix,
        client=client,
        owns_client=False,
        installation_version=version,
        installation_sha256=sha256(marker).hexdigest(),
    )
    source = tmp_path / "input"
    content = b"original PDF"
    source.write_bytes(content)
    key = "folder/original"
    args = {"Bucket": bucket, "Key": f"{prefix}/{key}"}
    try:
        reference = await store.create_file(key, source, "application/pdf")
        assert reference.sha256 == sha256(content).hexdigest()
        version_data = client.head_object(**args, VersionId=reference.version)
        assert version_data["ContentType"] == "application/pdf"
        assert version_data["ObjectLockRetainUntilDate"] > until
        await store.verify_recorded_version(reference, until=until)
        assert await store.create_file(key, source) == reference
        source.write_bytes(b"differentPDF")
        with pytest.raises(ObjectCollisionError):
            await store.create_file(key, source)
        versions = client.list_object_versions(Bucket=bucket, Prefix=args["Key"])["Versions"]
        assert [v["VersionId"] for v in versions] == [reference.version]
        client.put_object(**args, Body=b"new current version")
        target = tmp_path / "download"
        await store.download_file(reference, target, max_bytes=len(content))
        assert target.read_bytes() == content
    finally:
        await store.close()


async def test_missing_installation_prevents_pinned_create_and_preserves_ordinary_writes(minio, tmp_path):
    from botocore.exceptions import ClientError
    from koinon_storage.cloud import ObjectIntegrityError

    client, _ = minio
    bucket, prefix = "retained-bucket", uuid4().hex
    source = tmp_path / "input"
    source.write_bytes(b"original")
    unmarked = S3ObjectStore(bucket, prefix, client=client, owns_client=False)
    missing = S3ObjectStore(
        bucket,
        prefix,
        client=client,
        owns_client=False,
        installation_version="missing",
        installation_sha256="0" * 64,
    )
    try:
        with pytest.raises(ObjectIntegrityError, match="identified storage installation"):
            await unmarked.create_file("document", source)
        with pytest.raises(ClientError) as absent:
            await missing.create_file("document", source)
        assert absent.value.response["Error"]["Code"] == "NoSuchKey"
        assert not client.list_object_versions(Bucket=bucket, Prefix=prefix + "/").get("Versions")
        await unmarked.put("ordinary", b"ordinary")
        assert await unmarked.get("ordinary") == b"ordinary"
    finally:
        await unmarked.close()
        await missing.close()


async def test_configured_file_size_limit_rejects_before_upload(minio, tmp_path, monkeypatch):
    import boto3
    from flycanon.config import CanonSettings
    from flycanon.core.services.storage.factory import build_object_store
    from koinon_storage.cloud import ObjectTooLargeError

    client, config = minio
    monkeypatch.setattr(boto3, "DEFAULT_SESSION", None)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", config["aws_access_key_id"])
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", config["aws_secret_access_key"])
    monkeypatch.delenv("AWS_SESSION_TOKEN", raising=False)
    bucket, prefix = "retained-bucket", uuid4().hex
    store = build_object_store(
        CanonSettings(
            object_store_backend="s3",
            object_store_s3_bucket=bucket,
            object_store_s3_prefix=prefix,
            object_store_s3_endpoint_url=config["endpoint_url"],
            object_store_s3_region=config["region_name"],
            object_store_s3_installation_version="unused",
            object_store_s3_installation_sha256="0" * 64,
            object_store_max_object_bytes=5,
        )
    )
    source = tmp_path / "input"
    source.write_bytes(b"too big")
    try:
        with pytest.raises(ObjectTooLargeError):
            await store.create_file("document", source)
        assert not client.list_object_versions(Bucket=bucket, Prefix=prefix + "/").get("Versions")
    finally:
        await store.close()
