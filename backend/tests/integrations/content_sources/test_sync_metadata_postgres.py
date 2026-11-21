# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Reconcile provider structure without changing committed content provenance."""

from contextlib import asynccontextmanager, contextmanager, nullcontext
from copy import copy
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from pyfly.kernel import ConflictException
from sqlalchemy import event, func, select, update
from test_connection_lifecycle import lifecycle as lifecycle
from test_folder_sync_execution_postgres import (
    claim_native,
    dataset_native,
    document_native,
    next_folder_scan,
)
from test_folder_sync_execution_postgres import mixed_intake as mixed_intake
from test_mapping_policy_service import empty_listing as empty_listing
from test_mapping_review import review as review
from test_source_migration_postgres import load
from test_source_migration_postgres import source_database as source_database
from test_sync_publication_service import claimed_source_file as claimed_source_file
from test_sync_publication_service import producer as producer
from test_sync_publication_service import source_ack_port
from test_sync_publication_service import source_files as source_files

from koinon.catalog.entities import CatalogEntry
from koinon.catalog.errors import InvalidHierarchy
from koinon.catalog.hierarchy_service import CatalogHierarchyService
from koinon.catalog.service import CatalogService
from koinon.integrations.content_sources.account_operations import SourceAccountOperations
from koinon.integrations.content_sources.credentials import SourceCredentialVault
from koinon.integrations.content_sources.dtos import DownloadReceipt
from koinon.integrations.content_sources.file_intake_repository import SqlFileIntakeRecords
from koinon.integrations.content_sources.lifecycle import _no_remote_unit
from koinon.integrations.content_sources.mapping_entities import SourceMapping, SourceObject
from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.metadata_publication import SourceMetadata
from koinon.integrations.content_sources.metadata_repository import SqlMetadataPublications
from koinon.integrations.content_sources.publication_baselines import SourcePublicationBaselines
from koinon.integrations.content_sources.publication_entities import SourcePublicationBaseline
from koinon.integrations.content_sources.replacement_repository import SqlReplacementAttempts
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.integrations.content_sources.structure_publication_repository import SourceStructurePublications
from koinon.integrations.content_sources.sync_checkpoints import SourceCheckpoints
from koinon.integrations.content_sources.sync_dtos import SourceControlInput
from koinon.integrations.content_sources.sync_entities import (
    SourceMappingPolicy,
    SourceSyncCompletionEvidence,
    SourceSyncRun,
    SourceSyncState,
    SourceSyncWork,
)
from koinon.integrations.content_sources.sync_files import SourceFiles
from koinon.integrations.content_sources.sync_folders import SourceFolders
from koinon.integrations.content_sources.sync_heartbeat import SourceSyncHeartbeat
from koinon.integrations.content_sources.sync_replacement import SourceReplacements
from koinon.integrations.content_sources.sync_runs import SourceRunRepository
from koinon.integrations.content_sources.sync_walk import WalkItem, WalkPage
from koinon.integrations.content_sources.sync_worker import SourceSyncWorker
from koinon.integrations.content_sources.worker_repository import SqlWorkerOperations
from koinon.security.authority import primary_authority
from koinon.workers.admission import WorkAdmission, WorkAdmissionSettings

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def configure_test_hierarchy(empty_listing, request):
    if request.node.callspec.params.get("case") == "flatten":
        empty_listing.request = empty_listing.request.model_copy(update={"hierarchy": "flatten"})


@pytest.fixture(autouse=True)
def skew_catalog_worker_clock(request, monkeypatch):
    if request.node.callspec.params.get("case") != "move":
        return

    class AheadOfDatabase(datetime):
        @classmethod
        def now(cls, tz=None):
            return super().now(tz) + timedelta(minutes=1)

    for module in ("entities", "service", "hierarchy_service"):
        monkeypatch.setattr(f"koinon.catalog.{module}.datetime", AheadOfDatabase)
    monkeypatch.setattr("koinon.catalog.repositories.datetime", AheadOfDatabase, raising=False)


