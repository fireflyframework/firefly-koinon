# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A retained workbook remains subject to the current reader's source permissions."""

import pytest
from provider_http_fixture import Entry
from test_paused_folder_upgrade_postgres import CALLER, public_client, run_folder, set_verifier, upgrade
from test_paused_folder_upgrade_postgres import folder_process as folder_process
from test_paused_folder_upgrade_postgres import folder_roles as folder_roles
from test_paused_folder_upgrade_postgres import historical as historical
from test_paused_folder_upgrade_postgres import lifecycle as lifecycle
from test_paused_folder_upgrade_postgres import producer as producer
from test_paused_folder_upgrade_postgres import provider_http as provider_http
from test_paused_folder_upgrade_postgres import review as review
from test_paused_folder_upgrade_postgres import socket_dir as socket_dir
from test_paused_folder_upgrade_postgres import source_database as source_database
from test_paused_folder_upgrade_postgres import source_files as source_files
from test_paused_folder_upgrade_postgres import workbook_verifiers as workbook_verifiers
from test_paused_folder_upgrade_postgres import workbook_worker as workbook_worker
from test_paused_folder_upgrade_postgres import worker as worker

from koinon.catalog.errors import AccessDenied
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.read_authority import SourceReadAuthority
from koinon.integrations.content_sources.read_dtos import ReaderSourceSelection
from koinon.integrations.content_sources.read_repository import SourceReadRepository
from koinon.security.authority import primary_authority


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_adopted_workbook_requires_its_current_publication_and_live_reader_access(
    producer,
    historical,
    folder_process,
    source_database,
    folder_roles,
    provider_http,
    workbook_worker,
    workbook_verifiers,
):
    provider_http.put(Entry("other-folder", "Other folder", "drive"))
    _, receipt, _ = historical
    publisher = folder_roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]
    selection = (
        ReaderSourceSelection(provider="google_drive", connection_id=producer.selected.connection_id),
    )
    with source_database[2].connect() as db:
        asset = db.exec_driver_sql(
            "SELECT asset_id FROM koinon_content_imported_versions WHERE attempt_id=%s",
            (receipt.source_attempt_id,),
        ).scalar_one()

    async with folder_process("worker"), folder_process("api") as api, public_client(api) as client:
        set_verifier(api, workbook_verifiers[1])
        reader = api.get_bean(SourceReadAuthority)
        records = api.get_bean(SourceReadRepository)
        async with primary_authority(fresh=True):
            pins = await records.entry_pins(CALLER[1], (asset,), version_id=receipt.file_version_id)
        await reader.check(*CALLER, pins, selection)
        await upgrade(client, producer, source_database[2])
        with pytest.raises(SourceError):
            await reader.check(*CALLER, pins, selection)
        report, _ = await run_folder(client, workbook_worker[0], producer, publisher)
        assert report["completion_outcome"] == "no_changes"
        provider_http.requests.clear()
        await reader.check(*CALLER, pins, selection)
        assert any(
            method == "GET" and path.endswith(f"/files/{producer.entry.id}")
            for method, path, _ in provider_http.requests
        )
        async with primary_authority(fresh=True):
            assert await records.entry_pins(CALLER[1], (asset,)) == pins
        with pytest.raises(SourceError, match="reconnect_required"):
            await reader.check(*CALLER, pins, ())
        with pytest.raises(AccessDenied):
            await reader.check("issuer|unrelated", CALLER[1], pins, selection)
        provider_http.remove(producer.entry.id)
        with pytest.raises(SourceError):
            await reader.check(*CALLER, pins, selection)
        provider_http.put(producer.entry)
        await reader.check(*CALLER, pins, selection)
        with source_database[2].begin() as db:
            drift = db.exec_driver_sql(
                "UPDATE lattice_domain_bindings SET details_json = "
                '(details_json::jsonb || \'{"snapshot_id":"later-snapshot"}\'::jsonb) '
                "WHERE tenant_id=%s AND domain='structured' AND details_json::jsonb ? 'snapshot_id'",
                (CALLER[1],),
            )
            assert drift.rowcount == 2
        with pytest.raises(SourceError, match="version_changed"):
            await reader.check(*CALLER, pins, selection)
