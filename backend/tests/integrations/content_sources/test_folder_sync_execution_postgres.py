# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Mixed-folder execution retains exact per-file routing on real PostgreSQL."""

from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import func, inspect, select
from test_connection_lifecycle import lifecycle as lifecycle
from test_file_processing import accepted_policy, capabilities
from test_mapping_policy_service import empty_listing as empty_listing
from test_mapping_review import review as review
from test_source_concurrency_postgres import source_sessions as source_sessions
from test_source_migration_postgres import load
from test_source_migration_postgres import source_database as source_database
from test_sync_publication_service import producer as producer
from test_sync_publication_service import source_files as source_files

from koinon.integrations.content_sources.dtos import Account, RemoteItem, SourceScope
from koinon.integrations.content_sources.entities import PersonalSourceConnection
from koinon.integrations.content_sources.lifecycle import _no_remote_unit
from koinon.integrations.content_sources.mapping_entities import SourceMapping
from koinon.integrations.content_sources.mapping_v2_dtos import AcceptedFolderMappingPolicy
from koinon.integrations.content_sources.read_authority import source_authority
from koinon.integrations.content_sources.sync_checkpoints import SourceCheckpoints
from koinon.integrations.content_sources.sync_entities import (
    SourceFileProcessingResolution,
    SourceMappingPolicy,
    SourcePolicyOperation,
    SourceSyncRun,
    SourceSyncState,
    SourceSyncWork,
)
from koinon.integrations.content_sources.sync_runs import SourceRunRepository
from koinon.integrations.content_sources.sync_walk import WalkItem, WalkPage
from koinon.jobs.entities import Job
from koinon.security.authority import primary_authority

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed-nested"], indirect=True)
async def test_folder_worker_publishes_parent_before_admitting_nested_file(producer):
    from koinon.catalog.entities import CatalogEntry
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.settings import ContentSourceSettings
    from koinon.integrations.content_sources.sync_folders import SourceFolders
    from koinon.integrations.content_sources.sync_worker import SourceSyncWorker
    from koinon.integrations.content_sources.worker_repository import SqlWorkerOperations

    value = producer
    mappings = value.review.context.get_bean(SourceMappings)
    worker = SourceSyncWorker(
        mappings,
        SourceFolders(value.writer),
        None,
        None,
        None,
        value.review.context.get_bean(ContentSourceSettings),
        None,
        None,
        None,
        SqlWorkerOperations(mappings, None),
    )
    pending = await worker._pending(value.execution)
    assert len(pending) == 1 and pending[0].items[0].object_id == value.pins[0].object_id
    assert await worker.dispatch(pending[0], value.execution) == "acknowledged"
    nested = await worker._pending(value.execution)
    assert len(nested) == 1 and nested[0].items[0].object_id == value.pins[1].object_id
    async with primary_authority():
        session = value.guard._require_session()
        folder = await session.get(CatalogEntry, nested[0].destination[2])
        assert folder.name == "Finance" and folder.kind == "collection"
        work = await session.get(SourceSyncWork, nested[0].items[0].work_id)
        resolution = await session.get(SourceFileProcessingResolution, work.processing_resolution_id)
        assert resolution.resolved_mode == "dataset"


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed-nested-batch"], indirect=True)
async def test_folder_worker_finds_ready_parent_after_a_full_batch_of_blocked_children(producer):
    from koinon.catalog.entities import CatalogEntry
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.settings import ContentSourceSettings
    from koinon.integrations.content_sources.sync_folders import SourceFolders
    from koinon.integrations.content_sources.sync_worker import SourceSyncWorker
    from koinon.integrations.content_sources.worker_repository import SqlWorkerOperations

    value = producer
    mappings = value.review.context.get_bean(SourceMappings)
    worker = SourceSyncWorker(
        mappings,
        SourceFolders(value.writer),
        None,
        None,
        None,
        value.review.context.get_bean(ContentSourceSettings),
        None,
        None,
        None,
        SqlWorkerOperations(mappings, None),
    )
    assert len(value.pins) == 102
    pending = await worker._pending(value.execution)
    assert [item.items[0].object_id for item in pending] == [value.pins[-1].object_id]
    assert await worker.dispatch(pending[0], value.execution) == "acknowledged"

    children = await worker._pending(value.execution)
    assert len(children) == 100
    assert [item.items[0].object_id for item in children] == [pin.object_id for pin in value.pins[:100]]
    destinations = {item.destination for item in children}
    assert len(destinations) == 1
    async with primary_authority():
        session = value.guard._require_session()
        folder = await session.get(CatalogEntry, children[0].destination[2])
        assert folder.name == "Finance" and folder.kind == "collection"
        assert folder.parent_id == value.admission.destination[2]
        resolutions = list(
            (
                await session.scalars(
                    select(SourceFileProcessingResolution)
                    .join(
                        SourceSyncWork,
                        SourceSyncWork.processing_resolution_id == SourceFileProcessingResolution.id,
                    )
                    .where(SourceSyncWork.id.in_([item.items[0].work_id for item in children]))
                )
            ).all()
        )
        assert len(resolutions) == 100 and all(item.resolved_mode == "dataset" for item in resolutions)


