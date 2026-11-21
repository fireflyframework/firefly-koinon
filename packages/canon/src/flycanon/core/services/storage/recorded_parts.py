# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""S3 provider receipts for Canon artifacts on operator-identified storage."""

import json
import re
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from koinon_storage.cloud import ObjectIntegrityError
from koinon_storage.files import FILE_CHUNK_BYTES, StoredObjectReference, VerifiedSink


def concrete_version(version):
    return (
        isinstance(version, str) and 1 <= len(version) <= 2048 and version != "null" and version.isprintable()
    )


def require_compliance(response, until):
    expiry = response.get("ObjectLockRetainUntilDate")
    if (
        response.get("ObjectLockMode") != "COMPLIANCE"
        or not isinstance(expiry, datetime)
        or expiry.tzinfo is None
        or expiry <= datetime.now(UTC)
        or (until is not None and (until.tzinfo is None or expiry <= until))
    ):
        raise ObjectIntegrityError("Storage has no sufficient immutable retention for this version")


class RecordedS3Route:
    def __init__(self, client, bucket, prefix, version, digest):
        if (
            not concrete_version(version)
            or not isinstance(digest, str)
            or not re.fullmatch("[a-f0-9]{64}", digest)
        ):
            raise ValueError("Supply both the installation marker version and its SHA256")
        self.client, self.bucket = client, bucket
        self.marker_key = "/".join(filter(None, (prefix, ".koinon/installation")))
        self.version, self.digest = version, digest
        self.identity = sha256(
            json.dumps(
                [
                    "canon.s3.installation.v1",
                    client.meta.endpoint_url,
                    client.meta.region_name,
                    bucket,
                    prefix,
                    self.marker_key,
                    version,
                    digest,
                ],
                separators=(",", ":"),
            ).encode()
        ).hexdigest()

    def check_installation(self, until=None):
        response = self.client.get_object(Bucket=self.bucket, Key=self.marker_key)
        with response["Body"] as stream:
            if response.get("VersionId") != self.version or not 1 <= response["ContentLength"] <= 1024:
                raise ObjectIntegrityError("Storage installation marker differs")
            require_compliance(response, until)
            content = stream.read(1025)
        if sha256(content).hexdigest() != self.digest:
            raise ObjectIntegrityError("Storage installation marker digest differs")
        try:
            data = json.loads(content)
            installation = str(UUID(data["installation"]))
        except (ValueError, TypeError, AttributeError, KeyError) as error:
            raise ObjectIntegrityError("Invalid storage installation marker") from error
        if (
            not isinstance(data, dict)
            or set(data) != {"account", "installation"}
            or not (
                isinstance(data["account"], str)
                and 1 <= len(data["account"]) <= 128
                and data["account"].isprintable()
                and installation == data["installation"]
            )
        ):
            raise ObjectIntegrityError("Invalid account or installation identity in storage marker")

    def exact(self, key, reference):
        if (
            reference.store_identity != self.identity
            or reference.version_kind != "s3_version"
            or not concrete_version(reference.version)
        ):
            raise ObjectIntegrityError("Object reference belongs to another storage installation")
        return {"Bucket": self.bucket, "Key": key, "VersionId": reference.version}

    def verify(self, key, reference, until):
        args = self.exact(key, reference)
        self.check_installation(until)
        result = self.client.head_object(**args)
        if (
            result.get("VersionId") != reference.version
            or result.get("ContentLength") != reference.size_bytes
        ):
            raise ObjectIntegrityError("Object version differs from its writer receipt")
        require_compliance(result, until)

    def download(self, key, reference, path, max_bytes):
        if type(max_bytes) is not int or reference.size_bytes > max_bytes:
            raise ObjectIntegrityError("Object reference exceeds the read bound")
        args = self.exact(key, reference)
        self.check_installation()
        response = self.client.get_object(**args)
        with response["Body"] as stream:
            if (
                response.get("VersionId") != reference.version
                or response.get("ContentLength") != reference.size_bytes
            ):
                raise ObjectIntegrityError("Stored object differs from its provider receipt")
            path = Path(path)
            with path.open("xb") as target:
                try:
                    sink = VerifiedSink(target, reference)
                    for chunk in iter(lambda: stream.read(FILE_CHUNK_BYTES), b""):
                        sink.write(chunk)
                    sink.finish()
                except BaseException:
                    path.unlink(missing_ok=True)
                    raise

    def write_receipt(self, key, data, result):
        version = result.get("VersionId")
        if not concrete_version(version):
            raise ObjectIntegrityError("Storage did not return a concrete version for this artifact")
        return StoredObjectReference(
            key, len(data), sha256(data).hexdigest(), self.identity, "s3_version", version
        )
