# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Check the member work done by a mounted durable upgrade after the worker verifies its folder."""

import asyncio
from dataclasses import replace

import pytest
from test_folder_activation_journey_postgres import activation_request, public_client
from test_folder_operation_pagination_postgres import validate_paused_folder
from test_paused_folder_upgrade_postgres import folder_process as folder_process
from test_paused_folder_upgrade_postgres import folder_roles as folder_roles
from test_paused_folder_upgrade_postgres import historical as historical
from test_paused_folder_upgrade_postgres import lifecycle as lifecycle
from test_paused_folder_upgrade_postgres import producer as producer
from test_paused_folder_upgrade_postgres import provider_http as provider_http
from test_paused_folder_upgrade_postgres import request_json
from test_paused_folder_upgrade_postgres import review as review
from test_paused_folder_upgrade_postgres import socket_dir as socket_dir
from test_paused_folder_upgrade_postgres import source_database as source_database
from test_paused_folder_upgrade_postgres import source_files as source_files
from test_paused_folder_upgrade_postgres import workbook_verifiers as workbook_verifiers
from test_paused_folder_upgrade_postgres import worker as worker

from koinon.integrations.content_sources.mapping_v2_service import FolderPolicies

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize(
    "scenario", ["current", "renamed_destination", "rename_during_read", "older_validation"]
)
async def test_large_folder_apply_uses_the_verified_population_and_current_validation(
    producer, folder_process, source_database, workbook_verifiers, provider_http, monkeypatch, scenario
):
    engine = source_database[2]
    with engine.begin() as db:
        db.exec_driver_sql(
            "INSERT INTO koinon_content_objects "
            "(id,tenant_id,mapping_id,item_id,generation,mapping_revision,state,updated_at) "
            "SELECT 'history-'||n,'tenant',%s,'remote-'||n,1,1,'pending',now() "
            "FROM generate_series(1,1024) n",
            (producer.mapping_id,),
        )
    mapping = f"mappings/{producer.mapping_id}"
    async with (
        folder_process("worker", verifier_socket=workbook_verifiers[0].path),
        folder_process("api") as api,
        public_client(api) as client,
    ):
        if scenario == "current":
            provider_http.put(replace(producer.entry, id="sheet-2", name="Forecast.xlsx"))
        body = await validate_paused_folder(client, producer)
        operations = f"{mapping}/upgrade-operations"
        started = await request_json(client, "POST", operations, 202, json=body)
        operation = f"{operations}/{started['operation_id']}"
        async with asyncio.timeout(60):
            while True:
                status = await request_json(client, "GET", operation)
                if status["state"] not in ("enumerating", "verifying"):
                    break
                await asyncio.sleep(0.1)
        assert (status["state"], status["total"], status["verified"]) == ("ready", 1, 1), status
        reviewed = await request_json(client, "POST", f"{operation}/review", 201, json=body)
        def rename_destination():
            with engine.begin() as db:
                edited = db.exec_driver_sql(
                    "UPDATE lattice_catalog SET name=%s WHERE tenant_id=%s AND id=%s",
                    ("Renamed folder", "tenant", producer.selected.destination.parent_id),
                )
                assert edited.rowcount == 1

        policies = api.get_bean(FolderPolicies)
        if scenario == "renamed_destination":
            rename_destination()
        elif scenario == "rename_during_read":
            presentation = policies.reviews.connections.presentation
            source_root = presentation.source_root

            async def read_root_then_rename(*args, **kwargs):
                root = await source_root(*args, **kwargs)
                rename_destination()
                return root

            monkeypatch.setattr(presentation, "source_root", read_root_then_rename)
        scans = []

        def track(instance, method):
            original = getattr(instance, method)

            async def observed(*args, **kwargs):
                scans.append(method)
                return await original(*args, **kwargs)

            monkeypatch.setattr(instance, method, observed)

        track(policies.records, "legacy_inputs_need_review")
        track(policies.validations, "_complete_digest")
        path = f"mapping-reviews/{reviewed['policy_id']}/items"
        if scenario == "older_validation":
            guarded = await request_json(client, "GET", path, params={"limit": 1})
            assert guarded["can_apply"] and scans == []
            # Dropping the capture between requests reproduces a pre-migration validation and tests reuse.
            with engine.begin() as db:
                removed = db.exec_driver_sql(
                    "DELETE FROM koinon_adoption.folder_validation_seals WHERE validation_id=%s",
                    (body["validation_id"],),
                )
                assert removed.rowcount == 1
        page = await client.get(path, params={"limit": 1})
        stale_destination = scenario in {"renamed_destination", "rename_during_read"}
        if stale_destination:
            assert page.status_code == 409, page.text
            assert page.json()["code"] == "SOURCE_PUBLICATION_REVIEW_REQUIRED"
            assert "items" not in page.json()
        else:
            assert page.status_code == 200, page.text
            assert page.json()["can_apply"]
            first, = page.json()["items"]
            if scenario == "current":
                cursor = page.json()["next_cursor"]
                assert cursor
                last = await request_json(client, "GET", path, params={"limit": 1, "cursor": cursor})
                second, = last["items"]
                assert {first["item_id"], second["item_id"]} == {producer.entry.id, "sheet-2"}
                assert last["next_cursor"] is None and last["can_apply"]
                assert scans == [], scans
            else:
                assert first["item_id"] == producer.entry.id
                assert set(scans) == {"legacy_inputs_need_review", "_complete_digest"}
        scans.clear()
        result = await client.post(f"{operation}/apply", json=activation_request(reviewed))
        mapping_status = await request_json(client, "GET", mapping)
        if stale_destination:
            assert result.status_code == 409, result.text
            assert (mapping_status["schema_version"], mapping_status["status"]) == (1, "paused")
        else:
            assert result.status_code == 200, result.text
            assert result.json()["disposition"] == "accepted"
            assert (mapping_status["schema_version"], mapping_status["status"]) == (2, "paused")
            if scenario == "current":
                assert scans == [], scans
            else:
                assert set(scans) == {"legacy_inputs_need_review", "_complete_digest"}
