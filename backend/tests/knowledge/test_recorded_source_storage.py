# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Historical Canon reads use exact retained versions through restricted storage credentials."""

import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

import boto3
import pytest
from botocore.exceptions import ClientError
from flycanon.core.services.storage.s3 import S3ObjectStore
from koinon_storage.cloud import ObjectIntegrityError

from tests.integrations.content_sources.test_source_migration_postgres import (
    source_database as source_database,
)

pytestmark = pytest.mark.integration


async def test_process_restart_keeps_written_version_and_checks_retention_on_minio(minio, tmp_path):
    admin, config = minio
    bucket, prefix = "retained-bucket", uuid4().hex
    until = datetime.now(UTC) + timedelta(days=2)
    marker = json.dumps({"account": "local-minio", "installation": str(uuid4())}).encode()
    binding = admin.put_object(
        Bucket=bucket,
        Key=f"{prefix}/.koinon/installation",
        Body=marker,
        ObjectLockMode="COMPLIANCE",
        ObjectLockRetainUntilDate=until,
    )
    route = dict(installation_version=binding["VersionId"], installation_sha256=sha256(marker).hexdigest())
    writer = S3ObjectStore(bucket, prefix, client=admin, owns_client=False, **route)
    key = "lineage/raw"
    body = b"original"
    reference = await writer.put_artifact(key, body, "text/plain")
    await writer.close()
    assert reference.version == admin.head_object(Bucket=bucket, Key=f"{prefix}/{key}")["VersionId"]
    args = {"Bucket": bucket, "Key": f"{prefix}/{key}", "VersionId": reference.version}
    policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": ["s3:GetObjectVersion", "s3:GetObjectRetention", "s3:GetObject"],
                "Resource": f"arn:aws:s3:::{bucket}/{prefix}/*",
            }
        ],
    }
    with closing(boto3.client("sts", **config)) as sts:
        credentials = sts.assume_role(
            RoleArn="arn:aws:iam::123456789012:role/document-reader",
            RoleSessionName="document-reader",
            Policy=json.dumps(policy),
            DurationSeconds=900,
        )["Credentials"]
    limited = {
        **config,
        "aws_access_key_id": credentials["AccessKeyId"],
        "aws_secret_access_key": credentials["SecretAccessKey"],
        "aws_session_token": credentials["SessionToken"],
    }
    with closing(boto3.client("s3", **limited)) as api:
        reader = S3ObjectStore(bucket, prefix, client=api, owns_client=False, **route)
        with pytest.raises(ClientError) as denied:
            api.delete_object(**args)
        assert denied.value.response["Error"]["Code"] == "AccessDenied"
        with pytest.raises(ObjectIntegrityError):
            await reader.verify_recorded_version(reference, until=datetime.now(UTC) + timedelta(minutes=2))
        admin.put_object_retention(**args, Retention={"Mode": "COMPLIANCE", "RetainUntilDate": until})
        await reader.verify_recorded_version(reference, until=datetime.now(UTC) + timedelta(minutes=2))
        with pytest.raises(ObjectIntegrityError):
            await reader.verify_recorded_version(reference, until=until + timedelta(seconds=1))
        target = tmp_path / "exact"
        admin.put_object(Bucket=bucket, Key=f"{prefix}/{key}", Body=b"replacement")
        await reader.download_file(reference, target, max_bytes=100)
        assert target.read_bytes() == body
        other = S3ObjectStore(
            bucket,
            prefix,
            client=api,
            owns_client=False,
            installation_version=route["installation_version"],
            installation_sha256="0" * 64,
        )
        with pytest.raises(ObjectIntegrityError):
            await other.verify_recorded_version(reference, until=datetime.now(UTC) + timedelta(minutes=2))
        replacement = admin.put_object(
            Bucket=bucket,
            Key=f"{prefix}/.koinon/installation",
            Body=marker,
            ObjectLockMode="COMPLIANCE",
            ObjectLockRetainUntilDate=until,
        )
        assert replacement["VersionId"] != route["installation_version"]
        with pytest.raises(ObjectIntegrityError):
            await reader.verify_recorded_version(reference, until=datetime.now(UTC) + timedelta(minutes=2))
        await reader.close()
        await other.close()