@pytest.fixture
async def folder_execution(source_sessions, source_database):
    sessions, uri = source_sessions
    _, role, _ = source_database
    with psycopg.connect(uri) as connection:
        for table in (
            "lattice_jobs",
            "koinon_content_policies",
            "koinon_content_sync_states",
            "koinon_content_sync_runs",
            "koinon_content_sync_work",
            "koinon_content_sync_observations",
            "koinon_content_folder_publications",
            "koinon_content_file_processing_resolutions",
            "koinon_content_imported_versions",
            "koinon_content_sync_completion_evidence",
            "koinon_content_policy_operations",
        ):
            load("deploy/provision_roles.py").grant_table(connection, table, role)
    current = capabilities()
    selected = AcceptedFolderMappingPolicy(
        schema_version=2,
        source_kind="folder",
        connection_id="connection",
        drive_id="drive",
        root_id="mixed-root",
        recursive=True,
        removal_policy="pause_for_review",
        destination={"workspace_id": "workspace", "project_id": "project", "parent_id": "folder"},
        processing_policy=accepted_policy(current),
    )
    operation, receipt = str(uuid4()), str(uuid4())
    async with sessions.begin() as session:
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        connection = await session.get(PersonalSourceConnection, "connection")
        connection.config_fingerprint = "a" * 64
        authority, digest = source_authority(connection)
        previous = await session.get(SourceMapping, "mapping")
        values = {attr.key: getattr(previous, attr.key) for attr in inspect(SourceMapping).column_attrs}
        values.update(
            id="mixed", root_id="mixed-root", schema_version=2, request_json=selected.model_dump(mode="json")
        )
        session.add(SourceMapping(**values))
        await session.flush()
        session.add(
            SourceMappingPolicy(
                id="mixed-policy",
                tenant_id="retained",
                owner="issuer|alice",
                mapping_id="mixed",
                revision=1,
                mapping_revision=1,
                schema_version=2,
                api_version=2,
                authority_sha256=digest,
                policy_sha256="b" * 64,
                root_ancestry_json=["mixed-root"],
                policy_json={
                    "api_version": 2,
                    "request": selected.model_dump(mode="json"),
                    "authority": authority,
                    "root_kind": "folder",
                    "processing_revision": selected.processing_policy.processing_revision,
                },
                review_id="mixed-review",
                review_digest="c" * 64,
                review_expires_at=now + timedelta(hours=1),
                accepted_by="issuer|alice",
                accepted_session_hash="d" * 64,
                accepted_operation_id=operation,
                accepted_at=now,
            )
        )
        await session.flush()
        session.add(
            SourcePolicyOperation(
                id=receipt,
                tenant_id="retained",
                owner="issuer|alice",
                operation_id=operation,
                action="apply",
                api_version=2,
                mapping_id="mixed",
                policy_id="mixed-policy",
                expected_policy_revision=1,
                result_policy_revision=1,
                payload_sha256="e" * 64,
                result_json=dict(
                    schema="koinon.source-policy-operation.v2",
                    receipt_id=receipt,
                    operation_id=operation,
                    action="apply",
                    mapping_id="mixed",
                    policy_id="mixed-policy",
                    expected_policy_revision=1,
                    result_policy_revision=1,
                    review_digest="c" * 64,
                    review_expires_at=(now + timedelta(hours=1)).isoformat(),
                    disposition="accepted",
                ),
            )
        )
        await session.flush()
        session.add(
            SourceSyncState(
                mapping_id="mixed",
                tenant_id="retained",
                accepted_policy_id="mixed-policy",
                enabled=True,
                scan_generation=1,
                scan_max_items=100,
                scan_observed_count=0,
            )
        )
        session.add(
            Job(
                id="mixed-job",
                tenant_id="retained",
                resource_id="mixed",
                kind="content.source.reconcile",
                idempotency_key="mixed",
                payload_hash="e" * 64,
                payload={},
                status="queued",
                available_at=now,
            )
        )
        await session.flush()
        session.add(
            SourceSyncRun(
                id="mixed-run",
                tenant_id="retained",
                mapping_id="mixed",
                policy_id="mixed-policy",
                mapping_revision=1,
                connection_revision=connection.revision,
                job_id="mixed-job",
                trigger_kind="manual",
                operation_id=str(uuid4()),
                payload_sha256="e" * 64,
                status="queued",
                scan_generation=1,
                processing_revision=selected.processing_policy.processing_revision,
            )
        )
        await session.flush()
        lease = await SourceRunRepository(session=session).claim(
            "retained", "issuer|alice", "mixed-run", "worker"
        )
        assert lease is not None, "Expected the queued folder run to be claimable immediately"
    return SimpleNamespace(sessions=sessions, lease=lease, capabilities=current, policy=selected)


async def test_mixed_checkpoint_admits_distinct_immutable_file_routes_and_replays(folder_execution):
    value = folder_execution
    scope = SourceScope(Account("google_drive", "provider-alice"), "drive")
    page = WalkPage(
        tuple(
            WalkItem(
                RemoteItem(
                    scope,
                    identifier,
                    name,
                    "file",
                    "v1",
                    128,
                    "application/octet-stream",
                    ("mixed-root",),
                    True,
                ),
                ("mixed-root",),
            )
            for identifier, name in (("guide", "Guide.pdf"), ("budget", "Budget.xlsx"))
        ),
        None,
        True,
        2,
    )
    async with value.sessions.begin() as session:
        pins = await SourceCheckpoints(session=session).append(
            value.lease, 0, page, cursor_ciphertext=None, processing_capabilities=value.capabilities
        )
    async with value.sessions.begin() as session:
        repeated = await SourceCheckpoints(session=session).append(
            value.lease, 0, page, cursor_ciphertext=None, processing_capabilities=value.capabilities
        )
        resolutions = list((await session.scalars(select(SourceFileProcessingResolution))).all())
        work = list(
            (await session.scalars(select(SourceSyncWork).where(SourceSyncWork.mapping_id == "mixed"))).all()
        )
    assert repeated == pins and len(pins) == 2
    assert {(row.resolved_mode, row.resolved_format) for row in resolutions} == {
        ("document", ".pdf"),
        ("dataset", ".xlsx"),
    }
    assert {row.processing_resolution_id for row in work} == {row.id for row in resolutions}
    assert all(row.status == "admitted" for row in work)
    assert all(len(row.resolution_sha256) == 64 and row.policy_id == "mixed-policy" for row in resolutions)


async def test_folder_checkpoint_keeps_unsupported_and_intentionally_unselected_distinct(folder_execution):
    value = folder_execution
    scope = SourceScope(Account("google_drive", "provider-alice"), "drive")
    page = WalkPage(
        tuple(
            WalkItem(
                RemoteItem(
                    scope,
                    identifier,
                    name,
                    "file",
                    "v1",
                    128,
                    "application/octet-stream",
                    ("mixed-root",),
                    True,
                ),
                ("mixed-root",),
            )
            for identifier, name in (("unknown", "Archive.zip"), ("unselected", "Notes.docx"))
        ),
        None,
        True,
        2,
    )
    async with value.sessions.begin() as session:
        await SourceCheckpoints(session=session).append(
            value.lease, 0, page, cursor_ciphertext=None, processing_capabilities=value.capabilities
        )
    async with value.sessions() as session:
        rows = list(
            (await session.scalars(select(SourceSyncWork).where(SourceSyncWork.mapping_id == "mixed"))).all()
        )
        resolutions = list((await session.scalars(select(SourceFileProcessingResolution))).all())
    assert {row.error_code for row in rows} == {"SOURCE_FORMAT_UNSUPPORTED", "SOURCE_FORMAT_UNSELECTED"}
    assert all(row.status == "skipped" and row.processing_resolution_id is None for row in rows)
    assert resolutions == []


