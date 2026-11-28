# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bulk uses the shared create-only SDK transport and retains profile identity."""

import asyncio
import importlib.util
import threading
from hashlib import sha256
from pathlib import Path

import pytest
from pyfly.core import Config
from pyfly.kernel import ConflictException, RateLimitException, ServiceUnavailableException

from koinon.knowledge.bulk.settings import BulkSettings
from koinon.knowledge.bulk.storage import BulkStorage
from koinon.storage.scratch import ScratchAdmission


@pytest.mark.parametrize("backend", ["azure", "gcs"])
async def test_two_independent_bulk_stores_read_same_immutable_object_without_shared_posix(backend):
    path = Path(__file__).resolve().parents[4] / "packages/storage/tests/test_cloud.py"
    spec = importlib.util.spec_from_file_location("bulk_sdk_protocol", path)
    protocol = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(protocol)
    client = protocol.AzureClient() if backend == "azure" else protocol.GcsClient()
    settings = BulkSettings(
        storage_backend=backend,
        azure_account_url="https://owned.blob.core.windows.net",
        azure_container="owned-private",
        azure_prefix="retained",
        gcs_bucket="owned-private",
        gcs_prefix="retained",
        storage_request_timeout_seconds=3,
    )
    first, second = (
        BulkStorage(settings, ScratchAdmission(Config({}))),
        BulkStorage(settings, ScratchAdmission(Config({}))),
    )
    first.configured().native._client = client
    second.configured().native._client = client
    await first.put("bulk/attempt.blob", b"original", sha256(b"original").hexdigest())
    assert (
        await second.read(
            "bulk/attempt.blob", 8, sha256(b"original").hexdigest(), storage_identity=first.identity()
        )
        == b"original"
    )
    with pytest.raises(OSError):
        await second.put("bulk/attempt.blob", b"changed!", sha256(b"changed!").hexdigest())
    assert client.objects["retained/bulk/attempt.blob"] == b"original"
    with pytest.raises(ConflictException) as moved:
        await second.read("bulk/attempt.blob", 8, sha256(b"original").hexdigest(), storage_identity="0" * 64)
    assert moved.value.code == "BULK_STORAGE_CHANGED"


async def test_local_attempt_is_create_only_and_cannot_replace_retained_bytes(tmp_path):
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    storage = BulkStorage(BulkSettings(storage_root=str(root)), ScratchAdmission(Config({})))
    await storage.put("bulk/attempt.blob", b"original", sha256(b"original").hexdigest())
    with pytest.raises(OSError):
        await storage.put("bulk/attempt.blob", b"changed!", sha256(b"changed!").hexdigest())
    assert await storage.read("bulk/attempt.blob", 8, sha256(b"original").hexdigest()) == b"original"


async def test_cancelled_shutdown_drains_admitted_writes_and_closes_one_client(monkeypatch):
    from google.cloud import storage as gcs

    path = Path(__file__).resolve().parents[4] / "packages/storage/tests/test_cloud.py"
    spec = importlib.util.spec_from_file_location("bulk_sdk_protocol", path)
    cloud_protocol = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cloud_protocol)
    loop = asyncio.get_running_loop()
    entered = {key: asyncio.Event() for key in ("one", "two")}
    release = threading.Event()
    clients, closed = [], []

    class Client(cloud_protocol.GcsClient):
        def __init__(self, **kwargs):
            super().__init__()
            clients.append(self)

        def close(self):
            closed.append(dict(self.objects))

    upload = cloud_protocol.GcsBlob.upload_from_string

    def hold_upload(blob, *args, **kwargs):
        loop.call_soon_threadsafe(entered[blob.name].set)
        if not release.wait(10):
            raise TimeoutError("Staging test did not release the admitted write")
        upload(blob, *args, **kwargs)

    monkeypatch.setattr(gcs, "Client", Client)
    monkeypatch.setattr(cloud_protocol.GcsBlob, "upload_from_string", hold_upload)
    settings = BulkSettings(
        storage_backend="gcs",
        gcs_bucket="owned-private",
        storage_request_timeout_seconds=3,
        max_local_storage_operations=2,
    )
    storage = BulkStorage(settings, ScratchAdmission(Config({})))
    digest = sha256(b"content").hexdigest()
    writers = [asyncio.create_task(storage.put(key, b"content", digest)) for key in entered]
    closing = None
    try:
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in entered.values())), 5)
        with pytest.raises(RateLimitException) as full:
            await storage.put("third", b"content", digest)
        assert full.value.code == "BULK_STORAGE_IO_LIMIT"
        writers[0].cancel()
        closing = asyncio.create_task(storage.close())
        await asyncio.sleep(0)
        with pytest.raises(ServiceUnavailableException) as draining:
            await storage.put("third", b"content", digest)
        assert draining.value.code == "BULK_STORAGE_DRAINING"
        closing.cancel()
        await asyncio.sleep(0)
        assert not closing.done() and not writers[0].done() and not closed
    finally:
        release.set()
        outcomes = await asyncio.gather(*writers, return_exceptions=True)
        if closing is not None:
            await asyncio.gather(closing, return_exceptions=True)
    assert isinstance(outcomes[0], asyncio.CancelledError) and outcomes[1] is None
    assert closing.cancelled()
    assert len(clients) == 1 and closed == [{"one": b"content", "two": b"content"}]
    await storage.close()
    assert len(closed) == 1
