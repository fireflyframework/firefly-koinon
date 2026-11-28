# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
import base64
import hashlib
from contextlib import asynccontextmanager
from dataclasses import replace
from uuid import uuid4

import pytest

from koinon_storage.retained_s3 import RetainedS3Originals
from koinon_storage.retention import OriginalIdentity, RetentionUnavailable

DATA = b"published original"


class Provider:
    def __init__(self):
        self.versions = {}
        self.calls = []
        self.lost_response = False

    @asynccontextmanager
    async def session(self):
        yield "https://s3.example.test", self.call, self.read

    async def read(self, arguments, size, sink):
        sink.write(DATA[::-1])

    async def call(self, method, **kw):
        self.calls.append(method)
        if method == "put_object":
            assert kw["IfNoneMatch"] == "*" and kw["ObjectLockLegalHoldStatus"] == "ON"
            assert kw["ChecksumSHA256"] == base64.b64encode(hashlib.sha256(kw["Body"]).digest()).decode()
            version = str(uuid4())
            self.versions[version] = {
                "VersionId": version,
                "ContentLength": len(kw["Body"]),
                "Metadata": kw["Metadata"],
                "ObjectLockLegalHoldStatus": kw["ObjectLockLegalHoldStatus"],
                "ChecksumSHA256": kw["ChecksumSHA256"],
            }
            if self.lost_response:
                raise TimeoutError()
            return {"VersionId": version}
        if method == "head_object":
            assert kw["ChecksumMode"] == "ENABLED"
            return self.versions[kw["VersionId"]]
        if method == "list_object_versions":
            return {"Versions": [{"Key": kw["Prefix"], "VersionId": v} for v in self.versions]}
        pytest.fail(f"Unexpected provider operation {method}")


@pytest.fixture
def binding():
    return OriginalIdentity(uuid4(), "document/revision", len(DATA), hashlib.sha256(DATA).hexdigest())


async def test_restart_recovers_ambiguous_write_and_rechecks_held_version(binding):
    provider = Provider()
    provider.lost_response = True
    store = RetainedS3Originals(provider.session, "test-bucket", "native")
    with pytest.raises(RetentionUnavailable):
        await store.create(binding, DATA)
    restarted = RetainedS3Originals(provider.session, "test-bucket", "native")
    reference = await restarted.recover(binding)
    await restarted.verify(binding, reference)
    assert provider.calls == ["put_object", "list_object_versions", "head_object", "head_object"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("VersionId", "null"),
        ("ContentLength", 0),
        ("ChecksumSHA256", "invalid"),
        ("ObjectLockLegalHoldStatus", "OFF"),
        ("Metadata", {}),
        ("ChecksumType", "COMPOSITE"),
    ],
)
async def test_service_evidence_must_match_original_and_hold(binding, field, value):
    provider = Provider()
    store = RetainedS3Originals(provider.session, "test-bucket", "native")
    reference = await store.create(binding, DATA)
    provider.versions[reference.version_id][field] = value
    with pytest.raises(RetentionUnavailable):
        await store.verify(binding, reference)


async def test_rejects_wrong_operation_store_and_bytes_before_admission(binding):
    provider = Provider()
    store = RetainedS3Originals(provider.session, "test-bucket", "native")
    with pytest.raises(ValueError):
        await store.create(binding, DATA[::-1])
    assert not provider.calls
    ref = await store.create(binding, DATA)
    for wrong in (
        replace(ref, namespace="another"),
        replace(ref, key="another"),
        replace(ref, endpoint="https://another.test"),
        replace(ref, version_id="null"),
    ):
        with pytest.raises(RetentionUnavailable):
            await store.verify(binding, wrong)
    with pytest.raises(RetentionUnavailable):
        await store.verify(replace(binding, operation_id=uuid4()), ref)
    assert provider.calls == ["put_object", "head_object"]


async def test_authorized_read_rejects_wrong_bytes_with_valid_head(binding):
    provider = Provider()
    store = RetainedS3Originals(provider.session, "test-bucket", "native")
    ref = await store.create(binding, DATA)
    with pytest.raises(RetentionUnavailable):
        await store.read(binding, ref, max_bytes=len(DATA))


async def test_failed_file_verification_removes_only_its_scratch_output(binding, tmp_path):
    provider = Provider()
    store = RetainedS3Originals(provider.session, "test-bucket", "native")
    ref = await store.create(binding, DATA)
    target = tmp_path / "original"
    with pytest.raises(RetentionUnavailable):
        await store.read_file(binding, ref, target, max_bytes=len(DATA))
    assert not target.exists()
    target.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        await store.read_file(binding, ref, target, max_bytes=len(DATA))
    assert target.read_bytes() == b"existing"


@pytest.mark.parametrize(
    "page",
    [
        {"IsTruncated": False, "Versions": [{"Key": "target", "VersionId": "held"}]},
        {"IsTruncated": False, "DeleteMarkers": [{"Key": "target", "VersionId": "removed"}]},
        {"IsTruncated": True},
    ],
)
async def test_initial_probe_refuses_prior_version_or_incomplete_history(binding, page):
    @asynccontextmanager
    async def session():
        async def call(method, **kwargs):
            assert method == "list_object_versions"
            return page

        yield "https://s3.example.test", call, None

    store = RetainedS3Originals(session, "test-bucket", "native")
    with pytest.raises(RetentionUnavailable):
        await store.require_empty(binding)