@pytest.mark.parametrize(
    "name,configuration,reason,success",
    [
        ("Archive.zip", {}, "SOURCE_FORMAT_UNSUPPORTED", False),
        ("Notes.docx", {}, "SOURCE_FORMAT_UNSELECTED", True),
        ("Budget.xlsx", {"dataset_available": False}, "SOURCE_PARSER_UNAVAILABLE", False),
        ("New.md", {"extra_document": (".md",)}, "SOURCE_FORMAT_REVIEW_REQUIRED", False),
        ("Budget.xlsx", {"dataset_revision": "d" * 64}, "SOURCE_PROCESSING_CHANGED", False),
    ],
)
async def test_unprocessed_files_only_complete_when_intentionally_excluded(
    folder_execution, name, configuration, reason, success
):
    from koinon.integrations.content_sources.sync_controls import SyncAuthorityCapture

    value = folder_execution
    scope = SourceScope(Account("google_drive", "provider-alice"), "drive")
    item = RemoteItem(
        scope, "unprocessed", name, "file", "v1", 128, "application/octet-stream", ("mixed-root",), True
    )
    async with value.sessions.begin() as session:
        pins = await SourceCheckpoints(session=session).append(
            value.lease,
            0,
            WalkPage((WalkItem(item, ("mixed-root",)),), None, True, 1),
            cursor_ciphertext=None,
            processing_capabilities=capabilities(**configuration),
        )
    async with value.sessions.begin() as session:
        policy = await session.get(SourceMappingPolicy, "mixed-policy")
        run = await session.get(SourceSyncRun, value.lease.run_id)
        capture = SyncAuthorityCapture(
            value.lease.connection_revision,
            policy.authority_sha256,
            policy.id,
            policy.policy_sha256,
            run.processing_revision,
        )
        settled = await SourceRunRepository(session=session).settle(value.lease, capture=capture)
        assert settled is not None
        assert settled.can_advance_feed is (success or reason == "SOURCE_FORMAT_UNSUPPORTED")
    async with value.sessions() as session:
        work = await session.get(SourceSyncWork, pins[0].work_id)
        run = await session.get(SourceSyncRun, value.lease.run_id)
        assert work.error_code == reason and work.attempt_id is None
        assert work.processing_resolution_id is None
        assert run.status == ("succeeded" if success else "partial")
        assert run.completion_outcome == ("no_changes" if success else None)


@pytest.fixture
async def mixed_intake(producer, source_files, monkeypatch):
    from koinon.integrations.content_sources.dtos import DownloadReceipt
    from koinon.integrations.content_sources.file_intake_repository import SqlFileIntakeRecords
    from koinon.integrations.content_sources.lifecycle import _no_remote_unit
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.settings import ContentSourceSettings
    from koinon.integrations.content_sources.sync_files import SourceFiles
    from koinon.integrations.content_sources.sync_worker import SourceSyncWorker
    from koinon.integrations.content_sources.worker_repository import SqlWorkerOperations
    from koinon.knowledge.bulk.entities import BulkItem

    value = producer
    mappings = value.review.context.get_bean(SourceMappings)
    original = mappings.browser.source

    @asynccontextmanager
    async def remote(scope, tokens):
        async with original(scope, tokens) as adapter:

            async def download(item, sink, *, max_bytes, export_mime):
                _no_remote_unit()
                content = value.contents[item.item_id]
                assert len(content) <= max_bytes
                await sink.write(content)
                return DownloadReceipt(
                    scope,
                    item.item_id,
                    item.version,
                    len(content),
                    sha256(content).hexdigest(),
                    export_mime or item.mime_type,
                )

            adapter.download = download
            yield adapter

    monkeypatch.setattr(mappings.browser, "source", remote)
    batches = SimpleNamespace(get=lambda: source_files)
    files = SourceFiles(
        SqlFileIntakeRecords(value.writer, mappings, batches),
        mappings,
        batches,
    )
    worker = SourceSyncWorker(
        mappings,
        None,
        files,
        None,
        None,
        value.review.context.get_bean(ContentSourceSettings),
        None,
        None,
        None,
        SqlWorkerOperations(mappings, None),
    )
    for pin in value.pins:
        admission = replace(value.admission, items=(pin,))
        assert await worker.dispatch(admission, value.execution) == "unresolved"
        assert await worker.dispatch(admission, value.execution) == "unresolved"
    async with primary_authority():
        items = list((await value.guard._require_session().scalars(select(BulkItem))).all())
        jobs = [
            SimpleNamespace(item_id=item.id, job_id=item.job_id, batch_id=item.batch_id) for item in items
        ]
    return SimpleNamespace(producer=value, files=source_files, jobs=jobs, worker=worker)


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed"], indirect=True)
async def test_folder_intake_pins_each_native_mode_to_its_resolution(mixed_intake):
    from koinon.integrations.content_sources.import_entities import SourceImportAttempt
    from koinon.integrations.content_sources.publication_entities import SourcePublicationBaseline
    from koinon.knowledge.bulk.entities import BulkItem
    from koinon.security.authority import primary_authority

    value, jobs = mixed_intake.producer, mixed_intake.jobs
    async with primary_authority():
        session = value.guard._require_session()
        items = list(
            (
                await session.scalars(select(BulkItem).where(BulkItem.id.in_([job.item_id for job in jobs])))
            ).all()
        )
        attempts = list((await session.scalars(select(SourceImportAttempt))).all())
        headers = list((await session.scalars(select(SourcePublicationBaseline))).all())
        resolutions = list((await session.scalars(select(SourceFileProcessingResolution))).all())
    assert {item.mode for item in items} == {"document", "dataset"}
    assert len(attempts) == len(headers) == len(resolutions) == 2
    assert {row.processing_resolution_id for row in attempts} == {row.id for row in resolutions}
    assert all(row.evidence_version == 2 and row.resolution_sha256 for row in headers)


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed"], indirect=True)
@pytest.mark.parametrize("item_id", ["file", "sheet"])
@pytest.mark.parametrize("transfer", ["truncated", "complete", "unknown_size"])
async def test_replacement_rejects_truncated_binary_download_before_reservation(
    mixed_intake, item_id, transfer
):
    from pyfly.kernel import ConflictException

    from koinon.integrations.content_sources.file_processing import resolve_file_processing
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.mapping_v2_dtos import (
        current_folder_processing,
        parse_mapping_policy,
    )
    from koinon.integrations.content_sources.replacement_repository import SqlReplacementAttempts

    value = mixed_intake.producer
    mappings = value.review.context.get_bean(SourceMappings)
    item = value.remote_item if item_id == "file" else value.changed["items"][item_id]
    async with primary_authority():
        session = value.guard._require_session()
        policy = await session.get(SourceMappingPolicy, value.execution.policy_id)
        selected = parse_mapping_policy(policy.policy_json["request"])
    choice = resolve_file_processing(
        item, selected.processing_policy, current_folder_processing(mappings.processing)
    )
    if transfer == "truncated":
        value.contents[item_id] = value.contents[item_id][:-1]
    elif transfer == "unknown_size":
        item = replace(item, size_bytes=None)
    replacement = SqlReplacementAttempts(value.writer, mappings, None, None)
    if transfer == "truncated":
        with pytest.raises(ConflictException) as failure:
            await replacement._download(
                value.admission, value.execution, selected.connection_id, item, choice, mixed_intake.files
            )
        assert failure.value.code == "SOURCE_REPLACEMENT_CHANGED"
    else:
        assert (
            await replacement._download(
                value.admission, value.execution, selected.connection_id, item, choice, mixed_intake.files
            )
            == value.contents[item_id]
        )
    assert (
        mixed_intake.files.storage.scratch.available_bytes
        == mixed_intake.files.storage.scratch.capacity_bytes
    )


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed"], indirect=True)
async def test_replacement_export_compares_exported_bytes_instead_of_google_native_size(mixed_intake):
    from koinon.integrations.content_sources.file_processing import resolve_file_processing
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.mapping_v2_dtos import (
        current_folder_processing,
        parse_mapping_policy,
    )
    from koinon.integrations.content_sources.replacement_repository import SqlReplacementAttempts

    value = mixed_intake.producer
    mappings = value.review.context.get_bean(SourceMappings)
    item = replace(
        value.changed["items"]["sheet"], size_bytes=1, mime_type="application/vnd.google-apps.spreadsheet"
    )
    async with primary_authority():
        policy = await value.guard._require_session().get(SourceMappingPolicy, value.execution.policy_id)
        selected = parse_mapping_policy(policy.policy_json["request"])
    choice = resolve_file_processing(
        item, selected.processing_policy, current_folder_processing(mappings.processing)
    )
    assert choice.reason is None and choice.export_mime is not None
    replacement = SqlReplacementAttempts(value.writer, mappings, None, None)
    actual = await replacement._download(
        value.admission, value.execution, selected.connection_id, item, choice, mixed_intake.files
    )
    assert actual == value.contents["sheet"] and len(actual) != item.size_bytes


