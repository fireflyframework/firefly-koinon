# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Stateful provider journeys through real TCP requests and production adapters."""

import json
from dataclasses import replace
from hashlib import sha256

import pytest
from provider_http_fixture import PDF, WORKBOOK, Entry
from provider_http_fixture import provider_http as provider_http
from test_connection_lifecycle import lifecycle as lifecycle
from test_mapping_review import review as review
from test_source_migration_postgres import source_database as source_database
from test_sync_publication_service import source_files as source_files

from koinon.integrations.content_sources.dtos import Account, SourceScope
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.provider_ports import OperationToken
from koinon.integrations.content_sources.sync_walk import walk_page

PROVIDERS = ("google_drive", "onedrive", "sharepoint")


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_folder_larger_than_one_worker_page_resumes_all_101_files(provider_http, provider):
    scope = SourceScope(Account(provider, "reader"), "drive")
    files = [f"report-{index}" for index in range(101)]
    for identifier in files:
        provider_http.put(Entry(identifier, f"{identifier}.pdf", "selected", PDF, b"report"))
    saved = None
    observed = []
    for page_index in range(len(files)):
        async with provider_http.source(scope, OperationToken(scope.account, "access-one")) as source:
            page = await walk_page(source, scope, "selected", recursive=True, excluded=(), state=saved)
        observed.extend(item.item.item_id for item in page.items)
        saved = json.loads(json.dumps(page.next_state))
        if page_index == 0:
            assert not page.complete and 0 < len(page.items) <= 100
        if page.complete:
            break
        assert saved is not None
    assert page.complete
    assert sorted(observed) == sorted(files)


class Buffer:
    def __init__(self):
        self.data = bytearray()

    async def write(self, chunk):
        self.data.extend(chunk)


async def test_personal_drive_lists_its_root_and_resumes_its_own_changes(provider_http):
    account = Account("google_drive", "reader")
    grant = OperationToken(account, "access-one")
    provider_http.put(Entry("personal-root", "My Drive", None, drive_id=None))
    personal = SourceScope(account, "my-drive")
    shared = SourceScope(account, "drive")
    async with provider_http.source(personal, grant) as mine, provider_http.source(shared, grant) as team:
        home = await mine.root()
        library = await team.root()
        assert home.item_id != library.item_id
        mine_before = await mine.start_cursor()
        team_before = await team.start_cursor()
        provider_http.put(Entry("diary", "Diary.pdf", home.item_id, PDF, b"notes", drive_id=None))
        provider_http.put(Entry("memo", "Memo.pdf", library.item_id, PDF, b"team"))
        assert [item.item_id for item in (await mine.children(home.item_id)).items] == ["diary"]
        assert {item.item_id for item in (await team.children(library.item_id)).items} == {"selected", "memo"}
        provider_http.remove("diary")
        provider_http.remove("memo")
        for adapter, before, identifier in ((mine, mine_before, "diary"), (team, team_before, "memo")):
            page = await adapter.changes(before)
            assert [(change.item_id, change.kind) for change in page.changes] == [
                (identifier, "upsert"),
                (identifier, "removed"),
            ]
            assert page.checkpoint is not None
            assert not (await adapter.changes(page.checkpoint)).changes


async def test_graph_initial_delta_pages_do_not_lose_intervening_edits(provider_http):
    scope = SourceScope(Account("sharepoint", "reader"), "drive")
    grant = OperationToken(scope.account, "access-one")
    guide = Entry("guide", "Guide.pdf", "selected", PDF, b"first")
    provider_http.put(guide)
    provider_http.page_limit = 2
    async with provider_http.source(scope, grant) as source:
        first = await source.changes()
    assert first.next_cursor is not None and first.checkpoint is None
    provider_http.put(replace(guide, name="Revised.pdf"))

    async with provider_http.source(scope, grant) as restarted:
        last = await restarted.changes(first.next_cursor)
        assert last.next_cursor is None and last.checkpoint is not None
        snapshot = [change.item for change in (*first.changes, *last.changes)]
        assert [(item.item_id, item.name) for item in snapshot if item.item_id == "guide"] == [
            ("guide", "Guide.pdf")
        ]
        edited = await restarted.changes(last.checkpoint)
    assert [(change.item_id, change.item.name) for change in edited.changes] == [("guide", "Revised.pdf")]


