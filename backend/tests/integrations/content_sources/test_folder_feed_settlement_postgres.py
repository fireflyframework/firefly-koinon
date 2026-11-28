# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Microsoft Graph change-feed settlement across a worker restart."""

import asyncio
from uuid import uuid4

import pytest
from folder_processing_fixture import bind_document_index
from folder_processing_fixture import publishing_process as publishing_process
from provider_http_fixture import PDF, Entry
from provider_http_fixture import provider_http as provider_http
from sqlalchemy import select
from test_connection_lifecycle import begin, complete
from test_connection_lifecycle import lifecycle as lifecycle
from test_folder_activation_journey_postgres import activation_request, public_client, review_folder
from test_folder_activation_journey_postgres import folder_process as folder_process
from test_folder_activation_journey_postgres import folder_roles as folder_roles
from test_mapping_review import review as review
from test_source_migration_postgres import source_database as source_database

from koinon.integrations.content_sources.feed_entities import SourceFeedState
from koinon.integrations.content_sources.mapping_entities import SourceObject
from koinon.integrations.content_sources.sync_entities import SourceSyncWork

pytestmark = [
    pytest.mark.integration,
    pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True),
    pytest.mark.parametrize("provider", ["sharepoint", "onedrive"]),
]


def pdf_bytes(text):
    import pymupdf

    with pymupdf.open() as document:
        document.new_page().insert_text((72, 72), text)
        return document.tobytes()


async def get(browser, path):
    response = await browser.get(path)
    assert response.status_code == 200, response.text
    return response.json()


async def queue_sync(browser, mapping):
    details = await get(browser, mapping)
    queued = await browser.post(
        f"{mapping}/sync",
        json={"operation_id": str(uuid4()), "expected_revision": details["control_revision"]},
    )
    assert queued.status_code == 200, queued.text
    return f"runs/{queued.json()['run_id']}"


async def finished(browser, path):
    async with asyncio.timeout(90):
        while True:
            run = await get(browser, path)
            if run["finished_at"] is not None:
                return run
            await asyncio.sleep(0.2)


def cycle(database, mapping_id):
    statement = select(SourceFeedState.cycle, SourceFeedState.terminal_page_id).where(
        SourceFeedState.tenant_id == "tenant", SourceFeedState.mapping_id == mapping_id
    )
    with database[2].connect() as connection:
        return connection.execute(statement).one()


def observed_versions(database, mapping_id):
    statement = (
        select(
            SourceObject.item_id,
            SourceSyncWork.remote_version,
            SourceSyncWork.error_code,
            SourceObject.published_native_version_id,
        )
        .join_from(SourceSyncWork, SourceObject, SourceObject.id == SourceSyncWork.object_id)
        .where(SourceSyncWork.tenant_id == "tenant", SourceSyncWork.mapping_id == mapping_id)
    )
    with database[2].connect() as connection:
        return {item_id: tuple(evidence) for item_id, *evidence in connection.execute(statement)}


@pytest.fixture
async def graph_selection(review, lifecycle, provider, source_database):
    service, settings, _, _ = lifecycle
    settings.providers[provider] = {
        **settings.providers["google_drive"],
        "tenant_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
    }
    start, state = await begin(service, provider)
    connection = await complete(service, start, state)
    with source_database[2].begin() as db:
        db.exec_driver_sql("SELECT canon_revision.enforce_writers(true)")
        db.exec_driver_sql("SELECT structured_revision.enforce_writers(true)")
    return review.request.model_copy(update={"connection_id": connection.id})


