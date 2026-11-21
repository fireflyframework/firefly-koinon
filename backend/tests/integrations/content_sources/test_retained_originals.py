# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A folder source cannot publish without a verifiably retained original."""

from types import SimpleNamespace

import pytest
from pyfly.kernel import ConflictException, ServiceUnavailableException
from test_folder_sync_execution_postgres import (
    claim_native,
    dataset_native,
    document_native,
)
from test_folder_sync_execution_postgres import (
    empty_listing as empty_listing,
)
from test_folder_sync_execution_postgres import (
    lifecycle as lifecycle,
)
from test_folder_sync_execution_postgres import (
    mixed_intake as mixed_intake,
)
from test_folder_sync_execution_postgres import (
    producer as producer,
)
from test_folder_sync_execution_postgres import (
    review as review,
)
from test_folder_sync_execution_postgres import (
    source_database as source_database,
)
from test_folder_sync_execution_postgres import (
    source_files as source_files,
)
from test_folder_sync_execution_postgres import (
    source_sessions as source_sessions,
)

pytestmark = pytest.mark.integration


def _provider(instance):
    return SimpleNamespace(get=lambda: instance)


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed"], indirect=True)
async def test_source_processing_without_managed_retention_fails_before_native_commit(
    mixed_intake, source_database, tmp_path, monkeypatch
):
    current = await claim_native(mixed_intake)
    if current.lease.mode == "document":
        native, calls, _ = await document_native(current, source_database, tmp_path)
    else:
        native, calls, _ = await dataset_native(current, source_database, tmp_path, monkeypatch)
    with pytest.raises(ServiceUnavailableException) as failure:
        await native.execute(current.lease, current.content)
    assert failure.value.code == "SOURCE_RETENTION_REQUIRED"
    assert not calls
    assert (await native.inspect_committed(current.lease)).receipt is None


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed"], indirect=True)
async def test_worker_recovers_minio_version_after_lost_write_and_missing_staging(
    mixed_intake, source_database, tmp_path, monkeypatch, managed_originals, minio
):
    from botocore.client import BaseClient
    from koinon_storage.retention import RetentionTransportUnavailable

    from koinon.knowledge.bulk.execution import BulkExecutor
    from koinon.knowledge.bulk.native import NativeBulkIntake
    from koinon.knowledge.bulk.retained_originals import OriginalRetentionDeferred

    admin, _ = minio
    real_call = BaseClient._make_api_call
    held = []
    lose_reply = False

    def disconnect_after_put(client, operation, arguments):
        nonlocal lose_reply
        result = real_call(client, operation, arguments)
        if operation == "PutObject" and arguments.get("ObjectLockLegalHoldStatus") == "ON":
            held.append((arguments["Key"], result["VersionId"]))
            if lose_reply:
                lose_reply = False
                raise ConnectionResetError("Private store committed before its client received a reply")
        return result

    monkeypatch.setattr(BaseClient, "_make_api_call", disconnect_after_put)

    async def expired_staging(*args, **kwargs):
        pytest.fail("Recovery read the expired staging object")

    modes = []
    for _ in range(2):
        current = await claim_native(mixed_intake)
        lease = current.lease
        if lease.mode == "document":
            native, calls, _ = await document_native(current, source_database, tmp_path)
        else:
            native, calls, _ = await dataset_native(current, source_database, tmp_path, monkeypatch)
        if not modes:
            unsafe = managed_originals()
            unsafe.resource.settings.s3_endpoint_url = ""
            with monkeypatch.context() as changes:
                changes.setenv("AWS_ENDPOINT_URL_S3", "http://retention.invalid")
                native.retained = _provider(unsafe)
                with pytest.raises(ValueError, match="HTTPS"):
                    await native.execute(lease, current.content)
            with source_database[2].connect() as db:
                assert (
                    db.exec_driver_sql(
                        "SELECT count(*) FROM koinon_content_original_reservations r "
                        "JOIN koinon_content_imports i ON i.id=r.attempt_id WHERE i.intake_item_id=%s",
                        (lease.item_id,),
                    ).scalar_one()
                    == 0
                )
        first_store = managed_originals()
        native.retained = _provider(first_store)
        lose_reply = True
        with pytest.raises(OriginalRetentionDeferred) as deferred:
            await native.execute(lease, current.content)
        assert isinstance(deferred.value.__cause__, RetentionTransportUnavailable)
        assert not calls
        damaged = current.content[:-1] + bytes([current.content[-1] ^ 1])
        with pytest.raises(ConflictException) as mismatch:
            await native.execute(lease, damaged)
        assert mismatch.value.code == "SOURCE_RETENTION_CHANGED"
        assert not calls
        key, version = held[-1]
        assert (
            admin.get_object_legal_hold(Bucket="retained-bucket", Key=key, VersionId=version)["LegalHold"][
                "Status"
            ]
            == "ON"
        )
        wrong_store = managed_originals()
        wrong_store.resource.settings.s3_endpoint_url = "http://127.0.0.1:1"
        native.retained = _provider(wrong_store)
        with pytest.raises(ConflictException) as changed_route:
            await native.execute(lease, current.content)
        assert changed_route.value.code == "SOURCE_RETENTION_CHANGED"
        assert not calls
        new_store = managed_originals()
        restarted = NativeBulkIntake(
            native.facades, current.files.records, current.queue, _provider(new_store)
        )
        executor = BulkExecutor(current.queue, current.files.storage, _provider(restarted))
        monkeypatch.setattr(current.files.storage, "read_file", expired_staging)
        monkeypatch.setattr(current.files.storage, "read", expired_staging)
        await executor.execute(lease)
        with source_database[2].connect() as db:
            assert db.exec_driver_sql(
                "SELECT j.status, v.key, v.version_id, v.namespace "
                "FROM lattice_jobs j JOIN koinon_content_imports i ON i.intake_item_id=%s "
                "JOIN koinon_content_original_versions v ON v.attempt_id=i.id WHERE j.id=%s",
                (lease.item_id, lease.job_id),
            ).one() == ("succeeded", key, version, "retained-bucket")
        assert calls
        modes.append(lease.mode)
    assert set(modes) == {"document", "dataset"}
    assert len(held) == 2


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed"], indirect=True)
@pytest.mark.parametrize("change", ["revoke_membership", "delete_source_object"])
async def test_loss_of_authority_after_held_upload_leaves_no_version_binding_or_native_work(
    mixed_intake, source_database, tmp_path, monkeypatch, managed_originals, minio, change
):
    from botocore.client import BaseClient

    from koinon.catalog.errors import AccessDenied

    current = await claim_native(mixed_intake)
    lease = current.lease
    if lease.mode == "document":
        native, calls, _ = await document_native(current, source_database, tmp_path)
    else:
        native, calls, _ = await dataset_native(current, source_database, tmp_path, monkeypatch)
    store = managed_originals()
    native.retained = _provider(store)
    real_call = BaseClient._make_api_call
    held = []

    def remove_authority_after_put(client, operation, arguments):
        result = real_call(client, operation, arguments)
        if operation == "PutObject" and arguments.get("ObjectLockLegalHoldStatus") == "ON":
            held.append((arguments["Key"], result["VersionId"]))
            with source_database[2].begin() as db:
                if change == "delete_source_object":
                    changed = db.exec_driver_sql(
                        "UPDATE koinon_content_objects o SET state='deleted' FROM koinon_content_imports i "
                        "WHERE o.id=i.object_id AND i.tenant_id=%s AND i.intake_item_id=%s",
                        (lease.tenant_id, lease.item_id),
                    )
                else:
                    changed = db.exec_driver_sql(
                        "UPDATE lattice_memberships SET role='viewer' WHERE subject=%s AND tenant_id=%s",
                        (lease.subject, lease.tenant_id),
                    )
                assert changed.rowcount == 1
        return result

    monkeypatch.setattr(BaseClient, "_make_api_call", remove_authority_after_put)
    with pytest.raises((AccessDenied, ConflictException)):
        await native.execute(lease, current.content)
    assert not calls
    ((key, version),) = held
    admin, _ = minio
    assert (
        admin.get_object_legal_hold(Bucket="retained-bucket", Key=key, VersionId=version)["LegalHold"][
            "Status"
        ]
        == "ON"
    )
    with source_database[2].connect() as db:
        assert (
            db.exec_driver_sql(
                "SELECT r.attempt_id, v.version_id FROM koinon_content_original_reservations r "
                "JOIN koinon_content_imports i ON i.id=r.attempt_id "
                "LEFT JOIN koinon_content_original_versions v ON v.attempt_id=r.attempt_id "
                "WHERE i.intake_item_id=%s",
                (lease.item_id,),
            )
            .one()
            .version_id
            is None
        )