@pytest.mark.parametrize("provider", ["onedrive", "sharepoint"])
async def test_expired_graph_checkpoint_requires_a_new_folder_scan(provider_http, provider):
    scope = SourceScope(Account(provider, "reader"), "drive")
    grant = OperationToken(scope.account, "access-one")
    async with provider_http.source(scope, grant) as source:
        old = await source.start_cursor()
    guide = Entry("guide", "Guide.pdf", "selected", PDF, b"first")
    provider_http.put(guide)
    provider_http.graph_history_start = len(provider_http.history)

    async with provider_http.source(scope, grant) as source:
        with pytest.raises(SourceError) as expired:
            await source.changes(old)
        assert expired.value.code == "resync_required"
        fresh = await source.start_cursor()
        listing = await source.children("selected")
        assert [item.item_id for item in listing.items] == ["guide"]
        provider_http.put(replace(guide, name="Revised.pdf"))
        changes = await source.changes(fresh)
    assert changes.checkpoint is not None
    assert [(change.kind, change.item.name) for change in changes.changes] == [("upsert", "Revised.pdf")]


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_nested_selection_downloads_exact_bytes_and_resumes_changed_items(provider_http, provider):
    server = provider_http
    server.page_limit = 1
    guide = Entry("guide", "Guide.pdf", "selected", PDF, b"%PDF-local\x00\xff")
    sheet = Entry("sheet", "Sales.xlsx", "nested", WORKBOOK, b"PK\x03\x04local\x00sheet")
    for entry in (
        guide,
        Entry("nested", "Team", "selected"),
        Entry("excluded", "Archive", "selected"),
        sheet,
        Entry("old", "Old.pdf", "excluded", PDF, b"archived"),
    ):
        server.put(entry)
    scope = SourceScope(Account(provider, "reader"), "drive")
    tokens = OperationToken(scope.account, "access-one")
    async with server.source(scope, tokens) as source:
        initial = await source.start_cursor()
        state = None
        entries = {}
        for _ in range(5):
            page = await walk_page(
                source, scope, "selected", recursive=True, excluded=("excluded",), state=state
            )
            entries.update((row.item.item_id, (row.item, row.ancestry)) for row in page.items)
            state = json.loads(json.dumps(page.next_state))
            if page.complete:
                break
        assert page.complete
        assert {key: ancestry for key, (_, ancestry) in entries.items()} == {
            "guide": ("selected",),
            "nested": ("selected",),
            "sheet": ("selected", "nested"),
        }
        for entry in (guide, sheet):
            sink = Buffer()
            receipt = await source.download(entries[entry.id][0], sink, max_bytes=1024)
            assert bytes(sink.data) == entry.content
            assert (receipt.item_id, receipt.version, receipt.sha256) == (
                entry.id,
                entry.version,
                sha256(entry.content).hexdigest(),
            )
    server.put(replace(guide, name="Renamed.pdf", parent="nested", version="v2"))
    server.remove(sheet.id)
    async with server.source(scope, tokens) as restarted:
        first = await restarted.changes(initial)
        assert first.checkpoint is None and first.next_cursor is not None
        assert [(row.item_id, row.kind, row.item.name, row.item.parents) for row in first.changes] == [
            ("guide", "upsert", "Renamed.pdf", ("nested",))
        ]
        last = await restarted.changes(first.next_cursor)
        assert [(row.item_id, row.kind, row.item) for row in last.changes] == [
            ("sheet", "removed" if provider == "google_drive" else "deleted", None)
        ]
        assert last.checkpoint is not None and last.next_cursor is None
        assert (await restarted.changes(last.checkpoint)).changes == ()
    assert {method for method, _, _ in server.requests} == {"GET"}