@contextmanager
def restricted_worker(source_database, engine):
    url, role, _ = source_database
    provisioner = load("deploy/provision_roles.py")
    with psycopg.connect(url.render_as_string(hide_password=False)) as connection:
        for (table,) in connection.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'"):
            if table.startswith(provisioner.ROLES[0][2]) and table != "koinon_native_version":
                provisioner.grant_table(connection, table, role)
        provisioner.grant_source_structure_role(connection, role, worker=True)
        command = sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)).as_string(connection)

    def restrict_role(connection):
        connection.exec_driver_sql(command)
        assert connection.exec_driver_sql("SELECT current_user").scalar_one() == role

    event.listen(engine, "begin", restrict_role)
    try:
        yield
    finally:
        event.remove(engine, "begin", restrict_role)


async def begin_observed_run(value, item, monkeypatch, *, folder=None, flatten=False):
    """Complete the first actual scan and admit the provider's next observation."""
    mappings = value.review.context.get_bean(SourceMappings)
    async with primary_authority():
        session = value.guard._require_session()
        mapping = await session.get(SourceMapping, value.admission.mapping_id)
        policy = await session.get(SourceMappingPolicy, value.execution.policy_id)
    capture = await mappings.remote_capture(value.admission.owner, value.admission.tenant_id, mapping, policy)
    async with primary_authority(read_only=False):
        await value.writer.authority.source_destination(value.admission)
        session = value.guard._require_session()
        assert await SourceRunRepository(session=session).finish(value.execution, capture=capture)
        revision = (await session.get(SourceSyncState, mapping.id)).revision
    catalog = value.writer.authority.catalog
    with monkeypatch.context() as patch:
        patch.setattr(catalog, "get", CatalogService.get.__get__(catalog, CatalogService))
        started = await mappings.execute(
            value.admission.owner,
            value.admission.tenant_id,
            mapping.id,
            "sync",
            SourceControlInput(operation_id=str(uuid4()), expected_revision=revision),
        )
    value.changed.update(name=item.name, version=item.version)
    async with primary_authority(read_only=False):
        await value.writer.authority.source_destination(value.admission)
        session = value.guard._require_session()
        execution = await SourceRunRepository(session=session).claim(
            value.admission.tenant_id, value.admission.owner, started.run_id, "structure-worker"
        )
        state = await session.get(SourceSyncState, mapping.id)
        state.scan_max_items = value.review.context.get_bean(ContentSourceSettings).sync_max_scan_items
        state.scan_observed_count = 0
        state.revision += 1
        await session.flush()
        remote_entries = (
            (WalkItem(item, ("selected",)),)
            if folder is None
            else (
                WalkItem(folder, ("selected",)),
                WalkItem(item, ("selected", folder.item_id)),
            )
        )
        if folder is not None and flatten:
            remote_entries = (WalkItem(item, ("selected", folder.item_id)),)
        pins = await SourceCheckpoints(session=session).append(
            execution,
            0,
            WalkPage(remote_entries, None, True, len(remote_entries)),
            cursor_ciphertext=None,
        )
    admission = replace(value.admission, run_id=execution.run_id, items=pins)
    if folder is not None and not flatten:
        local = await SourceFolders(value.writer).publish(replace(admission, items=(pins[0],)), execution)
        admission = replace(admission, items=(pins[1],), destination=(*admission.destination[:2], local))
    return admission, execution


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize(
    ("case", "producer"),
    [
        (case, "file")
        for case in ("rename", "move", "flatten", "changed_bytes", "rollback", "local_edit", "revoked")
    ]
    + [("google", "google-document")],
    indirect=["producer"],
)
async def test_worker_reconciles_committed_file_rename_without_reimport(
    claimed_source_file, monkeypatch, case, source_database
):
    current = claimed_source_file
    value, lease = current.producer, current.lease
    port, receipt = await source_ack_port(current)
    await port.acknowledge(lease, receipt)
    async with primary_authority():
        primary_engine = value.guard._require_session().get_bind()
        header = await value.guard._require_session().scalar(select(SourcePublicationBaseline))
        original = (header.descriptor_json, header.acknowledgement_json, header.acknowledgement_sha256)
    item = replace(value.remote_item, name="Board minutes" if case == "google" else "renamed.txt")
    folder = None
    if case in {"move", "flatten"}:
        folder = replace(
            item,
            item_id="remote-folder",
            name="Folder",
            kind="folder",
            size_bytes=0,
            mime_type="application/vnd.google-apps.folder",
        )
        item = replace(
            item, parents=(folder.item_id,), name=item.name if case == "move" else value.remote_item.name
        )
        value.changed["items"].update({folder.item_id: folder, item.item_id: item})
    admission, execution = await begin_observed_run(
        value, item, monkeypatch, folder=folder, flatten=case == "flatten"
    )
    assert admission.items[0].generation == value.admission.items[0].generation
    mappings = value.review.context.get_bean(SourceMappings)
    catalog = value.writer.authority.catalog

    async def destination_entry(subject, tenant, entry_id):
        assert entry_id in (*admission.destination, *value.admission.destination)
        return await CatalogService.get(catalog, subject, tenant, entry_id)

    monkeypatch.setattr(catalog, "get", destination_entry)
    original_source = mappings.browser.source

    fail_download = case == "local_edit"

    @asynccontextmanager
    async def source(scope, token):
        async with original_source(scope, token) as adapter:

            async def download(item, sink, *, max_bytes, export_mime):
                nonlocal fail_download
                _no_remote_unit()
                if fail_download:
                    fail_download = False
                    raise TimeoutError("provider download timed out")
                await sink.write(b"changed" if case == "changed_bytes" else current.content)
                return DownloadReceipt(
                    scope,
                    item.item_id,
                    item.version,
                    len(current.content),
                    receipt.sha256,
                    export_mime or item.mime_type,
                )

            adapter.download = download
            yield adapter

    monkeypatch.setattr(mappings.browser, "source", source)
    capacity = WorkAdmission(WorkAdmissionSettings())
    accounts = SourceAccountOperations(mappings.connections)
    service = SourceSyncWorker(
        mappings,
        SourceFolders(value.writer),
        SourceFiles(SqlFileIntakeRecords(value.writer, mappings), mappings),
        SourceReplacements(SqlReplacementAttempts(value.writer, mappings, None, None)),
        capacity,
        value.review.context.get_bean(ContentSourceSettings),
        value.review.context.get_bean(SourceCredentialVault),
        accounts,
        SourceSyncHeartbeat(SourceRunRepository(), value.review.context.get_bean(ContentSourceSettings)),
        SqlWorkerOperations(mappings, accounts),
        SourceMetadata(
            SqlMetadataPublications(value.writer, mappings),
            mappings.connections,
            mappings.browser,
            value.review.context.get_bean(ContentSourceSettings),
        ),
    )
    try:
        if case == "local_edit":
            async with primary_authority(read_only=False):
                await value.guard._require_session().execute(
                    update(CatalogEntry).where(CatalogEntry.id == lease.asset_id).values(name="local.txt")
                )
        if case == "revoked":
            from koinon.integrations.content_sources.errors import SourceError

            async def deny(*args):
                raise SourceError("permission_denied")

            monkeypatch.setattr(mappings.connections, "read_grant", deny)
        if case == "rollback":

            async def interrupt(*args):
                raise RuntimeError("interrupted before finalization")

            with monkeypatch.context() as patch:
                patch.setattr(SourceStructurePublications, "finalize", interrupt)
                with pytest.raises(RuntimeError, match="interrupted"):
                    await service.dispatch(admission, execution)
            async with primary_authority():
                session = value.guard._require_session()
                assert (await session.get(CatalogEntry, lease.source_id)).name == "report.txt"
                assert (
                    await SourceStructurePublications(session).completed(
                        tenant=admission.tenant_id,
                        work_id=admission.items[0].work_id,
                        observation_id=admission.items[0].observation_id,
                    )
                    is None
                )
        if case == "local_edit":
            with pytest.raises(TimeoutError, match="provider download"):
                await service.dispatch(admission, execution)
            async with primary_authority():
                session = value.guard._require_session()
                work = await session.get(SourceSyncWork, admission.items[0].work_id)
                assert (work.status, work.error_code) == ("admitted", "SOURCE_METADATA_PENDING")
            with restricted_worker(source_database, primary_engine):
                assert await service.dispatch(admission, execution) == "conflict"
            async with primary_authority():
                session = value.guard._require_session()
                work = await session.get(SourceSyncWork, admission.items[0].work_id)
                assert (work.status, work.error_code) == ("conflict", "SOURCE_LOCAL_CONFLICT")
                assert (await session.get(CatalogEntry, lease.asset_id)).name == "local.txt"
                assert (await session.get(CatalogEntry, lease.source_id)).name == "report.txt"
                assert (await session.get(SourceObject, work.object_id)).published_local_revision == (
                    "cpv1:" + original[2]
                )
            return
        if case in {"changed_bytes", "revoked"}:
            from sqlalchemy.exc import IntegrityError

            from koinon.integrations.content_sources.errors import SourceError

            with pytest.raises((ConflictException, IntegrityError, SourceError)):
                await service.dispatch(admission, execution)
            async with primary_authority():
                session = value.guard._require_session()
                work = await session.get(SourceSyncWork, admission.items[0].work_id)
                assert (work.status, work.error_code) == ("admitted", "SOURCE_METADATA_PENDING")
                assert (await session.get(CatalogEntry, lease.source_id)).name == "report.txt"
                assert (
                    await session.get(SourceObject, admission.items[0].object_id)
                ).published_local_revision == ("cpv1:" + original[2])
            return
        if case == "move":
            with pytest.raises(InvalidHierarchy, match="organizational folder"):
                await CatalogHierarchyService(catalog).move(
                    admission.owner,
                    admission.tenant_id,
                    lease.source_id,
                    parent_id=admission.destination[2],
                    expected_parent_id=value.admission.destination[2],
                )
        with restricted_worker(source_database, primary_engine) if case == "move" else nullcontext():
            assert await service.dispatch(admission, execution) == "acknowledged"
            assert await service.dispatch(admission, execution) == "acknowledged"
        if case == "rename":
            forged = replace(admission.items[0], event_sha256="0" * 64)
            with pytest.raises(ConflictException):
                await service.dispatch(replace(admission, items=(forged,)), execution)
        async with primary_authority(read_only=False):
            session = value.guard._require_session()
            source_row = await session.get(CatalogEntry, lease.source_id)
            asset = await session.get(CatalogEntry, lease.asset_id)
            origin = await session.get(SourceObject, admission.items[0].object_id)
            work = await session.get(SourceSyncWork, admission.items[0].work_id)
            assert source_row.name == asset.name == ("Board minutes.docx" if case == "google" else item.name)
            if case == "flatten":
                assert source_row.parent_id == value.admission.destination[2]
                assert origin.remote_parent_id == folder.item_id
            if case == "move":
                assert source_row.parent_id == admission.destination[2]
                assert asset.parent_id == source_row.id
                database_now = await session.scalar(select(func.clock_timestamp()))
                for entry in (source_row, asset):
                    assert entry.created_at <= entry.updated_at <= database_now
            assert origin.generation == value.admission.items[0].generation
            assert origin.published_native_version_id == "native-version"
            assert origin.remote_name == item.name
            assert work.status == "imported" and work.error_code is None
            current_header = await SourcePublicationBaselines(session).previous(admission, origin)
            assert current_header.attempt_id == header.attempt_id
            assert (
                current_header.descriptor_json,
                current_header.acknowledgement_json,
                current_header.acknowledgement_sha256,
            ) == original
            effective_revision = origin.published_local_revision
            proof_id = await SourcePublicationBaselines(session).previous_structure_id(current_header, origin)
        if case in {"move", "flatten"}:
            async with primary_authority():
                session = value.guard._require_session()
                mapping = await session.get(SourceMapping, admission.mapping_id)
                policy = await session.get(SourceMappingPolicy, execution.policy_id)
            capture = await mappings.remote_capture(admission.owner, admission.tenant_id, mapping, policy)
            async with primary_authority(read_only=False):
                await value.writer.authority.source_destination(admission)
                session = value.guard._require_session()
                assert await SourceRunRepository(session=session).finish(execution, capture=capture)
                fact = await session.scalar(
                    select(SourceSyncCompletionEvidence).where(
                        SourceSyncCompletionEvidence.run_id == execution.run_id,
                        SourceSyncCompletionEvidence.work_id == admission.items[0].work_id,
                    )
                )
                assert fact.changed
                assert fact.published_local_revision == effective_revision
        if case == "rename":
            from koinon.knowledge.content import ContentUpdates

            successor = copy(value)
            successor.admission, successor.execution = admission, execution
            successor_item = replace(item, version="v2")
            next_admission, next_lease = await begin_observed_run(successor, successor_item, monkeypatch)
            replacement = service.replacements.attempts
            _, _, selected, choice, previous = await replacement._capture(next_admission, next_lease)
            reserved = await replacement._reserve_document(
                next_admission,
                next_lease,
                selected,
                choice,
                previous,
                b"updated",
                ContentUpdates(port.facade()),
            )
            async with primary_authority():
                session = value.guard._require_session()
                next_header = await session.get(SourcePublicationBaseline, reserved.attempt_id)
                assert next_header.previous_structure_publication_id == proof_id
                assert next_header.previous_attempt_id == header.attempt_id
                assert next_header.descriptor_json["previous_effective_revision"] == effective_revision
                assert next_header.descriptor_json["previous_acknowledgement_sha256"] == original[2]
    finally:
        capacity.close_workers()


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed"], indirect=True)
@pytest.mark.parametrize("local_conflict", [False, True])
async def test_mixed_folder_reports_renamed_document_and_dataset_then_an_unchanged_scan(
    local_conflict,
    mixed_intake,
    source_database,
    tmp_path,
    monkeypatch,
    managed_originals,
):
    from types import SimpleNamespace

    from koinon.integrations.content_sources.mapping_v2_service import FolderMappings

    value, worker = mixed_intake.producer, mixed_intake.worker
    assets = {}
    for _ in range(2):
        current = await claim_native(mixed_intake)
        assets[current.lease.mode] = current.lease.asset_id
        if current.lease.mode == "dataset":
            port, _, _ = await dataset_native(
                current, source_database, tmp_path, monkeypatch, enforce_writers=True
            )
        else:
            port, _, _ = await document_native(current, source_database, tmp_path, enforce_writers=True)
        port.retained = SimpleNamespace(get=managed_originals)
        receipt = await port.execute(current.lease, current.content)
        await port.acknowledge(current.lease, receipt)

    mappings = value.review.context.get_bean(FolderMappings)
    async with primary_authority():
        session = value.guard._require_session()
        mapping = await session.get(SourceMapping, value.admission.mapping_id)
        policy = await session.get(SourceMappingPolicy, value.execution.policy_id)
    capture = await mappings.remote_capture(value.admission.owner, value.admission.tenant_id, mapping, policy)
    async with primary_authority(read_only=False):
        await value.writer.authority.source_destination(value.admission)
        assert await SourceRunRepository(session=value.guard._require_session()).finish(
            value.execution, capture=capture
        )
    worker.metadata = SourceMetadata(
        SqlMetadataPublications(value.writer, worker.mappings),
        worker.mappings.connections,
        worker.mappings.browser,
        value.review.context.get_bean(ContentSourceSettings),
    )
    value.changed["name"] = "Renamed guide.pdf"
    value.changed["items"]["sheet"] = replace(value.changed["items"]["sheet"], name="Renamed budget.xlsx")
    if local_conflict:
        async with primary_authority(read_only=False):
            await value.guard._require_session().execute(
                update(CatalogEntry)
                .where(CatalogEntry.id == assets["document"])
                .values(name="Local guide.pdf")
            )
    for expected in ("changes_applied", "no_changes"):
        execution, _ = await next_folder_scan(mixed_intake)
        pending = await worker._pending(execution)
        outcomes = [await worker.dispatch(admission, execution) for admission in pending]
        if expected == "changes_applied":
            assert outcomes == ["conflict" if local_conflict else "acknowledged", "acknowledged"]
        else:
            assert outcomes == (["conflict"] if local_conflict else [])
        assert not await worker._pending(execution)
        async with primary_authority(read_only=False):
            await value.writer.authority.source_destination(value.admission)
            session = value.guard._require_session()
            assert await SourceRunRepository(session=session).finish(execution, capture=capture)
            run = await session.get(SourceSyncRun, execution.run_id)
            if local_conflict:
                assert run.status == "partial"
                assert run.counters_json["conflict"] == 1
                assert (await session.get(CatalogEntry, assets["document"])).name == "Local guide.pdf"
                assert (await session.get(CatalogEntry, assets["dataset"])).name == "Renamed budget.xlsx"
            else:
                assert run.status == "succeeded"
                assert run.completion_outcome == expected
        if local_conflict:
            page = await mappings.run_items(
                value.admission.owner, value.admission.tenant_id, execution.run_id
            )
            assert {item.name: (item.status, item.error_code) for item in page.items} == {
                "Renamed guide.pdf": ("conflict", "SOURCE_LOCAL_CONFLICT"),
                "Renamed budget.xlsx": ("searchable", None),
            }
