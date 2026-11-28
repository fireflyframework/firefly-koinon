# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A source sync resumes its existing bulk jobs after its retained store returns."""

import asyncio
import socket
from contextlib import asynccontextmanager, closing, nullcontext, suppress
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from provider_http_fixture import provider_http as provider_http
from test_connection_lifecycle import lifecycle as lifecycle
from test_folder_activation_journey_postgres import folder_process as folder_process
from test_folder_activation_journey_postgres import folder_roles as folder_roles
from test_mapping_review import review as review
from test_paused_folder_upgrade_postgres import CALLER, command, worker_login
from test_paused_folder_upgrade_postgres import historical as historical
from test_paused_folder_upgrade_postgres import producer as producer
from test_paused_folder_upgrade_postgres import worker as worker
from test_provider_observation import socket_dir as socket_dir
from test_retained_folder_load_postgres import population, retained_objects
from test_source_migration_postgres import source_database as source_database
from test_sync_publication_service import source_files as source_files

from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.sync_dtos import SourceControlInput
from koinon.knowledge.bulk.execution import BulkExecutor


@asynccontextmanager
async def restored_storage(listener, upstream):
    """Forward bytes to the same owned MinIO after a refused TCP connection."""
    tasks = set()

    async def copy(reader, writer):
        try:
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        finally:
            writer.close()

    async def relay(reader, writer):
        task = asyncio.current_task()
        tasks.add(task)
        try:
            remote_reader, remote_writer = await asyncio.open_connection(upstream.hostname, upstream.port)
            with suppress(ConnectionError):
                await asyncio.gather(copy(reader, remote_writer), copy(remote_reader, writer))
        finally:
            writer.close()
            tasks.discard(task)

    server = await asyncio.start_server(relay, sock=listener)
    try:
        async with server:
            yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.integration