@pytest.fixture
async def producer(review, provider_http, monkeypatch):
    """Activate the core folder policy before the provider receives the two new files."""
    from io import BytesIO
    from types import SimpleNamespace
    from uuid import uuid4

    import pymupdf
    from flycanon.config import CanonSettings
    from flyquery.config import FlyquerySettings
    from openpyxl import Workbook

    from koinon.integrations.content_sources.acknowledgement import PostgresAcknowledgements
    from koinon.integrations.content_sources.configuration import PostgresPublicationLocations
    from koinon.integrations.content_sources.mapping_v2_dtos import (
        FolderPolicyReviewInput,
        current_folder_processing,
    )
    from koinon.integrations.content_sources.mapping_v2_service import FolderMappings, FolderPolicies
    from koinon.integrations.content_sources.processing_presentation import SourceProcessing
    from koinon.integrations.content_sources.source_publication import SourcePublicationWriter
    from koinon.integrations.content_sources.sync_dtos import SourceControlInput, SourcePolicyApplyInput
    from koinon.integrations.content_sources.sync_intake import SourceSyncIntake
    from koinon.knowledge.bulk.authority import BulkAuthority

    bean = review.context.get_bean
    monkeypatch.setattr(review.service.browser, "source", provider_http.source)
    bean(CanonSettings).pii_policy = "disabled"
    bean(CanonSettings).embedding_dimensions = 64
    bean(FlyquerySettings).pii_scanner = "disabled"
    routing = current_folder_processing(bean(SourceProcessing))
    request = FolderPolicyReviewInput(
        **review.request.model_dump(exclude={"mode", "formats", "schema_version"}),
        schema_version=2,
        source_kind="folder",
        operation_id=str(uuid4()),
        processing_policy={
            "kind": "by_file_type",
            "routing_revision": routing.routing_revision,
            "included_formats": [".pdf", ".xlsx"],
        },
    )
    from folder_execution_fixture import ReviewedFolderWorker

    policies, mappings = bean(FolderPolicies), bean(FolderMappings)
    policies.execution_readiness = mappings.execution_readiness = ReviewedFolderWorker(routing)
    owner, tenant, browser = "issuer|alice", "tenant", "browser-a"
    reviewed = await policies.review(owner, tenant, browser, request)
    await policies.apply(
        owner,
        tenant,
        browser,
        reviewed.mapping_id,
        SourcePolicyApplyInput(
            operation_id=str(uuid4()),
            expected_revision=1,
            review_id=reviewed.policy_id,
            review_digest=reviewed.review_digest,
        ),
    )
    run = await mappings.execute(
        owner,
        tenant,
        reviewed.mapping_id,
        "sync",
        SourceControlInput(operation_id=str(uuid4()), expected_revision=1),
    )

    with pymupdf.open() as document:
        document.new_page().insert_text((72, 72), "Quarterly report from the local provider.")
        pdf = document.tobytes()
    workbook = Workbook()
    workbook.active.append(["Department", "Amount"])
    workbook.active.append(["Finance", 25])
    output = BytesIO()
    workbook.save(output)
    workbook.close()
    contents = {"file": pdf, "sheet": output.getvalue()}
    provider_http.put(Entry("file", "Guide.pdf", "selected", PDF, pdf))
    provider_http.put(Entry("sheet", "Budget.xlsx", "selected", WORKBOOK, contents["sheet"]))
    provider_http.page_limit = 1
    return SimpleNamespace(
        review=review,
        mixed=True,
        contents=contents,
        guard=bean(SourceSyncIntake),
        writer=SourcePublicationWriter(
            bean(SourceSyncIntake),
            bean(BulkAuthority),
            SimpleNamespace(get=lambda: mappings),
            locations=PostgresPublicationLocations(),
            acknowledgements=PostgresAcknowledgements(),
        ),
        run_id=run.run_id,
        admission=SimpleNamespace(
            destination=(
                request.destination.workspace_id,
                request.destination.project_id,
                request.destination.parent_id,
            )
        ),
    )


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_google_folder_worker_publishes_each_download_and_retains_exact_minio_versions(
    producer, source_files, provider_http, source_database, managed_originals, minio, monkeypatch, tmp_path
):
    from contextlib import closing
    from types import SimpleNamespace

    from test_folder_sync_execution_postgres import claim_native, dataset_native, document_native

    from koinon.integrations.content_sources.account_operations import SourceAccountOperations
    from koinon.integrations.content_sources.credentials import SourceCredentialVault
    from koinon.integrations.content_sources.file_intake_repository import SqlFileIntakeRecords
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.settings import ContentSourceSettings
    from koinon.integrations.content_sources.sync_files import SourceFiles
    from koinon.integrations.content_sources.sync_folders import SourceFolders
    from koinon.integrations.content_sources.sync_heartbeat import SourceSyncHeartbeat
    from koinon.integrations.content_sources.sync_runs import SourceRunRepository
    from koinon.integrations.content_sources.sync_worker import SourceSyncWorker
    from koinon.integrations.content_sources.worker_repository import SqlWorkerOperations
    from koinon.knowledge.bulk.execution import BulkExecutor
    from koinon.workers.admission import WorkAdmission, WorkAdmissionSettings

    bean = producer.review.context.get_bean
    mappings, settings = bean(SourceMappings), bean(ContentSourceSettings)
    settings.enabled = settings.synchronization_enabled = True
    accounts = SourceAccountOperations(mappings.connections)
    batches = SimpleNamespace(get=lambda: source_files)
    files = SourceFiles(SqlFileIntakeRecords(producer.writer, mappings, batches), mappings, batches)
    admission = WorkAdmission(WorkAdmissionSettings())
    worker = SourceSyncWorker(
        mappings,
        SourceFolders(producer.writer),
        files,
        None,
        admission,
        settings,
        bean(SourceCredentialVault),
        accounts,
        SourceSyncHeartbeat(SourceRunRepository(), settings),
        SqlWorkerOperations(mappings, accounts),
    )
    aggregate = SimpleNamespace(producer=producer, files=source_files)
    args = ("tenant", "issuer|alice", producer.run_id)
    try:
        for mode, item_id in (("document", "file"), ("dataset", "sheet")):
            for _ in range(16):
                status = await worker.run_once(*args)
                assert status in {"running", "reconciling"}
                with source_database[2].connect() as db:
                    queued = db.exec_driver_sql(
                        "SELECT EXISTS (SELECT 1 FROM lattice_jobs WHERE kind='knowledge.bulk.intake' "
                        "AND status='queued')"
                    ).scalar_one()
                if queued:
                    break
            else:
                pytest.fail(f"The sync worker never queued {item_id}")
            current = await claim_native(aggregate)
            assert current.lease.mode == mode
            if mode == "document":
                port, _, _ = await document_native(current, source_database, tmp_path, enforce_writers=True)
            else:
                port, _, _ = await dataset_native(
                    current, source_database, tmp_path, monkeypatch, enforce_writers=True
                )
            port.retained = SimpleNamespace(get=managed_originals)
            executor = BulkExecutor(
                current.queue, source_files.storage, SimpleNamespace(get=lambda port=port: port)
            )
            await executor.execute(current.lease)
            with source_database[2].connect() as db:
                status, key, version = db.exec_driver_sql(
                    "SELECT j.status, v.key, v.version_id FROM lattice_jobs j "
                    "JOIN koinon_content_imports i ON i.intake_item_id=%s "
                    "JOIN koinon_content_original_versions v ON v.attempt_id=i.id WHERE j.id=%s",
                    (current.lease.item_id, current.lease.job_id),
                ).one()
            assert status == "succeeded"
            response = minio[0].get_object(Bucket="retained-bucket", Key=key, VersionId=version)
            with closing(response["Body"]) as body:
                assert body.read() == producer.contents[item_id]
        for _ in range(16):
            status = await worker.run_once(*args)
            if status not in {"running", "reconciling"}:
                break
        assert status == "succeeded"
        with source_database[2].connect() as db:
            assert (
                db.exec_driver_sql(
                    "SELECT completion_outcome FROM koinon_content_sync_runs WHERE id=%s", (producer.run_id,)
                ).scalar_one()
                == "changes_applied"
            )
        # One PDF and one worksheet beneath the selected folder share this provider budget.
        metadata_reads = [
            path
            for method, path, query in provider_http.requests
            if method == "GET" and path.startswith("/drive/v3/files/") and "alt" not in query
        ]
        assert {"/drive/v3/files/file", "/drive/v3/files/sheet"} <= set(metadata_reads)
        assert len(metadata_reads) <= 441
        downloads = [path for _, path, query in provider_http.requests if query.get("alt") == "media"]
        assert downloads == ["/drive/v3/files/file", "/drive/v3/files/sheet"]
    finally:
        admission.close_workers()
