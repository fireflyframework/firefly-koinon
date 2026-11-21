# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Opt-in local Canon ingestion study with a fixed document workload."""

import os

import pytest
from test_bulk_native import bulk as bulk
from test_bulk_pinned_postgres import bulk_schema_migrated as bulk_schema_migrated
from test_bulk_pinned_postgres import bulk_url as bulk_url

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("KOINON_WORKER_LOAD_STUDY") != "1", reason="explicit opt-in for the process load study"
    ),
]


@pytest.mark.parametrize(
    ("replicas", "tenants", "count"),
    [
        pytest.param(1, ("north", "south"), 12, id="r1-two-tenants"),
        pytest.param(2, ("north", "south"), 12, id="r2-two-tenants"),
        pytest.param(4, ("north", "south"), 12, id="r4-two-tenants"),
        pytest.param(4, ("north",), 12, id="r4-single-tenant"),
        pytest.param(2, ("north", "south"), 120, id="r2-two-tenants-120"),
        pytest.param(4, ("north", "south"), 120, id="r4-two-tenants-120"),
    ],
)
async def test_worker_load_preserves_every_native_document(
    bulk, bulk_url, tmp_path, replicas, tenants, count
):
    from worker_load_study import run_study

    report = await run_study(bulk, bulk_url, tmp_path, replicas, tenants=tenants, count=count)
    assert report["admitted"] == report["succeeded"] == report["native_versions"] == count
    assert report["unique_completions"] == report["unique_version_receipts"] == count
    assert report["max_attempts"] == 1
    assert 0 < report["sampled_peak_busy"] <= replicas
    assert 0 < report["sampled_peak_busy_per_tenant"] <= report["max_workers_per_tenant"]
    assert report["elapsed_seconds"] > 0 and report["throughput_per_second"] > 0


async def test_committed_version_survives_a_concurrent_catalog_writer(bulk, bulk_url, tmp_path):
    from worker_load_study import run_study

    result = await run_study(bulk, bulk_url, tmp_path, 1, tenants=("north",), count=1, contend=True)
    assert result["lock_refusals"] == 1
    assert result["succeeded"] == result["native_versions"] == result["unique_version_receipts"] == 1
    assert result["max_attempts"] == 1


async def test_workers_admit_new_batches_while_existing_documents_are_processing(bulk, bulk_url, tmp_path):
    from worker_load_study import run_study

    batches = int(os.environ.get("KOINON_WORKER_LOAD_BATCHES", "4"))
    assert 2 <= batches <= 50, "Choose between 2 and 50 successive groups of 20 documents"
    count = batches * 20
    report = await run_study(bulk, bulk_url, tmp_path, 2, count=count, batch_size=20)
    assert len(report["backlog_on_arrival"]) == batches - 1
    assert all(0 < backlog < 20 for backlog in report["backlog_on_arrival"])
    assert report["admitted"] == report["succeeded"] == report["unique_version_receipts"] == count
    assert report["max_attempts"] == 1