async def test_graph_holds_partial_cycle_until_peer_publishes_then_imports_revised_skip(
    publishing_process, source_database, graph_selection, provider_http
):
    selection = graph_selection

    async with publishing_process("api") as api, public_client(api) as browser:
        await bind_document_index(api, selection.destination.workspace_id)
        async with publishing_process("worker"):
            receipt = await review_folder(browser, selection, expected_items=set())
            mapping_id = receipt["mapping_id"]
            mapping = f"mappings/{mapping_id}"
            applied = await browser.post(f"{mapping}/apply", json=activation_request(receipt))
            assert applied.status_code == 200, applied.text
            initial = await finished(browser, await queue_sync(browser, mapping))
            assert (initial["status"], initial["completion_outcome"]) == ("succeeded", "no_changes")
            initial_cycle, terminal = cycle(source_database, mapping_id)
            assert terminal is None

            provider_http.put(Entry("convert", "Notes.bin", "selected", "application/octet-stream", b"notes"))
            provider_http.put(Entry("peer", "Peer.pdf", "selected", PDF, pdf_bytes("Peer document")))
            with provider_http.pause_download("peer") as requested:
                path = await queue_sync(browser, mapping)
                async with asyncio.timeout(60):
                    await requested.wait()
                in_flight = await get(browser, path)
                held_cycle, terminal = cycle(source_database, mapping_id)
                assert in_flight["finished_at"] is None
                waiting = observed_versions(source_database, mapping_id)
                assert waiting["convert"] == ("v1", "SOURCE_FORMAT_UNSUPPORTED", None)
                assert waiting["peer"] == ("v1", None, None)
                assert held_cycle == initial_cycle
                assert terminal is not None
            partial = await finished(browser, path)
            assert (partial["status"], partial["completion_outcome"]) == ("partial", None)
            items = {row["name"]: row for row in (await get(browser, f"{path}/items"))["items"]}
            skipped, peer = items["Notes.bin"], items["Peer.pdf"]
            assert (skipped["status"], skipped["error_code"]) == ("skipped", "SOURCE_FORMAT_UNSUPPORTED")
            assert peer["last_publication"]["searchable"]
            assert cycle(source_database, mapping_id) == (initial_cycle + 1, None)
            operational = (await get(browser, mapping))["operational"]
            assert operational["last_successful_sync"]["run_id"] == initial["id"]
            assert operational["last_complete_check"]["run_id"] == partial["id"]

        checkpoint = str(len(provider_http.history))
        since = len(provider_http.requests)
        provider_http.put(Entry("convert", "Notes.pdf", "selected", PDF, pdf_bytes("Converted notes"), "v2"))
        async with publishing_process("worker"):
            path = await queue_sync(browser, mapping)
            changed = await finished(browser, path)
            assert (changed["status"], changed["completion_outcome"]) == ("succeeded", "changes_applied")
            items = (await get(browser, f"{path}/items"))["items"]
            revised = next(row for row in items if row["name"] == "Notes.pdf")
            assert revised["object_id"] == skipped["object_id"]
            assert revised["last_publication"]["remote_version"] == "v2"
            assert revised["last_publication"]["searchable"]
            operational = (await get(browser, mapping))["operational"]
            assert operational["last_successful_sync"]["run_id"] == changed["id"]
            assert operational["last_complete_check"]["kind"] == "changes"
        reads = [(url, query) for method, url, query in provider_http.requests[since:] if method == "GET"]
        assert any(url.endswith("/root/delta") and query.get("token") == checkpoint for url, query in reads)
        assert all(not url.endswith("/children") for url, _ in reads)


async def test_graph_retains_the_cycle_when_an_unsupported_skip_has_an_unversioned_peer(
    folder_process, source_database, graph_selection, provider_http
):
    async with folder_process("worker"), folder_process("api") as api, public_client(api) as browser:
        receipt = await review_folder(browser, graph_selection, expected_items=set())
        mapping_id = receipt["mapping_id"]
        mapping = f"mappings/{mapping_id}"
        activated = await browser.post(f"{mapping}/apply", json=activation_request(receipt))
        assert activated.status_code == 200, activated.text
        baseline = await finished(browser, await queue_sync(browser, mapping))
        assert baseline["status"] == "succeeded"
        previous_cycle, previous_terminal = cycle(source_database, mapping_id)
        assert previous_terminal is None
        provider_http.put(Entry("known", "Known.bin", "selected", "application/octet-stream", b"known"))
        provider_http.put(Entry("unversioned", "Unversioned.pdf", "selected", PDF, b"pending", version=None))
        path = await queue_sync(browser, mapping)
        partial = await finished(browser, path)
        assert (partial["status"], partial["completion_outcome"]) == ("partial", None)
        observed = observed_versions(source_database, mapping_id)
        assert observed["known"] == ("v1", "SOURCE_FORMAT_UNSUPPORTED", None)
        assert observed["unversioned"] == (None, "SOURCE_FORMAT_UNSUPPORTED", None)
        held_cycle, held_terminal = cycle(source_database, mapping_id)
        assert held_cycle == previous_cycle
        assert held_terminal is not None
        operational = (await get(browser, mapping))["operational"]
        assert operational["last_successful_sync"]["run_id"] == baseline["id"]