async def test_verifier_can_only_read_an_existing_retained_version(minio, tmp_path, monkeypatch):
    from hashlib import sha256
    from uuid import uuid4

    from koinon_storage.retention import OriginalIdentity
    from pyfly.core import Config

    from koinon.storage.retained_originals import ManagedRetentionResource

    _, credentials = minio
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", credentials["aws_access_key_id"])
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", credentials["aws_secret_access_key"])
    monkeypatch.delenv("AWS_SESSION_TOKEN", raising=False)
    storage = {"retained-originals": {
        "backend": "s3", "s3_bucket": "retained-bucket", "s3_prefix": uuid4().hex,
        "s3_region": credentials["region_name"], "s3_endpoint_url": credentials["endpoint_url"],
    }}

    def resource(role):
        return ManagedRetentionResource(Config({"koinon": {"process": {"role": role}, "storage": storage}}))

    claimed, verifier, api = (resource(role) for role in ("claimed", "folder_verifier", "api"))
    try:
        route, writer = await claimed.open()
        content = b"retained original"
        identity = OriginalIdentity(uuid4(), "versioned/source", len(content), sha256(content).hexdigest())
        version = await writer.create(identity, content)
        reader_route, reader = await verifier.open_reader()
        assert reader_route == route
        assert not hasattr(reader, "create") and not hasattr(reader, "create_file")
        await reader.verify(identity, version)
        destination = tmp_path / "verified"
        await reader.read_file(identity, version, destination, max_bytes=identity.size)
        assert destination.read_bytes() == content
        for operation in (verifier.open, api.open, api.open_reader):
            with pytest.raises(ServiceUnavailableException):
                await operation()
    finally:
        for value in (claimed, verifier, api):
            await value.close()