def test_ordinary_role_locks_selected_source_and_refuses_restored_epoch(
    source_database, tmp_path, monkeypatch
):
    import psycopg
    from flycanon.models.entities.source import SourceRow

    from tests.integrations.content_sources.test_source_migration_postgres import process_role_urls

    target, _, engine = source_database
    with process_role_urls(target, tmp_path, monkeypatch) as roles:
        url = roles["KOINON_CANON_DATABASE_URL"].set(drivername="postgresql")
        with engine.begin() as conn:
            conn.execute(
                SourceRow.__table__.insert().values(
                    id="part-source",
                    tenant_id="retained",
                    workspace_id="workspace",
                    filename="test.txt",
                    kind="text",
                    status="ingested",
                    content_sha256="a" * 64,
                )
            )
        with (
            psycopg.connect(url.render_as_string(hide_password=False)) as reader,
            psycopg.connect(target.render_as_string(hide_password=False)) as writer,
        ):
            t, w, s = "retained", "workspace", "part-source"
            installation, truncations, epoch = writer.execute(
                "SELECT installation,truncations,epoch FROM canon_revision.predicate_store "
                "CROSS JOIN canon_revision.document_content_epochs "
                "WHERE tenant_id=%s AND workspace_id=%s AND source_id=%s",
                (t, w, s),
            ).fetchone()
            params = (t, w, s, installation, epoch, truncations)
            check = "SELECT public.canon_lock_recorded_part(%s,%s,%s,%s,%s,%s)"
            assert not reader.execute(check, params).fetchone()[0]
            reader.execute(
                "SELECT set_config('app.tenant_id',%s,true),set_config('app.workspace_id',%s,true)", (t, w)
            )
            assert reader.execute(check, params).fetchone()[0]
            writer.execute("SET LOCAL lock_timeout='150ms'")
            with pytest.raises(psycopg.errors.LockNotAvailable):
                writer.execute("UPDATE canon_sources SET status='pending' WHERE id=%s", (s,))
            writer.rollback()
            reader.commit()
            for status in ("pending", "ingested"):
                writer.execute("UPDATE canon_sources SET status=%s WHERE id=%s", (status, s))
            writer.commit()
            reader.execute(
                "SELECT set_config('app.tenant_id',%s,true),set_config('app.workspace_id',%s,true)", (t, w)
            )
            assert not reader.execute(check, params).fetchone()[0]


def test_native_release_guard_holds_only_the_selected_principals(source_database, tmp_path, monkeypatch):
    import psycopg

    from koinon.catalog.entities import Membership
    from tests.integrations.content_sources.test_source_migration_postgres import process_role_urls

    target, _, engine = source_database
    with process_role_urls(target, tmp_path, monkeypatch) as roles:
        with engine.begin() as conn:
            for subject in ("owner", "unrelated"):
                conn.execute(
                    Membership.__table__.insert().values(
                        id=subject, tenant_id="retained", subject=subject, role="admin", active=True
                    )
                )
        url = roles["KOINON_CANON_DATABASE_URL"].set(drivername="postgresql")
        args = ("retained", "owner", "owner", None)
        observe = "SELECT public.koinon_recorded_part_authority(%s,%s,%s,%s)"
        hold = "SELECT public.koinon_hold_recorded_part_authority(%s,%s,%s,%s)"
        with (
            psycopg.connect(url.render_as_string(hide_password=False)) as reader,
            psycopg.connect(target.render_as_string(hide_password=False)) as writer,
        ):
            reader.execute("SELECT set_config('app.tenant_id','retained',true)")
            before = reader.execute(observe, args).fetchone()[0]
            assert reader.execute(hold, args).fetchone() == (True,)
            writer.execute("SET LOCAL lock_timeout='150ms'")
            writer.execute("UPDATE lattice_memberships SET active=false WHERE id='unrelated'")
            writer.commit()
            assert reader.execute(observe, args).fetchone()[0] == before
            writer.execute("SET LOCAL lock_timeout='150ms'")
            with pytest.raises(psycopg.errors.LockNotAvailable):
                writer.execute("UPDATE lattice_memberships SET active=false WHERE id='owner'")
            writer.rollback()
            reader.commit()
            for active in (False, True):
                writer.execute("UPDATE lattice_memberships SET active=%s WHERE id='owner'", (active,))
                writer.commit()
            reader.execute("SELECT set_config('app.tenant_id','retained',true)")
            assert reader.execute(observe, args).fetchone()[0] != before
            epochs_oid = writer.execute(
                "SELECT 'koinon_recorded.authority_epochs'::regclass::oid"
            ).fetchone()[0]
            assert not reader.execute(
                "SELECT has_table_privilege(current_user,%s::oid,'INSERT')", (epochs_oid,)
            ).fetchone()[0]