@pytest.fixture
async def folder_projection(request, source_database):
    """Provision an independent Canon writer for the opt-in disposable TLS collection."""
    if not request.param:
        yield None
        return

    import json
    import os
    import secrets
    from pathlib import Path

    from flycanon.core.services.retrieval.chroma_store import JsonChromaVectorStore
    from flycanon.core.services.retrieval.projection_ports import BoundSearchProjection
    from psycopg import sql

    config = os.environ.get("KOINON_CHROMA_RUNTIME_CONFIG")
    if not config:
        pytest.skip("Requires the disposable 64-dimensional TLS Chroma qualification collection")
    settings = json.loads(Path(config).read_text())
    assert settings.pop("fixture") == "koinon-disposable-chroma-1.5.9"
    assert settings["endpoint"].startswith("https://127.0.0.1:")
    assert settings["collection_name"] == "koinon_runtime_qualification"
    assert settings["dimension"] == 64
    settings["api_key"] = Path(settings.pop("token_file")).read_text()
    target = source_database[0]
    role = "folder_canon_" + uuid4().hex
    password = secrets.token_urlsafe()
    with psycopg.connect(target.render_as_string(hide_password=False), autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN NOINHERIT NOBYPASSRLS PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(password)
            )
        )
        try:
            async with JsonChromaVectorStore(**settings) as transport:
                yield (
                    BoundSearchProjection(1, "folder-test", transport),
                    target.set(username=role, password=password),
                )
        finally:
            admin.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
            admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


