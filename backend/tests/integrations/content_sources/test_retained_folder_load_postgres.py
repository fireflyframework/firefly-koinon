# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Qualify a paused dataset folder using the original bulk admission and worker limits.

From the repository root, supply KOINON_CONTENT_SOURCES_TEST_PG_URL for an owned
loopback PostgreSQL database, Docker for MinIO, and run:

    KOINON_RETAINED_FOLDER_LOAD=control backend/.venv/bin/python -m pytest -qs \
        backend/tests/integrations/content_sources/test_retained_folder_load_postgres.py
    KOINON_RETAINED_FOLDER_LOAD=1025 backend/.venv/bin/python -m pytest -qs \
        backend/tests/integrations/content_sources/test_retained_folder_load_postgres.py

The control uses five files and two-item API pages. Both sizes exercise the same
Drive adapter, native CSV/XLSX parsers, retained store, verifier and policy APIs.
Budget roughly 2.5 to 5 hours locally, extrapolated from 463 s to ingest 31 XLSX
files and 51 s to verify 32. The mixed-format full run reports its own timings.
"""

import asyncio
import hashlib
import os
from contextlib import asynccontextmanager, closing
from dataclasses import replace
from time import monotonic
from types import SimpleNamespace

import pytest
import test_connection_lifecycle
from provider_http_fixture import WORKBOOK, Entry
from provider_http_fixture import provider_http as provider_http
from pyfly.session.ports.outbound import SessionStore
from test_adoption_verifier_native import verification_logins
from test_adoption_verifier_publication import verifier_clients
from test_connection_lifecycle import lifecycle as lifecycle
from test_folder_activation_journey_postgres import activation_request, public_client
from test_folder_activation_journey_postgres import folder_process as folder_process
from test_folder_activation_journey_postgres import folder_roles as folder_roles
from test_mapping_review import review as review
from test_paused_folder_upgrade_postgres import CALLER, command, request_json, workbook_bytes, worker_login
from test_paused_folder_upgrade_postgres import historical as historical
from test_paused_folder_upgrade_postgres import producer as producer
from test_paused_folder_upgrade_postgres import worker as worker
from test_provider_observation import socket_dir as socket_dir
from test_source_migration_postgres import source_database as source_database
from test_sync_publication_service import source_files as source_files

from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.integrations.content_sources.sync_dtos import (
    SourceControlInput,
)
from koinon.knowledge.bulk.execution import BulkExecutor

PROFILE = os.environ.get("KOINON_RETAINED_FOLDER_LOAD")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(PROFILE is None, reason="Opt in with KOINON_RETAINED_FOLDER_LOAD=control or 1025"),
]


@pytest.fixture(autouse=True)
def operator_credentials(monkeypatch):
    # The loopback Drive fixture accepts one bearer token. Issue it for the
    # duration of this qualification through the fixture identity provider.
    if PROFILE not in {"control", "1025"}:
        pytest.fail("Select control or 1025 for KOINON_RETAINED_FOLDER_LOAD")
    if not os.environ.get("KOINON_CONTENT_SOURCES_TEST_PG_URL"):
        pytest.fail("An explicitly owned KOINON_CONTENT_SOURCES_TEST_PG_URL is required")
    tokens = test_connection_lifecycle.OAuth2Tokens

    def issue(*args, **kwargs):
        return replace(tokens(*args, **kwargs), expires_in=8 * 3600)

    monkeypatch.setattr(test_connection_lifecycle, "OAuth2Tokens", issue)


def population(first, count):
    entries = {first.id: first}
    for index in range(1, count):
        identifier = f"report-{index:04d}"
        if index % 4 == 0:
            suffix, mime, content = "xlsx", WORKBOOK, workbook_bytes(100 + index)
        else:
            suffix, mime = "csv", "text/csv"
            content = f"Product,Quantity\nPencil,{index}\nPaper,{index + 1}\n".encode()
        entry = Entry(identifier, f"{identifier}.{suffix}", "selected", mime, content)
        entries[identifier] = entry
    return entries


def publication_states(database, run_id):
    """Summarize each observed file once, including its native queue state."""
    with database.connect() as connection:
        rows = connection.exec_driver_sql(
            """
            SELECT w.status AS source_status, w.error_code AS source_error,
                   i.status AS bulk_status, i.error_code AS bulk_error, count(*) AS files
            FROM koinon_content_sync_work w
            LEFT JOIN koinon_content_imports a ON a.id = w.attempt_id
            LEFT JOIN koinon_bulk_items i ON i.id = a.intake_item_id
            WHERE EXISTS (
                SELECT 1 FROM koinon_content_sync_observations o
                WHERE o.run_id = %s AND o.work_id = w.id
            )
            GROUP BY w.status, w.error_code, i.status, i.error_code
            ORDER BY w.status, w.error_code, i.status, i.error_code
            """,
            (run_id,),
        ).mappings()
        return [dict(row) for row in rows]


async def publish(producer, worker, port, source_files, roles, provider, entries, database):
    """Admit the whole drive listing, draining only leases the queue actually grants."""
    mappings = producer.review.context.get_bean(SourceMappings)
    for entry in entries.values():
        if entry.id != producer.entry.id:
            provider.put(entry)
    active = await mappings.get(*CALLER, producer.mapping_id)
    run = await mappings.execute(
        *CALLER, producer.mapping_id, "sync", SourceControlInput(**command(active.control_revision))
    )
    executor = BulkExecutor(port.queue, source_files.storage, SimpleNamespace(get=lambda: port))
    dispatches = 0

    async def consume(name):
        while (lease := await port.queue.claim(name)) is not None:
            await executor.execute(lease)

    async with worker_login(producer.review.context, roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]):
        for _ in range(2 * len(entries) + 10):
            actor, tenant = CALLER
            state = await worker.run_once(tenant, actor, run.run_id)
            if state == "succeeded":
                break
            assert state in {"running", "reconciling"}, state
            dispatches += 1
            async with asyncio.TaskGroup() as group:
                for number in range(port.queue.settings.max_workers_per_tenant):
                    group.create_task(consume(f"retained-load-{number}"))
        else:
            counts = publication_states(database, run.run_id)
            pytest.fail(f"Folder still {state} after {dispatches} dispatches. File states: {counts}")
        assert dispatches >= 2, dispatches
    return producer.selected


def retained_objects(database, s3, mapping_id, entries):
    with database.connect() as db:
        rows = db.exec_driver_sql(
            "SELECT o.id, o.item_id, o.published_sha256, o.published_native_version_id, "
            "i.id AS attempt, i.receipt_json, v.key, v.version_id "
            "FROM koinon_content_objects o JOIN koinon_content_imports i "
            "ON (i.tenant_id, i.mapping_id, i.object_id) = (o.tenant_id, o.mapping_id, o.id) "
            "JOIN koinon_content_original_versions v ON v.attempt_id=i.id "
            "JOIN koinon_content_publication_baselines b ON b.attempt_id=i.id "
            "AND o.published_local_revision='cpv1:' || b.acknowledgement_sha256 "
            "WHERE o.mapping_id=%s",
            (mapping_id,),
        ).all()
    count = len(entries)
    assert len(rows) == len({row.id for row in rows}) == count
    assert {row.item_id for row in rows} == entries.keys()
    assert len({(row.key, row.version_id) for row in rows}) == count
    assert len({row.published_sha256 for row in rows}) == count
    assert len({row.published_native_version_id for row in rows}) == count
    assert s3.get_bucket_versioning(Bucket="retained-bucket")["Status"] == "Enabled"
    for row in rows:
        entry = entries[row.item_id]
        digest = hashlib.sha256(entry.content).hexdigest()
        receipt = row.receipt_json
        assert receipt["source_attempt_id"] == row.attempt
        assert receipt["file_version_id"] == row.published_native_version_id
        assert receipt["sha256"] == row.published_sha256 == digest
        assert len(receipt["tables"]) == (2 if entry.name.endswith(".xlsx") else 1)
        record = {"Bucket": "retained-bucket", "Key": row.key, "VersionId": row.version_id}
        assert s3.get_object_legal_hold(**record)["LegalHold"]["Status"] == "ON"
        with closing(s3.get_object(**record)["Body"]) as stream:
            assert hashlib.sha256(stream.read()).hexdigest() == digest
    return {row.id for row in rows}


async def items(client, path, page_size):
    result, cursors = [], set()
    params = {"limit": page_size}
    while True:
        page = await request_json(client, "GET", path, params=params)
        assert len(page["items"]) <= page_size
        result.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            return result
        assert cursor not in cursors and page["items"]
        cursors.add(cursor)
        params["cursor"] = cursor


async def prepare(client, mapping, selected, entries, page_size):
    active = await request_json(client, "GET", mapping)
    await request_json(client, "POST", f"{mapping}/pause", json=command(active["control_revision"]))
    paused = await request_json(client, "GET", mapping)
    routes = (await request_json(client, "GET", "capabilities"))["folder_processing"]
    body = {
        **selected.model_dump(mode="json", exclude={"mode", "formats", "schema_version"}),
        **command(paused["revision"]),
        "schema_version": 2,
        "source_kind": "folder",
        "processing_policy": {
            "kind": "by_file_type",
            "routing_revision": routes["routing_revision"],
            "included_formats": selected.formats,
        },
    }
    validation = await request_json(
        client, "POST", "mapping-validations", 201, json={**body, "mapping_id": paused["id"]}
    )
    path = f"mapping-validations/{validation['validation_id']}"
    while validation["state"] != "complete":
        assert validation["state"] in {"scanning", "verifying", "checking_changes"}, validation
        previous = validation["revision"]
        validation = await request_json(
            client,
            "POST",
            f"{path}/continue",
            json={"expected_revision": previous, "continuation_token": validation["continuation_token"]},
        )
        assert validation["revision"] > previous
    visible = await items(client, f"{path}/items", page_size)
    assert sorted((row["item_id"], row["resolved_mode"]) for row in visible) == [
        (identifier, "dataset") for identifier in sorted(entries)
    ]
    return {**body, "validation_id": validation["validation_id"]}


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["csv-and-workbook"], indirect=True)
async def test_retained_folder_load(
    historical,
    producer,
    worker,
    source_files,
    provider_http,
    source_database,
    folder_process,
    folder_roles,
    managed_originals,
    minio,
    socket_dir,
    monkeypatch,
    record_property,
):
    count = {"control": 5, "1025": 1025}[PROFILE]
    page_size = 2 if PROFILE == "control" else 50
    target, _, engine = source_database
    with engine.begin() as admin:
        admin.exec_driver_sql("SELECT canon_revision.enforce_writers(true)")
        admin.exec_driver_sql("SELECT structured_revision.enforce_writers(true)")
    session = producer.review.context.get_bean(SessionStore)
    assert await session.replace("browser-a", await session.get("browser-a"), 8 * 3600)
    entries = population(producer.entry, count)
    started = monotonic()
    async with asyncio.timeout(6 * 3600 if count == 1025 else 600):
        selected = await publish(
            producer, worker, historical[0], source_files, folder_roles, provider_http, entries, engine
        )
    record_property("publication_seconds", round(monotonic() - started, 2))
    identifiers = retained_objects(engine, minio[0], producer.mapping_id, entries)
    retained = managed_originals().resource.settings
    settings = producer.review.context.get_bean(ContentSourceSettings)
    mapping = f"mappings/{producer.mapping_id}"

    @asynccontextmanager
    async def verification_worker():
        with verification_logins(target) as records:
            try:
                async with (
                    verifier_clients(
                        records,
                        target,
                        retained,
                        target.render_as_string(hide_password=False),
                        socket_dir,
                        provider_http,
                        settings,
                        (minio[1], retained.s3_bucket, f"{retained.s3_prefix}/*", monkeypatch),
                        paused_publisher=folder_roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"].username,
                    ) as (verifier, _),
                    folder_process("worker", verifier_socket=verifier.path),
                ):
                    yield
            finally:
                await records.close()

    async with (
        asyncio.timeout(3 * 3600 if count == 1025 else 600),
        folder_process("api") as api,
        public_client(api) as client,
    ):
        body = await prepare(client, mapping, selected, entries, page_size)
        status = None
        started = monotonic()
        while status is None or status["state"] in {"enumerating", "verifying"}:
            # Each isolated reader gets a fresh, prefix-scoped 15-minute STS lease.
            async with verification_worker():
                if status is None:
                    status = await request_json(
                        client, "POST", f"{mapping}/upgrade-operations", 202, json=body
                    )
                    path = f"{mapping}/upgrade-operations/{status['operation_id']}"
                rotate_at = monotonic() + 600
                while status["state"] in {"enumerating", "verifying"} and monotonic() < rotate_at:
                    await asyncio.sleep(1)
                    status = await request_json(client, "GET", path)
                if status["state"] != "ready":
                    continue
                assert (status["total"], status["verified"], status["sealed"]) == (count, count, True)
                record_property("verification_seconds", round(monotonic() - started, 2))
                page = await items(client, f"{path}/items", page_size)
                assert len(page) == count and {item["object_id"] for item in page} == identifiers
                assert all(item["state"] == "verified" for item in page)
                review = await request_json(client, "POST", f"{path}/review", 201, json=body)
                reviewed = await items(client, f"mapping-reviews/{review['policy_id']}/items", page_size)
                assert sorted(item["item_id"] for item in reviewed) == sorted(entries)
                request = activation_request(review)
                applied = await request_json(client, "POST", f"{path}/apply", json=request)
                assert applied["disposition"] == "accepted"
                assert await request_json(client, "POST", f"{path}/apply", json=request) == applied
        assert status["state"] == "ready", status
        assert (await request_json(client, "GET", path))["state"] == "applied"
        updated = await request_json(client, "GET", mapping)
        assert (updated["schema_version"], updated["status"], updated["policy"]["destination"]) == (
            2,
            "paused",
            body["destination"],
        )
        with engine.connect() as db:
            receipts = (
                db.exec_driver_sql(
                    "SELECT object_id FROM koinon_adoption.operation_receipts WHERE operation_id=%s",
                    (status["operation_id"],),
                )
                .scalars()
                .all()
            )
            baselines = (
                db.exec_driver_sql(
                    "SELECT object_id FROM koinon_content_publication_baselines WHERE mapping_id=%s "
                    "AND workspace_id=%s AND project_id=%s",
                    (producer.mapping_id, selected.destination.workspace_id, selected.destination.project_id),
                )
                .scalars()
                .all()
            )
        assert len(receipts) == len(baselines) == count
        assert set(receipts) == set(baselines) == identifiers
    record_property("retained_folder_files", count)
