# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise the worker's retained-original qualification through its configured object store."""

from uuid import uuid4

import pytest
from koinon_storage.retention import RetentionUnavailable

from koinon.installation.retention_qualification import qualify_retention

pytestmark = pytest.mark.integration


async def test_restarted_worker_recovers_one_held_version_and_observes_hold_loss(managed_originals, minio):
    admin, _ = minio
    operation = uuid4()
    resource = managed_originals().resource
    route, _ = await resource.open()
    created = await qualify_retention(resource, operation, route, create=True)
    assert created.created_now
    restarted = managed_originals().resource
    recovered = await qualify_retention(restarted, operation, route)
    assert recovered.reference == created.reference
    assert recovered.route_sha256 == route
    assert not recovered.created_now
    checked = await qualify_retention(restarted, operation, route, reference=recovered.reference)
    assert checked == recovered
    ref = checked.reference
    versions = admin.list_object_versions(Bucket=ref.namespace, Prefix=ref.key)["Versions"]
    assert [version["VersionId"] for version in versions] == [ref.version_id]
    admin.put_object_legal_hold(
        Bucket=ref.namespace, Key=ref.key, VersionId=ref.version_id, LegalHold={"Status": "OFF"}
    )
    with pytest.raises(RetentionUnavailable):
        await qualify_retention(restarted, operation, route, reference=ref)


async def test_route_change_and_missing_reservation_do_not_create_an_object(managed_originals, minio):
    admin, _ = minio
    resource = managed_originals().resource
    route, _ = await resource.open()
    prefix = resource.settings.s3_prefix + "/"
    operation = uuid4()
    with pytest.raises(RetentionUnavailable):
        await qualify_retention(resource, operation, "0" * 64, create=True)
    with pytest.raises(RetentionUnavailable):
        await qualify_retention(resource, operation, route)
    assert not admin.list_object_versions(Bucket="retained-bucket", Prefix=prefix).get("Versions")