async def assert_projected_revision(engine, projection, attempt, resolution):
    import json

    with engine.connect() as connection:
        target, payload, state = connection.exec_driver_sql(
            "SELECT target,payload,state FROM canon_revision.projection_targets "
            "WHERE target->>'attempt_id'=%s",
            (str(attempt),),
        ).one()
    assert state == "ready"
    assert (target["source_revision"], target["processor_revision"]) == resolution
    receipt = await projection.transport.verify_generation(
        json.loads(payload)["records"],
        namespace=f"t/{target['tenant_id']}/w/{target['workspace_id']}",
        generation_id=target["generation_id"],
        manifest_sha256=target["manifest_digest"],
        incarnation=projection.collection_incarnation,
    )
    assert receipt.record_count == target["record_count"] == 1


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed"], indirect=True)
@pytest.mark.parametrize(
    ("local_edit", "folder_projection"),
    [
        pytest.param(False, False, id="False"),
        pytest.param(True, False, id="True"),
        pytest.param(False, True, id="chroma"),
    ],
    indirect=["folder_projection"],
)
async def test_one_folder_publishes_real_pdf_and_workbook_and_recovers_without_reprocessing(
    mixed_intake,
    source_database,
    tmp_path,
    monkeypatch,
    managed_originals,
    local_edit,
    folder_projection,
):
    from unittest.mock import create_autospec

    from koinon.integrations.content_sources.publication_entities import SourcePublicationBaseline
    from koinon.jobs.entities import Job
    from koinon.knowledge.adapters import NativeDomains
    from koinon.knowledge.bulk.native import NativeBulkIntake

    value, files = mixed_intake.producer, mixed_intake.files

    def retention_provider():
        store = managed_originals()
        return SimpleNamespace(get=lambda: store)

    receipts = {}
    native_ports = {}
    for _ in range(2):
        current = await claim_native(mixed_intake)
        lease, content = current.lease, current.content
        queue = current.queue
        if lease.mode == "dataset":
            port, calls, _ = await dataset_native(
                current, source_database, tmp_path, monkeypatch, enforce_writers=True
            )
            domains = port.facade().domains
            model_connections = create_autospec(NativeDomains, instance=True).model_connections
            model_connections.side_effect = domains.model_connections
            domains.model_connections = model_connections
        else:
            port, calls, _ = await document_native(
                current, source_database, tmp_path, enforce_writers=True, folder_projection=folder_projection
            )
        port.retained = retention_provider()
        native_ports[lease.mode] = port
        receipt = await port.execute(lease, content)
        assert receipt.sha256 == sha256(content).hexdigest() and receipt.size_bytes == len(content)
        if lease.mode == "dataset":
            assert len(receipt.tables) == 1 and receipt.tables[0].n_rows_actual == 2
            with source_database[2].begin() as connection:
                assert connection.exec_driver_sql(
                    "SELECT structured_revision.hold_publication("
                    "%s,%s,%s,%s,%s,%s,%s,receipt_json::jsonb) "
                    "FROM public.flyquery_bulk_operations WHERE id=%s",
                    (
                        lease.tenant_id,
                        receipt.native_workspace_id,
                        receipt.native_asset_id,
                        lease.item_id,
                        receipt.native_file_id,
                        receipt.source_attempt_id,
                        receipt.source_publication_sha256,
                        lease.item_id,
                    ),
                ).scalar_one()
        else:
            assert receipt.n_chunks == 1 and any(
                "Complete mixed folder document." in text for batch in calls for text in batch
            )
            with source_database[2].begin() as connection:
                assert connection.exec_driver_sql(
                    "SELECT canon_revision.hold_promotion(%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        lease.tenant_id,
                        receipt.native_workspace_id,
                        receipt.native_source_id,
                        "upload:" + lease.source_id,
                        receipt.source_attempt_id,
                        receipt.source_publication_sha256,
                        receipt.source_version_id,
                        receipt.extraction_id,
                    ),
                ).scalar_one()
        call_count = len(calls)
        restarted = NativeBulkIntake(port.facades, files.records, queue, retention_provider())
        assert (await restarted.inspect_committed(lease)).receipt == receipt
        await restarted.acknowledge(lease, receipt)
        await restarted.acknowledge(lease, receipt)
        assert len(calls) == call_count
        async with primary_authority():
            session = value.guard._require_session()
            header = await session.get(SourcePublicationBaseline, receipt.source_attempt_id)
            assert header.descriptor_json["schema"] == "koinon.source-publication-descriptor.v3"
            assert header.acknowledgement_json["schema"] == "koinon.source-publication-acknowledgement.v2"
            assert header.acknowledgement_json["resolution_sha256"] == header.resolution_sha256
            assert (await session.get(Job, lease.job_id)).status == "succeeded"
            if folder_projection and lease.mode == "document":
                resolved = await session.get(SourceFileProcessingResolution, header.processing_resolution_id)
                revisions = resolved.remote_version, resolved.processing_revision
        if folder_projection and lease.mode == "document":
            await assert_projected_revision(
                source_database[2], folder_projection[0], receipt.source_attempt_id, revisions
            )
        receipts[lease.mode] = receipt
    assert set(receipts) == {"document", "dataset"}
    from koinon.integrations.content_sources.mapping_v2_service import FolderMappings
    from koinon.integrations.content_sources.sync_entities import SourceSyncCompletionEvidence

    mappings = value.review.context.get_bean(FolderMappings)
    async with primary_authority():
        session = value.guard._require_session()
        mapping = await session.get(SourceMapping, value.admission.mapping_id)
        policy = await session.get(SourceMappingPolicy, value.execution.policy_id)
    capture = await mappings.remote_capture(value.admission.owner, value.admission.tenant_id, mapping, policy)
    async with primary_authority(read_only=False):
        await value.writer.authority.source_destination(value.admission)
        session = value.guard._require_session()
        assert await SourceRunRepository(session=session).finish(value.execution, capture=capture)
    async with primary_authority():
        session = value.guard._require_session()
        run = await session.get(SourceSyncRun, value.admission.run_id)
        evidence = list((await session.scalars(select(SourceSyncCompletionEvidence))).all())
        assert run.completion_outcome == "changes_applied" and run.completion_evidence_version == 2
        assert len(evidence) == 2
        assert all(
            row.evidence_version == 2 and row.processing_resolution_id and row.resolution_sha256
            for row in evidence
        )
    unchanged, pins = await next_folder_scan(mixed_intake)
    async with primary_authority(read_only=False):
        session = value.guard._require_session()
        assert await SourceRunRepository(session=session).finish(unchanged, capture=capture)
    async with primary_authority():
        session = value.guard._require_session()
        run = await session.get(SourceSyncRun, unchanged.run_id)
        assert run.completion_outcome == "no_changes"
        assert {pin.work_id for pin in pins} == {pin.work_id for pin in value.pins}
    value.changed.update(version="v2", name="Guide.xlsx")
    changed, changed_pins = await next_folder_scan(mixed_intake)
    async with primary_authority():
        session = value.guard._require_session()
        document = await session.get(SourceSyncWork, changed_pins[0].work_id)
        assert (document.status, document.error_code) == ("conflict", "SOURCE_PROCESSING_KIND_CHANGED")
        assert document.attempt_id is None and document.processing_resolution_id is None
    async with primary_authority(read_only=False):
        session = value.guard._require_session()
        assert await SourceRunRepository(session=session).finish(changed, capture=capture)
    async with primary_authority():
        session = value.guard._require_session()
        assert (await session.get(SourceSyncRun, changed.run_id)).status == "partial"
        assert len(list((await session.scalars(select(SourcePublicationBaseline))).all())) == 2
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.replacement_repository import SqlReplacementAttempts
    from koinon.integrations.content_sources.sync_replacement import SourceReplacements

    value.changed.update(version="v3", name="Guide.pdf")
    value.changed["items"]["sheet"] = replace(value.changed["items"]["sheet"], version="v2")
    replacement, replacement_pins = await next_folder_scan(mixed_intake)
    page = await mappings.run_items(value.admission.owner, value.admission.tenant_id, replacement.run_id)
    updates = {item.object_id: item for item in page.items}
    for pin in replacement_pins:
        item = updates[pin.object_id]
        assert item.last_publication is not None
        assert item.last_publication.remote_version == "v1"
        assert item.last_publication.searchable
        assert item.last_publication.published_at <= item.updated_at
        assert item.remote_version != item.last_publication.remote_version
        assert item.status != "searchable"
    attempts = SqlReplacementAttempts(
        value.writer,
        value.review.context.get_bean(SourceMappings),
        None,
        SimpleNamespace(get=lambda: files),
        retained=SimpleNamespace(get=managed_originals),
    )
    replacements = SourceReplacements(attempts)
    if local_edit:
        from pyfly.kernel import ConflictException
        from sqlalchemy import update

        from koinon.catalog.entities import CatalogEntry
        from koinon.integrations.content_sources.import_entities import SourceImportAttempt

        async with primary_authority(read_only=False):
            session = value.guard._require_session()
            header = await session.get(SourcePublicationBaseline, receipts["document"].source_attempt_id)
            row = await session.get(CatalogEntry, header.asset_id)
            original_name = row.name
            await session.execute(
                update(CatalogEntry).where(CatalogEntry.id == row.id).values(name="Local edit")
            )
            await session.execute(
                update(CatalogEntry).where(CatalogEntry.id == row.id).values(name=original_name)
            )
        admission = replace(value.admission, run_id=replacement.run_id, items=(replacement_pins[0],))
        with pytest.raises(ConflictException):
            await attempts._capture(admission, replacement)
        async with primary_authority():
            session = value.guard._require_session()
            assert len(list((await session.scalars(select(SourceImportAttempt))).all())) == 2
            work = await session.get(SourceSyncWork, replacement_pins[0].work_id)
            assert work.attempt_id is None
        return
    from koinon.integrations.content_sources.replacement_preview import SourceReplacementPreviews
    from koinon.integrations.content_sources.replacement_preview_repository import (
        SqlReplacementPreviewRecords,
    )
    from koinon.integrations.content_sources.settings import ContentSourceSettings
    from koinon.integrations.content_sources.sync_dtos import SourceReplacementPreviewInput
    from koinon.knowledge.bulk.dataset_native import DatasetBulkNative

    pipeline = native_ports["dataset"].facade().domains._resolve(DatasetBulkNative).pipeline
    previews = SourceReplacementPreviews(
        attempts.mappings,
        SimpleNamespace(get=lambda: files),
        SimpleNamespace(get=lambda: pipeline),
        value.review.context.get_bean(ContentSourceSettings),
        attempts.mappings.processing,
        SqlReplacementPreviewRecords(attempts.mappings, attempts.mappings.processing),
    )
    preview = await previews.preview(
        value.admission.owner,
        value.admission.tenant_id,
        "browser-a",
        value.admission.mapping_id,
        replacement_pins[1].object_id,
        SourceReplacementPreviewInput(
            expected_revision=value.admission.mapping_revision, remote_version="v2"
        ),
    )
    assert len(preview.previous_members) == len(preview.new_members) == 1
    for pin in replacement_pins:
        admission = replace(value.admission, run_id=replacement.run_id, items=(pin,))
        _, _, _, choice, baseline = await attempts._capture(admission, replacement)
        assert choice.mode == ("document" if pin.object_id == value.pins[0].object_id else "dataset")
        assert baseline.evidence_version == 2
        from koinon.knowledge.bulk.dataset_native import DatasetBulkNative
        from koinon.knowledge.content import ContentUpdates

        port = native_ports[choice.mode]
        updates = ContentUpdates(port.facade())
        pipeline = native_ports["dataset"].facade().domains._resolve(DatasetBulkNative).pipeline
        attempts.updates = SimpleNamespace(get=lambda updates=updates: updates)
        attempts.structured = SimpleNamespace(get=lambda pipeline=pipeline: pipeline)
        result = await replacements.execute(admission, replacement)
        assert result.outcome == "acknowledged"
        assert result.attempt_id != baseline.attempt_id
        replay = await replacements.execute(admission, replacement)
        assert replay.attempt_id == result.attempt_id and replay.outcome == "acknowledged"
        async with primary_authority():
            header = await value.guard._require_session().get(SourcePublicationBaseline, result.attempt_id)
            assert header.previous_attempt_id == baseline.attempt_id
            assert header.evidence_version == 2 and header.processing_resolution_id
            assert header.producer_kind == "replace_" + choice.mode
            if folder_projection and choice.mode == "document":
                resolved = await value.guard._require_session().get(
                    SourceFileProcessingResolution, header.processing_resolution_id
                )
                revisions = resolved.remote_version, resolved.processing_revision
        if folder_projection and choice.mode == "document":
            await assert_projected_revision(
                source_database[2], folder_projection[0], result.attempt_id, revisions
            )
    async with primary_authority(read_only=False):
        session = value.guard._require_session()
        assert await SourceRunRepository(session=session).finish(replacement, capture=capture)
    async with primary_authority():
        session = value.guard._require_session()
        run = await session.get(SourceSyncRun, replacement.run_id)
        assert run.status == "succeeded" and run.completion_outcome == "changes_applied"
        assert run.completion_evidence_version == 2


