# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise folder upgrade pagination through the mounted API and deployed database roles."""

import base64
from datetime import datetime, timedelta

import psycopg
import pytest
from provider_http_fixture import WORKBOOK, Entry
from provider_http_fixture import provider_http as provider_http
from test_connection_lifecycle import lifecycle as lifecycle
from test_folder_activation_journey_postgres import folder_process as folder_process
from test_folder_activation_journey_postgres import folder_roles as folder_roles
from test_folder_activation_journey_postgres import public_client
from test_mapping_review import review as review
from test_paused_folder_upgrade_postgres import (
    CALLER,
    command,
    request_json,
    workbook_bytes,
)
from test_paused_folder_upgrade_postgres import historical as historical
from test_paused_folder_upgrade_postgres import producer as producer
from test_paused_folder_upgrade_postgres import worker as worker
from test_source_migration_postgres import source_database as source_database
from test_sync_publication_service import source_files as source_files

from koinon.integrations.content_sources import folder_upgrade_postgres
from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.sync_dtos import SourceControlInput

pytestmark = pytest.mark.integration


@pytest.fixture
async def retained_workbooks(producer, historical, worker, provider_http, source_database):
    port, _, _ = historical
    extra = [
        Entry("forecast", "Forecast.xlsx", "selected", WORKBOOK, workbook_bytes(20)),
        Entry("actuals", "Actuals.xlsx", "selected", WORKBOOK, workbook_bytes(30)),
    ]
    for entry in extra:
        provider_http.put(entry)

    mappings = producer.review.context.get_bean(SourceMappings)
    active = await mappings.get(*CALLER, producer.mapping_id)
    run = await mappings.execute(
        *CALLER, producer.mapping_id, "sync", SourceControlInput(**command(active.control_revision))
    )
    pending = {entry.name: entry.content for entry in extra}
    for _ in range(10):
        state = await worker.run_once("tenant", "issuer|alice", run.run_id)
        if state == "succeeded":
            break
        assert state in {"running", "reconciling"}
        while (lease := await port.queue.claim("pagination-worker")) is not None:
            await port.reserve(lease)
            receipt = await port.execute(lease, pending.pop(lease.filename))
            await port.acknowledge(lease, receipt)
    assert state == "succeeded" and not pending

    with source_database[2].connect() as db:
        rows = db.exec_driver_sql(
            "SELECT o.id,o.item_id FROM koinon_content_objects o "
            "JOIN koinon_content_imports i ON (i.tenant_id,i.mapping_id,i.object_id)="
            "(o.tenant_id,o.mapping_id,o.id) JOIN koinon_content_original_versions v "
            "ON v.attempt_id=i.id "
            "WHERE o.mapping_id=%s AND o.published_local_revision IS NOT NULL ORDER BY o.id",
            (producer.mapping_id,),
        ).all()
    entries = {entry.id: entry for entry in [producer.entry, *extra]}
    assert sorted(item_id for _, item_id in rows) == sorted(entries)
    return [(object_id, entries[item_id]) for object_id, item_id in rows]


async def validate_paused_folder(client, producer):
    mapping = f"mappings/{producer.mapping_id}"
    active = await request_json(client, "GET", mapping)
    await request_json(client, "POST", f"{mapping}/pause", json=command(active["control_revision"]))
    paused = await request_json(client, "GET", mapping)
    processing = (await request_json(client, "GET", "capabilities"))["folder_processing"]
    selected = {
        **producer.selected.model_dump(mode="json", exclude={"mode", "formats", "schema_version"}),
        "schema_version": 2,
        "source_kind": "folder",
        "processing_policy": {
            "kind": "by_file_type",
            "routing_revision": processing["routing_revision"],
            "included_formats": [".xlsx"],
        },
    }
    body = {**selected, **command(paused["revision"])}
    validation = await request_json(
        client, "POST", "mapping-validations", 201, json={**body, "mapping_id": producer.mapping_id}
    )
    path = f"mapping-validations/{validation['validation_id']}"
    for _ in range(10):
        if validation["state"] == "complete":
            break
        validation = await request_json(
            client,
            "POST",
            f"{path}/continue",
            json={
                "expected_revision": validation["revision"],
                "continuation_token": validation["continuation_token"],
            },
        )
    assert validation["state"] == "complete"
    return {**body, "validation_id": validation["validation_id"]}


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_mounted_pages_recheck_access_and_bind_the_cursor_to_operation_and_expiry(
    producer, folder_process, folder_roles, retained_workbooks, provider_http, monkeypatch
):
    identifiers = [identifier for identifier, _ in retained_workbooks]
    operations = f"mappings/{producer.mapping_id}/upgrade-operations"
    publisher = folder_roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"].set(drivername="postgresql")

    async with folder_process("api") as api, public_client(api) as client:
        body = await validate_paused_folder(client, producer)

        async def start_operation():
            started = await request_json(
                client, "POST", operations, 202, json={**body, **command(body["expected_revision"])}
            )
            identifier = started["operation_id"]
            with psycopg.connect(publisher.render_as_string(hide_password=False)) as db:
                db.execute("SELECT koinon_adoption.enumerate_operation(%s, 25)", (identifier,))
            return f"{operations}/{identifier}"

        original = await start_operation()
        old_page = await request_json(client, "GET", f"{original}/items", params={"limit": 2})
        old_cursor = old_page["next_cursor"]
        assert old_cursor
        await request_json(client, "POST", f"{original}/cancel")
        operation = await start_operation()
        assert operation != original
        path = f"{operation}/items"

        async def rejected(cursor):
            result = await request_json(client, "GET", path, 400, params={"cursor": cursor})
            assert result["code"] == "SOURCE_INVALID_CURSOR"

        await rejected(old_cursor)
        boundary = retained_workbooks[1][1]
        provider_http.remove(boundary.id)
        first = await request_json(client, "GET", path, params={"limit": 2})
        assert first["items"] == [
            {"object_id": identifiers[0], "state": "pending"},
            {"object_id": None, "state": "pending"},
        ]
        cursor = first["next_cursor"]
        assert cursor
        payload = base64.urlsafe_b64decode(cursor)
        assert all(identifier.encode() not in payload for identifier in identifiers)
        last = await request_json(client, "GET", path, params={"limit": 2, "cursor": cursor})
        assert last == {"items": [{"object_id": identifiers[2], "state": "pending"}], "next_cursor": None}

        provider_http.put(boundary)
        restored = await request_json(client, "GET", path, params={"limit": 2})
        assert [row["object_id"] for row in restored["items"]] == identifiers[:2]

        class Later(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.now(tz) + timedelta(minutes=16)

        monkeypatch.setattr(folder_upgrade_postgres, "datetime", Later)
        await rejected(cursor)
