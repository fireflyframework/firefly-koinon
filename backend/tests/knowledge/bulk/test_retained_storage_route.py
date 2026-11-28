# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Recovery uses the same storage route as the original admission."""

from contextlib import AsyncExitStack

import boto3
from pyfly.context import ApplicationContext
from pyfly.core import Config

from koinon.web.projection import register_product_package


async def test_restored_worker_detects_a_change_of_implicit_sdk_endpoint(monkeypatch):
    config = Config(
        {
            "koinon": {
                "process": {"role": "worker"},
                "storage": {
                    "retained-originals": {
                        "backend": "s3",
                        "s3_region": "us-east-1",
                        "s3_bucket": "private-store",
                    }
                },
            }
        }
    )
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "fixture")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "fixture")
    fingerprints = []
    async with AsyncExitStack() as stack:
        for endpoint in ("http://127.0.0.1:9000", "http://127.0.0.1:9001"):
            monkeypatch.setenv("AWS_ENDPOINT_URL_S3", endpoint)
            monkeypatch.setattr(boto3, "DEFAULT_SESSION", None)
            context = ApplicationContext(config)
            register_product_package(context, "koinon.storage", controllers=False)
            assert context.contains_bean("storage.retained_originals")
            store = context.get_bean_by_name("storage.retained_originals")
            stack.push_async_callback(store.close)
            route, _ = await store.open()
            fingerprints.append(route)
    assert fingerprints[0] != fingerprints[1]