async def next_folder_scan(current):
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.mapping_v2_dtos import current_folder_processing
    from koinon.integrations.content_sources.mapping_v2_service import FolderMappings
    from koinon.integrations.content_sources.sync_dtos import SourceControlInput

    value, worker = current.producer, current.worker
    async with primary_authority():
        state = await value.guard._require_session().get(SourceSyncState, value.admission.mapping_id)
        revision = state.revision
    result = await SourceMappings.execute(
        value.review.context.get_bean(FolderMappings),
        value.admission.owner,
        value.admission.tenant_id,
        value.admission.mapping_id,
        "sync",
        SourceControlInput(operation_id=str(uuid4()), expected_revision=revision),
    )
    async with primary_authority(read_only=False):
        session = value.guard._require_session()
        lease = await SourceRunRepository(session=session).claim(
            value.admission.tenant_id, value.admission.owner, result.run_id, "next-worker"
        )
    await worker.admit_scan(lease)
    items = (
        replace(value.remote_item, name=value.changed["name"], version=value.changed["version"]),
        value.changed["items"]["sheet"],
    )
    async with primary_authority(read_only=False):
        session = value.guard._require_session()
        pins = await SourceCheckpoints(session=session).append(
            lease,
            0,
            WalkPage(tuple(WalkItem(item, ("selected",)) for item in items), None, True, 2),
            cursor_ciphertext=None,
            processing_capabilities=current_folder_processing(worker.mappings.processing),
        )
    return lease, pins


async def document_native(
    current, source_database, tmp_path, *, enforce_writers=False, folder_projection=None
):
    from alembic import command
    from flycanon.data import TenantGucCustomizer
    from pyfly.data.relational.datasource_registry import DataSourceRegistry
    from test_source_migration_postgres import ROOT

    value = current.producer
    target, _, engine = source_database
    with engine.connect() as connection:
        config = load("deploy/migrate.py").history_config(
            "canon", ROOT / "packages/canon/migrations/versions", connection
        )
        command.upgrade(config, "head")
    with psycopg.connect(target.set(drivername="postgresql").render_as_string(hide_password=False)) as admin:
        load("deploy/provision_roles.py").provision_native_acknowledgement(
            admin, source_database[1] + "_ack", domains=("canon",)
        )
        if enforce_writers:
            admin.execute("SELECT canon_revision.enforce_writers(true)")
        if folder_projection:
            from psycopg import sql

            projection, writer = folder_projection
            grants = load("deploy/provision_roles.py")
            role = writer.username
            for (table,) in admin.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'"):
                if table.startswith("canon_"):
                    grants.grant_table(admin, table, role)
            admin.execute(
                sql.SQL(
                    "GRANT EXECUTE ON FUNCTION public.canon_claim_source_writes(text,text,text[]) TO {}"
                ).format(sql.Identifier(role))
            )
            grants.provision_chroma_projection(admin, role)
        else:
            projection, writer = None, target
    registry = value.review.context.get_bean(DataSourceRegistry)
    native = registry.register(
        "source_native", writer.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)
    )
    registry.add_customizer(TenantGucCustomizer(native.name), datasource=native.name)
    result = await document_pipeline(current, native, tmp_path, create_schema=False, projection=projection)
    if projection:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO canon_revision.projection_routes VALUES (%s,%s,%s,%s,true)",
                (
                    current.lease.tenant_id,
                    "source-native-workspace",
                    projection.route_revision,
                    projection.collection_incarnation,
                ),
            )
    return result