@pytest.mark.parametrize(
    "fault",
    [
        "offline",
        "lost_put_response",
        "committed_check",
        "route_changed",
        "exhausted",
        "unconfirmed_put",
        "revoked",
        "legacy",
    ],
)
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["csv-and-workbook"], indirect=True)
async def test_same_sync_recovers_retention_outage(
    fault,
    producer,
    worker,
    source_files,
    historical,
    provider_http,
    source_database,
    minio,
    managed_originals,
    folder_roles,
    monkeypatch,
):
    port = historical[0]
    entries = population(producer.entry, 5)
    for entry in entries.values():
        if entry.id != producer.entry.id:
            provider_http.put(entry)
    mappings = producer.review.context.get_bean(SourceMappings)
    active = await mappings.get(*CALLER, producer.mapping_id)
    run = await mappings.execute(
        *CALLER, producer.mapping_id, "sync", SourceControlInput(**command(active.control_revision))
    )
    actor, tenant = CALLER
    executor = BulkExecutor(port.queue, source_files.storage, SimpleNamespace(get=lambda: port))
    original_store = managed_originals()
    upstream = urlsplit(original_store.resource.settings.s3_endpoint_url)
    port.retained = SimpleNamespace(get=lambda: original_store)
    database = source_database[2]
    async with worker_login(producer.review.context, folder_roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]):
        with closing(socket.socket()) as listener:
            listener.bind(("127.0.0.1", 0))
            offline = fault in {"offline", "route_changed", "exhausted", "revoked"}
            if fault == "exhausted":
                original_store.resource.settings.request_timeout_seconds = 1
            if offline:
                original_store.resource.settings.s3_endpoint_url = (
                    f"http://127.0.0.1:{listener.getsockname()[1]}"
                )
            await original_store.resource.open()
            client = original_store.resource._store._sdk()
            events = client.meta.events

            def drop(**kwargs):
                raise TimeoutError("Storage response lost")

            put_event = (
                "before-send.s3.PutObject" if fault == "unconfirmed_put" else "after-call.s3.PutObject"
            )
            if fault in {"lost_put_response", "unconfirmed_put"}:
                events.register(put_event, drop)
            elif fault == "committed_check":
                acknowledge = port.acknowledge

                async def lost_ack_check(lease, receipt):
                    events.register("before-send.s3.HeadObject", drop)
                    try:
                        await acknowledge(lease, receipt)
                    finally:
                        events.unregister("before-send.s3.HeadObject", drop)

                monkeypatch.setattr(port, "acknowledge", lost_ack_check)
            assert await worker.run_once(tenant, actor, run.run_id) == "reconciling"
            for _ in range(2):
                lease = await port.queue.claim("outage")
                assert lease is not None
                if fault == "legacy":
                    # Earlier executors persisted the same code before and after native writes.
                    await port.queue.failed(lease, code="BULK_PROCESSING_FAILED", unknown=True)
                else:
                    await executor.execute(lease)
            if fault == "legacy":
                assert await worker.run_once(tenant, actor, run.run_id) == "reconciling"
                assert await port.queue.claim("recovery") is None
                page = await mappings.run_items(*CALLER, run.run_id)
                affected = [item for item in page.items if item.status == "indeterminate"]
                assert len(affected) == 2
                assert all(item.error_code == "SOURCE_NATIVE_OUTCOME_UNRESOLVED" for item in affected)
                return
            with database.connect() as db:
                waiting = db.exec_driver_sql(
                    "SELECT j.id,j.status,j.attempts,"
                    "j.lease_until > j.updated_at AND j.worker_id IS NULL AS delayed "
                    "FROM koinon_bulk_items i JOIN lattice_jobs j ON j.id=i.job_id "
                    "WHERE i.status <> 'succeeded'"
                ).all()
            assert len(waiting) == 2 and all(row.status == "running" and row.delayed for row in waiting), (
                waiting
            )
            if fault in {"lost_put_response", "unconfirmed_put"}:
                events.unregister(put_event, drop)
            elif fault == "committed_check":
                monkeypatch.setattr(port, "acknowledge", acknowledge)
            elif fault == "route_changed":
                # A fresh process resolves a different route at its next execution.
                port.retained = SimpleNamespace(get=managed_originals)
            if fault == "revoked":
                with database.begin() as db:
                    db.exec_driver_sql("UPDATE lattice_memberships SET role='viewer' WHERE id=%s", (actor,))
                async with restored_storage(listener, upstream), asyncio.timeout(30):
                    for _ in waiting:
                        while (lease := await port.queue.claim("revoked")) is None:
                            await asyncio.sleep(0.2)
                        await executor.execute(lease)
                with database.connect() as db:
                    assert (
                        db.exec_driver_sql(
                            "SELECT count(published_native_version_id) FROM koinon_content_objects"
                        ).scalar_one()
                        == 1
                    )
                versions = minio[0].list_object_versions(
                    Bucket="retained-bucket", Prefix=original_store.resource.settings.s3_prefix
                )
                assert len(versions["Versions"]) == 1
                return
            restored = restored_storage(listener, upstream) if fault == "offline" else nullcontext()
            terminal = (
                "partial" if fault in {"route_changed", "exhausted", "unconfirmed_put"} else "succeeded"
            )
            async with restored, asyncio.timeout(120):
                while (state := await worker.run_once(tenant, actor, run.run_id)) != terminal:
                    assert state in {"running", "reconciling"}
                    while lease := await port.queue.claim("recovery"):
                        await executor.execute(lease)
                    await asyncio.sleep(0.2)
    with database.connect() as db:
        settled = db.exec_driver_sql(
            "SELECT id,status,attempts FROM lattice_jobs WHERE id IN (%s,%s)",
            tuple(row.id for row in waiting),
        ).all()
    assert len(settled) == 2
    if fault in {"route_changed", "exhausted", "unconfirmed_put"}:
        with database.connect() as db:
            errors = (
                db.exec_driver_sql("SELECT error_code FROM koinon_content_sync_work WHERE status='failed'")
                .scalars()
                .all()
            )
        expected_code = (
            "SOURCE_RETENTION_EVIDENCE_REQUIRED" if fault != "exhausted" else "SOURCE_RETENTION_UNAVAILABLE"
        )
        assert len(errors) == (4 if fault == "exhausted" else 2)
        assert set(errors) == {expected_code}
        page = await mappings.run_items(*CALLER, run.run_id)
        assert {item.error_code for item in page.items if item.status == "failed"} == {expected_code}
        assert all(
            row.status == "failed" and row.attempts == (3 if fault == "exhausted" else 2) for row in settled
        )
        return
    assert all(row.status == "succeeded" and row.attempts == 2 for row in settled)
    assert len(retained_objects(database, minio[0], producer.mapping_id, entries)) == 5
    versions = minio[0].list_object_versions(
        Bucket="retained-bucket", Prefix=original_store.resource.settings.s3_prefix
    )
    assert len(versions["Versions"]) == len({v["Key"] for v in versions["Versions"]}) == 5
