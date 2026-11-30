# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Shared managed-storage fixtures for backend integration tests."""

import base64
import os
import secrets
import subprocess
from contextlib import ExitStack
from pathlib import Path
from time import monotonic
from uuid import uuid4

import pytest


@pytest.fixture(scope="module")
def minio():
    image = os.environ.get("FLYQUERY_TEST_MINIO_IMAGE")
    import boto3
    from botocore.config import Config

    user, password = uuid4().hex, secrets.token_urlsafe(32)
    env = {
        **os.environ,
        "MINIO_ROOT_USER": user,
        "MINIO_ROOT_PASSWORD": password,
        "MINIO_KMS_SECRET_KEY": "integration:" + base64.b64encode(secrets.token_bytes(32)).decode(),
    }
    with ExitStack() as stack:
        if not image:
            image = f"koinon-retention-fixture:{uuid4().hex}"
            recipe = Path(__file__).resolve().parents[2] / "packages/structured/tests/integration/minio"
            subprocess.run(
                ["docker", "build", "--quiet", "--tag", image, str(recipe)], check=True, timeout=900
            )
            stack.callback(
                subprocess.run,
                ["docker", "image", "rm", "--no-prune", image],
                check=True,
                stdout=subprocess.DEVNULL,
                timeout=30,
            )
        instance = subprocess.check_output(
            [
                "docker",
                "run",
                "--detach",
                "--publish",
                "127.0.0.1::9000",
                "--env",
                "MINIO_ROOT_USER",
                "--env",
                "MINIO_ROOT_PASSWORD",
                "--env",
                "MINIO_KMS_SECRET_KEY",
                image,
                "server",
                "/data",
            ],
            env=env,
            text=True,
            timeout=60,
        ).strip()
        # Image deletion must wait for the stopped container to release its reference.
        stack.callback(
            subprocess.run,
            ["docker", "container", "rm", "--volumes", instance],
            check=True,
            stdout=subprocess.DEVNULL,
            timeout=30,
        )
        stack.callback(
            subprocess.run,
            ["docker", "stop", "--time", "1", instance],
            check=True,
            stdout=subprocess.DEVNULL,
            timeout=30,
        )
        port = subprocess.check_output(
            ["docker", "port", instance, "9000/tcp"], text=True, timeout=10
        ).strip()
        assert port.startswith("127.0.0.1:")
        config = dict(
            endpoint_url="http://" + port,
            region_name="us-east-1",
            aws_access_key_id=user,
            aws_secret_access_key=password,
            config=Config(connect_timeout=2, read_timeout=3, retries={"total_max_attempts": 2}),
        )
        client = boto3.client("s3", **config)
        stack.callback(client.close)
        deadline = monotonic() + 30
        while True:
            try:
                client.list_buckets()
                break
            except Exception:
                if monotonic() >= deadline:
                    raise
        client.create_bucket(Bucket="retained-bucket", ObjectLockEnabledForBucket=True)
        client.create_bucket(Bucket="ordinary-bucket")
        yield client, config


@pytest.fixture
async def managed_originals(minio, monkeypatch):
    """Recreate the worker's managed object store against a private per-test namespace."""
    from contextlib import AsyncExitStack

    import boto3

    from koinon.app import create_application
    from koinon.knowledge.bulk.retained_originals import RetainedSourceOriginals
    from koinon.storage.retained_originals import ManagedRetentionResource

    _, credentials = minio
    monkeypatch.setattr(boto3, "DEFAULT_SESSION", None)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", credentials["aws_access_key_id"])
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", credentials["aws_secret_access_key"])
    monkeypatch.delenv("AWS_SESSION_TOKEN", raising=False)
    config = {
        "koinon": {
            "legacy": {"enabled": False},
            "mcp": {"enabled": False},
            "security": {
                "issuer": "https://identity.invalid",
                "jwks_uri": "https://identity.invalid/keys",
                "client_id": "test-worker",
                "api_audience": "api",
                "authorization_uri": "https://identity.invalid/authorize",
                "token_uri": "https://identity.invalid/token",
                "redirect_uri": "http://127.0.0.1/callback",
            },
            "storage": {
                "retained-originals": {
                    "backend": "s3",
                    "s3_bucket": "retained-bucket",
                    "s3_prefix": uuid4().hex,
                    "s3_region": credentials["region_name"],
                    "s3_endpoint_url": credentials["endpoint_url"],
                }
            },
        }
    }
    async with AsyncExitStack() as stack:

        def open_store():
            context = create_application(config, role="worker").state.context
            stack.push_async_callback(context.get_bean(ManagedRetentionResource).close)
            return context.get_bean(RetainedSourceOriginals)

        yield open_store
