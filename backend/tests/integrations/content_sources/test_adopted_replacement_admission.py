# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""The first scan after upgrading a paused mapping may already see new file bytes."""

from dataclasses import replace

import pytest
from provider_http_fixture import Entry
from test_paused_folder_upgrade_postgres import (
    assert_workbook_tables,
    public_client,
    run_folder,
    set_verifier,
    upgrade,
    workbook_bytes,
)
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


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_first_scan_replaces_changed_workbook_using_the_original_producer(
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
    _, original, _ = historical
    _, _, engine = source_database
    supervisor, pipeline = workbook_worker
    publisher = folder_roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]

    async with folder_process("worker"), folder_process("api") as api, public_client(api) as client:
        set_verifier(api, workbook_verifiers[1])
        await upgrade(client, producer, engine)
        provider_http.put(replace(producer.entry, content=workbook_bytes(30), version="v2"))
        report, item = await run_folder(client, supervisor, producer, publisher)
        assert report["completion_outcome"] == "changes_applied"
        assert (item["remote_version"], item["status"]) == ("v2", "searchable")
        assert item["last_publication"]["remote_version"] == "v2"
        with engine.connect() as reader:
            adopted = reader.exec_driver_sql(
                "SELECT work_id FROM koinon_adoption.publications WHERE mapping_id = %s",
                (producer.mapping_id,),
            ).all()
            assert adopted == [], "A changed first scan must preserve the actual legacy producer"
            versions = reader.exec_driver_sql(
                "SELECT a.id, a.remote_version, b.previous_attempt_id, v.native_version_id "
                "FROM koinon_content_imports a "
                "JOIN koinon_content_imported_versions v ON v.attempt_id = a.id "
                "JOIN koinon_content_publication_baselines b ON b.attempt_id = a.id "
                "WHERE a.mapping_id = %s ORDER BY a.generation",
                (producer.mapping_id,),
            ).all()
        first, replacement = versions
        assert tuple(first) == (original.source_attempt_id, "v1", None, original.file_version_id)
        assert tuple(replacement[:3]) == (item["attempt_id"], "v2", original.source_attempt_id)
        assert replacement.native_version_id != original.file_version_id
        await assert_workbook_tables(engine, original.native_asset_id, pipeline, 30)