async def document_pipeline(
    current,
    native,
    tmp_path,
    *,
    create_schema,
    projection=None,
    initialize_workspace=True,
    workspace_id="source-native-workspace",
    embedding_set_id="source-set",
):
    from dataclasses import fields

    from flycanon.config import CanonSettings
    from flycanon.core.services.embeddings.embedding_sets import EmbeddingSetService
    from flycanon.core.services.ingestion.chunker import ParagraphChunker
    from flycanon.core.services.ingestion.ingestion_service import IngestionService
    from flycanon.core.services.ingestion.loaders import default_registry
    from flycanon.core.services.metadata import MetadataExtractor
    from flycanon.core.services.retrieval.corpus_factory import CorpusContext
    from flycanon.core.services.retrieval.index_service import IndexService
    from flycanon.core.services.retrieval.pgvector_store import RlsPgVectorVectorStore
    from flycanon.core.services.retrieval.postgres_corpus import PostgresCorpus
    from flycanon.core.services.sources.intake_runtime import build_intake_components
    from flycanon.core.services.sources.intake_service import IntakeService
    from flycanon.core.services.sources.lineage.pipeline import DocumentLineagePipeline
    from flycanon.core.services.sources.lineage.service import DocumentLineage
    from flycanon.core.services.storage.local_fs import LocalFsObjectStore
    from flycanon.models.entities.embedding_set import EmbeddingSetRow
    from flycanon.models.entities.workspace import Workspace
    from flycanon.models.repositories.chunk_repository import ChunkRepository
    from flycanon.models.repositories.embedding_set_repository import EmbeddingSetRepository
    from flycanon.models.repositories.source_repository import SourceRepository
    from pyfly.agentic.content.binary import BinaryNormalizer
    from pyfly.agentic.vectorstores import TenantScopedVectorStore
    from pyfly.data.transaction import infrastructure_unit

    from koinon.knowledge.adapters import NativeDomains, native_scope

    value, lease = current.producer, current.lease
    source_repository = SourceRepository(native.sessionmaker, engine=native.engine)
    lineage = DocumentLineage(source_repository, LocalFsObjectStore(str(tmp_path / "native-originals")))
    settings = value.review.context.get_bean(CanonSettings)
    if projection is not None:
        settings = settings.model_copy(update={"search_projection": "chroma"})
    corpus = CorpusContext(
        PostgresCorpus(datasource=native),
        TenantScopedVectorStore(
            RlsPgVectorVectorStore(datasource=native, dimension=64, create_schema=create_schema)
        ),
        "pgvector",
        search_projection=projection,
    )
    await corpus.initialise()
    calls = []

    class Embedder:
        model = "controlled:source-test"

        async def embed(self, texts):
            _no_remote_unit()
            calls.append(tuple(texts))
            return [[1.0] * 64 for _ in texts]

    class Embeddings:
        def for_binding(self, binding):
            assert binding.set_id == embedding_set_id
            return Embedder()

    class Audit:
        async def record(self, **kwargs):
            assert kwargs["tenant_id"] == lease.tenant_id

    components = build_intake_components(
        binary_normalizer=BinaryNormalizer(),
        ingestion=IngestionService(loaders=default_registry(), chunker=ParagraphChunker()),
        loaders=default_registry(),
        embeddings=Embedder(),
        indexer=IndexService(context=corpus),
        metadata_extractor=MetadataExtractor(),
        source_repository=source_repository,
        chunk_repository=ChunkRepository(native.sessionmaker, engine=native.engine),
        audit=Audit(),
        event_publisher=None,
        object_store=lineage.store,
        settings=settings,
        embedding_sets=EmbeddingSetService(
            repository=EmbeddingSetRepository(native.sessionmaker, engine=native.engine), settings=settings
        ),
        embedding_registry=Embeddings(),
    )
    pipeline = DocumentLineagePipeline(components, lineage)
    intake = IntakeService(
        **{
            field.name: getattr(components, field.name)
            for field in fields(components)
            if field.name != "policy"
        },
        lineage_pipeline=pipeline,
        intake_policy=components.policy,
    )
    if initialize_workspace:
        with native_scope("canon", lease.tenant_id, workspace_id, lease.subject):
            async with infrastructure_unit(native) as session:
                session.add(
                    Workspace(
                        id=workspace_id,
                        tenant_id=lease.tenant_id,
                        name="Native source",
                        active_embedding_set_id=embedding_set_id,
                    )
                )
                session.add(
                    EmbeddingSetRow(
                        id=embedding_set_id,
                        tenant_id=lease.tenant_id,
                        workspace_id=workspace_id,
                        provider="controlled",
                        model="source-test",
                        dimensions=64,
                        status="active",
                        config_fingerprint="0" * 64,
                    )
                )
    port = native_port(current)
    # Exercise the real adapter and native pipeline with a deterministic local embedder;
    # provider credential/model selection is covered by its separate connection tests.
    domains = SimpleNamespace(
        _resolve=lambda kind: {
            IntakeService: intake,
            DocumentLineage: lineage,
            SourceRepository: source_repository,
        }[kind]
    )

    async def ingest_document(**kwargs):
        return await NativeDomains.ingest_document.__wrapped__(domains, **kwargs)

    domains.ingest_document = ingest_document

    @asynccontextmanager
    async def connections(*args, **kwargs):
        _no_remote_unit()
        assert kwargs["roles"] == ("documents.embedding",)
        yield

    async def replace_document(**kwargs):
        return await NativeDomains.replace_document(domains, **kwargs)

    domains.model_connections = connections
    domains.replace_document = replace_document
    port.facade().domains = domains
    return port, calls, native


async def dataset_native(
    current, source_database, tmp_path, monkeypatch, *, enforce_writers=False, deployed_writer=None
):
    from uuid import UUID

    from alembic import command
    from flyquery.config import FlyquerySettings
    from flyquery.core.eda.ingest_publisher import IngestPublisher
    from flyquery.core.services.ingestion.stages import embed
    from flyquery.core.services.storage.adapters.local_fs import LocalFsObjectStore
    from flyquery.core.services.workspaces.workspace_repository import WorkspaceRepository
    from flyquery.core.services.workspaces.workspace_service import WorkspaceService
    from flyquery.data import TenantGucCustomizer
    from flyquery.models.entities.workspace import Workspace
    from pyfly.data.relational.datasource_registry import DataSourceRegistry
    from pyfly.data.transaction import infrastructure_unit
    from test_source_migration_postgres import ROOT, load

    from koinon.knowledge.adapters import native_scope
    from koinon.knowledge.bulk.dataset_native import DatasetBulkNative
    from koinon.knowledge.bulk.structured_pipeline import StructuredBulkPipeline
    from koinon.knowledge.bulk.structured_repository import StructuredBulkRepository
    from koinon.knowledge.lineage.service import NativeStructuredLineage

    value, lease = current.producer, current.lease
    target, _, engine = source_database
    with engine.connect() as connection:
        config = load("deploy/migrate.py").history_config(
            "structured",
            ROOT / "packages/structured/migrations/versions",
            connection,
        )
        command.upgrade(config, "head")
        connection.commit()
    with psycopg.connect(target.set(drivername="postgresql").render_as_string(hide_password=False)) as admin:
        if deployed_writer is None:
            load("deploy/provision_roles.py").provision_native_acknowledgement(
                admin, source_database[1] + "_ack", domains=("structured",)
            )
        if enforce_writers:
            admin.execute("SELECT structured_revision.enforce_writers(true)")
    registry = value.review.context.get_bean(DataSourceRegistry)
    writer = deployed_writer or target
    native = registry.register(
        "structured", writer.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)
    )
    registry.add_customizer(TenantGucCustomizer(native.name), datasource=native.name)
    settings = value.review.context.get_bean(FlyquerySettings)
    settings.bind_native_resources(None, registry)
    repository = StructuredBulkRepository(SimpleNamespace(get=lambda: settings))
    pipeline = StructuredBulkPipeline(
        repository,
        current.queue,
        SimpleNamespace(get=lambda: LocalFsObjectStore(str(tmp_path / "structured-originals"))),
        SimpleNamespace(get=lambda: WorkspaceService(WorkspaceRepository(native.sessionmaker))),
        SimpleNamespace(get=lambda: IngestPublisher(None)),
    )
    value.writer.lineage = SimpleNamespace(get=lambda: NativeStructuredLineage(registry))
    calls = []

    class Embedder:
        model = "controlled:source-test"

        async def embed_batch(self, texts):
            _no_remote_unit()
            calls.append(tuple(texts))
            return [[1.0] * 1536 for _ in texts]

    monkeypatch.setattr(embed, "build_embedder", lambda settings: Embedder())

    @asynccontextmanager
    async def connections(
        domain, tenant_id, workspace_id, actor, *, purpose, roles, catalog_workspace_id=None
    ):
        _no_remote_unit()
        assert domain == "structured" and purpose == "ingest"
        assert roles == ("structured.embedding",)
        assert (tenant_id, actor) == (lease.tenant_id, lease.subject)
        assert workspace_id == current.native_workspace
        assert catalog_workspace_id == lease.destination.workspace_id
        with native_scope(domain, tenant_id, workspace_id, actor):
            yield

    port = native_port(current)
    dataset = DatasetBulkNative(repository, pipeline, current.files.records, current.queue, port.facades)
    port.facade().domains = SimpleNamespace(
        _resolve=lambda kind: {DatasetBulkNative: dataset}[kind],
        model_connections=connections,
    )
    with native_scope("structured", lease.tenant_id, current.native_workspace, lease.subject):
        async with infrastructure_unit(native) as session:
            session.add(
                Workspace(
                    id=UUID(current.native_workspace), tenant_id=lease.tenant_id, slug="source", name="Source"
                )
            )
    return port, calls, native


def native_port(current):
    from koinon.knowledge.bulk.native import NativeBulkIntake
    from koinon.knowledge.repositories import DomainBindingRepository
    from koinon.knowledge.service import KnowledgeFacade, KnowledgeSettings

    facade = KnowledgeFacade(
        current.producer.writer.authority.catalog,
        DomainBindingRepository(),
        SimpleNamespace(),
        KnowledgeSettings(),
    )
    return NativeBulkIntake(SimpleNamespace(get=lambda: facade), current.files.records, current.queue)


async def claim_native(current):
    from koinon.knowledge.bulk.queue import BulkQueue
    from koinon.knowledge.bulk.settings import BulkSettings
    from koinon.knowledge.entities import DomainBinding

    value, files = current.producer, current.files
    async with primary_authority(read_only=False):
        claimed = await files.records.claim("mixed-native", 360, 4, 4)
        assert claimed is not None
        lease = BulkQueue._lease(*claimed)
        native_workspace = str(uuid4()) if lease.mode == "dataset" else "source-native-workspace"
        claimed[1].native_workspace_id = native_workspace
        value.guard._require_session().add(
            DomainBinding(
                id=str(uuid4()),
                tenant_id="tenant",
                catalog_id=lease.destination.workspace_id,
                workspace_id=lease.destination.workspace_id,
                domain="structured" if lease.mode == "dataset" else "canon",
                entity_kind="workspace",
                native_id=native_workspace,
                native_workspace_id=native_workspace,
                created_by=lease.subject,
            )
        )
    queue = BulkQueue(
        files.records,
        files.authority,
        BulkSettings(),
        None,
        source_fences=SimpleNamespace(get=lambda: value.guard),
        source_writers=SimpleNamespace(get=lambda: value.writer),
    )
    content = value.contents["sheet" if lease.mode == "dataset" else "file"]
    current = SimpleNamespace(
        producer=value,
        files=files,
        queue=queue,
        lease=lease,
        content=content,
        native_workspace=native_workspace,
    )
    return current


@pytest.fixture
async def real_document_receipt(mixed_intake, source_database, tmp_path, managed_originals):
    for _ in range(2):
        current = await claim_native(mixed_intake)
        if current.lease.mode == "document":
            break
    assert current.lease.mode == "document"
    port, calls, _ = await document_native(current, source_database, tmp_path)
    retained_store = managed_originals()
    port.retained = SimpleNamespace(get=lambda: retained_store)
    receipt = await port.execute(current.lease, current.content)
    assert (await port.inspect_committed(current.lease)).receipt == receipt
    current.port, current.receipt, current.calls = port, receipt, calls
    return current


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed-single-column"], indirect=True)
async def test_single_column_workbook_never_claims_native_success(
    mixed_intake, source_database, tmp_path, monkeypatch, managed_originals
):
    from pyfly.kernel import ConflictException

    from koinon.integrations.content_sources.publication_entities import SourcePublicationBaseline
    from koinon.integrations.content_sources.sync_entities import SourceImportedVersion

    for _ in range(2):
        current = await claim_native(mixed_intake)
        if current.lease.mode == "dataset":
            break
    assert current.lease.mode == "dataset"
    port, calls, _ = await dataset_native(current, source_database, tmp_path, monkeypatch)
    retained_store = managed_originals()
    port.retained = SimpleNamespace(get=lambda: retained_store)
    with pytest.raises(ConflictException) as failure:
        await port.execute(current.lease, current.content)
    assert failure.value.code == "BULK_NO_TABLES"
    assert "No tables were recognized" in str(failure.value)
    assert not calls
    with pytest.raises(ConflictException) as unsealed:
        await port.inspect_committed(current.lease)
    assert unsealed.value.code == "BULK_NATIVE_RECEIPT_CONFLICT"
    async with primary_authority():
        session = current.producer.guard._require_session()
        headers = list((await session.scalars(select(SourcePublicationBaseline))).all())
        assert all(header.acknowledgement_sha256 is None for header in headers)
        assert list((await session.scalars(select(SourceImportedVersion))).all()) == []
        run = await session.get(SourceSyncRun, current.producer.admission.run_id)
        assert run.completion_outcome is None
        assert (await session.get(Job, current.lease.job_id)).status != "succeeded"
    await current.queue.failed(current.lease, code=failure.value.code, unknown=True)
    from koinon.integrations.content_sources.mapping_v2_service import FolderMappings

    service = current.producer.review.context.get_bean(FolderMappings)
    page = await service.run_items("issuer|alice", "tenant", current.producer.admission.run_id)
    item = next(row for row in page.items if row.asset_id == current.lease.asset_id)
    assert item.status == "indeterminate"
    assert item.error_code == "SOURCE_NO_TABLES"
