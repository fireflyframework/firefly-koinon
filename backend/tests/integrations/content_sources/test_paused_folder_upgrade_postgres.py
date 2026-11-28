# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Upgrade an existing Drive folder after its two-sheet workbook has been published."""

import os
from contextlib import asynccontextmanager, closing
from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from openpyxl import Workbook
from provider_http_fixture import WORKBOOK, Entry
from provider_http_fixture import provider_http as provider_http
from test_adoption_verifier_native import verification_logins
from test_adoption_verifier_publication import verifier_clients
from test_connection_lifecycle import lifecycle as lifecycle
from test_folder_activation_journey_postgres import activation_request, public_client
from test_folder_activation_journey_postgres import folder_process as folder_process
from test_folder_activation_journey_postgres import folder_roles as folder_roles
from test_folder_sync_execution_postgres import claim_native, dataset_native
from test_mapping_review import review as review
from test_provider_observation import socket_dir as socket_dir
from test_source_migration_postgres import source_database as source_database
from test_sync_publication_service import source_files as source_files

from koinon.integrations.content_sources.account_operations import SourceAccountOperations
from koinon.integrations.content_sources.acknowledgement import PostgresAcknowledgements
from koinon.integrations.content_sources.configuration import PostgresPublicationLocations
from koinon.integrations.content_sources.credentials import SourceCredentialVault
from koinon.integrations.content_sources.file_intake_repository import SqlFileIntakeRecords
from koinon.integrations.content_sources.mapping_policies import SourcePolicies
from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.integrations.content_sources.source_publication import SourcePublicationWriter
from koinon.integrations.content_sources.sync_dtos import (
    SourceControlInput,
    SourcePolicyApplyInput,
    SourcePolicyReviewInput,
)
from koinon.integrations.content_sources.sync_files import SourceFiles
from koinon.integrations.content_sources.sync_folders import SourceFolders
from koinon.integrations.content_sources.sync_heartbeat import SourceSyncHeartbeat
from koinon.integrations.content_sources.sync_intake import SourceSyncIntake
from koinon.integrations.content_sources.sync_runs import SourceRunRepository
from koinon.integrations.content_sources.sync_worker import SourceSyncWorker
from koinon.integrations.content_sources.worker_repository import SqlWorkerOperations
from koinon.knowledge.bulk.authority import BulkAuthority
from koinon.workers.admission import WorkAdmission, WorkAdmissionSettings

pytestmark = pytest.mark.integration
CALLER = ("issuer|alice", "tenant")


def workbook_bytes(quantity):
    book = Workbook()
    for index, name in enumerate(("Sales", "Returns")):
        sheet = book.active if index == 0 else book.create_sheet()
        sheet.title = name
        sheet.append(["Product", "Quantity"])
        for row in range(1, 9):
            sheet.append([f"SKU-{row}", quantity + index + row])
    stream = BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


def command(revision):
    return {"operation_id": str(uuid4()), "expected_revision": revision}


@pytest.fixture
async def producer(folder_process, review, provider_http, request):
    from flycanon.config import CanonSettings
    from flycanon.core.configuration import CanonCoreConfiguration
    from flyquery.config import FlyquerySettings
    from flyquery.core.configuration import FlyqueryConfiguration
    from pyfly.core import Config
    from pyfly.data.relational.datasource_registry import DataSourceRegistry

    bean = review.context.get_bean
    native_config = Config({"koinon": {"knowledge": {"ingestion": {}}}})
    registry = bean(DataSourceRegistry)
    profile = getattr(request, "param", "matching")
    if profile in {"matching", "csv-and-workbook"}:
        for kind, name, factory in (
            (CanonSettings, "canon.settings", CanonCoreConfiguration()),
            (FlyquerySettings, "structured.settings", FlyqueryConfiguration()),
        ):
            review.context.container.register_instance(
                kind, factory.settings(None, registry, native_config), name=name
            )
    policies, mappings = bean(SourcePolicies), bean(SourceMappings)
    selected = review.request.model_copy(
        update={
            "mode": "dataset",
            "formats": [".csv", ".xlsx"] if profile == "csv-and-workbook" else [".xlsx"],
            "removal_policy": "pause_for_review",
            "hierarchy": "flatten",
        }
    )
    first = await policies.review(
        *CALLER, "browser-a", SourcePolicyReviewInput(**selected.model_dump(), operation_id=str(uuid4()))
    )
    await policies.apply(
        *CALLER,
        "browser-a",
        first.mapping_id,
        SourcePolicyApplyInput(
            operation_id=str(uuid4()),
            expected_revision=1,
            review_id=first.policy_id,
            review_digest=first.review_digest,
        ),
    )
    run = await mappings.execute(*CALLER, first.mapping_id, "sync", SourceControlInput(**command(1)))
    entry = Entry("sheet", "Budget.xlsx", "selected", WORKBOOK, workbook_bytes(10))
    provider_http.put(entry)
    guard = bean(SourceSyncIntake)
    return SimpleNamespace(
        review=review,
        mixed=True,
        selected=selected,
        mapping_id=first.mapping_id,
        run_id=run.run_id,
        entry=entry,
        contents={"sheet": entry.content},
        guard=guard,
        admission=SimpleNamespace(
            destination=(
                selected.destination.workspace_id,
                selected.destination.project_id,
                selected.destination.parent_id,
            )
        ),
        writer=SourcePublicationWriter(
            guard,
            bean(BulkAuthority),
            SimpleNamespace(get=lambda: mappings),
            locations=PostgresPublicationLocations(),
            acknowledgements=PostgresAcknowledgements(),
        ),
    )


@pytest.fixture
async def worker(producer, source_files):
    bean = producer.review.context.get_bean
    mappings, settings = bean(SourceMappings), bean(ContentSourceSettings)
    settings.enabled = settings.synchronization_enabled = True
    accounts = SourceAccountOperations(mappings.connections)
    batches = SimpleNamespace(get=lambda: source_files)
    admission = WorkAdmission(WorkAdmissionSettings())
    try:
        yield SourceSyncWorker(
            mappings,
            SourceFolders(producer.writer),
            SourceFiles(SqlFileIntakeRecords(producer.writer, mappings, batches), mappings, batches),
            None,
            admission,
            settings,
            bean(SourceCredentialVault),
            accounts,
            SourceSyncHeartbeat(SourceRunRepository(), settings),
            SqlWorkerOperations(mappings, accounts),
        )
    finally:
        admission.close_workers()


async def assert_workbook_tables(engine, dataset_id, pipeline, starting_quantity):
    import pyarrow.parquet as parquet

    with engine.connect() as db:
        heads = db.exec_driver_sql(
            "SELECT t.name,s.parquet_object_key FROM flyquery_tables t JOIN flyquery_schema_snapshots s "
            "ON (s.table_id,s.id)=(t.id,t.current_snapshot_id) "
            "WHERE t.dataset_id=%s AND t.is_active ORDER BY t.name",
            (dataset_id,),
        ).all()
    assert [name.lower() for name, _ in heads] == ["returns", "sales"]
    store = pipeline.stores.get()
    try:
        for name, key in heads:
            stream = await store.get(key)
            data = b"".join([chunk async for chunk in stream])
            table = parquet.read_table(BytesIO(data))
            assert [column.lower() for column in table.column_names] == ["product", "quantity"]
            assert table.column(0).to_pylist() == [f"SKU-{row}" for row in range(1, 9)]
            first = starting_quantity + (2 if name.lower() == "returns" else 1)
            assert table.column(1).to_pylist() == list(range(first, first + 8))
    finally:
        await store.close()


@pytest.fixture
async def historical(
    producer,
    source_files,
    worker,
    source_database,
    tmp_path,
    monkeypatch,
    managed_originals,
    minio,
    folder_roles,
):
    args = ("tenant", "issuer|alice", producer.run_id)
    assert await worker.run_once(*args) in {"running", "reconciling"}
    current = await claim_native(SimpleNamespace(producer=producer, files=source_files))
    writer = folder_roles["KOINON_STRUCTURED_DATABASE_URL"]
    port, _, native = await dataset_native(
        current, source_database, tmp_path, monkeypatch, enforce_writers=True, deployed_writer=writer
    )
    from sqlalchemy import text

    async with native.sessionmaker() as session:
        assert (
            await session.execute(
                text(
                    "SELECT session_user,current_user,rolsuper,rolbypassrls "
                    "FROM pg_roles WHERE rolname=current_user"
                )
            )
        ).one() == (writer.username, writer.username, False, False)
    retained_store = managed_originals()
    port.retained = SimpleNamespace(get=lambda: retained_store)
    receipt = await port.execute(current.lease, producer.entry.content)
    assert [member.n_rows_actual for member in receipt.tables] == [8, 8]
    await port.acknowledge(current.lease, receipt)
    assert await worker.run_once(*args) == "succeeded"
    with source_database[2].connect() as db:
        key, version = db.exec_driver_sql(
            "SELECT key,version_id FROM koinon_content_original_versions WHERE attempt_id=%s",
            (receipt.source_attempt_id,),
        ).one()
    record = {"Bucket": "retained-bucket", "Key": key, "VersionId": version}
    assert minio[0].get_object_legal_hold(**record)["LegalHold"]["Status"] == "ON"
    with closing(minio[0].get_object(**record)["Body"]) as content:
        assert content.read() == producer.entry.content
    from koinon.knowledge.bulk.dataset_native import DatasetBulkNative

    pipeline = port.facade().domains._resolve(DatasetBulkNative).pipeline
    await assert_workbook_tables(source_database[2], receipt.native_asset_id, pipeline, 10)
    return port, receipt, key


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_full_native_queue_resumes_the_same_folder_page_after_a_worker_acknowledges(
    producer,
    source_files,
    worker,
    source_database,
    provider_http,
    tmp_path,
    monkeypatch,
    managed_originals,
    folder_roles,
):
    for number in (2, 3):
        provider_http.put(
            Entry(str(number), f"Budget-{number}.xlsx", "selected", WORKBOOK, producer.entry.content)
        )
    args = ("tenant", "issuer|alice", producer.run_id)
    engine = source_database[2]

    def progress():
        with engine.connect() as db:
            work = dict(
                db.exec_driver_sql(
                    "SELECT status,count(*) FROM koinon_content_sync_work "
                    "WHERE mapping_id=%s GROUP BY status",
                    (producer.mapping_id,),
                ).all()
            )
            checkpoint = db.exec_driver_sql(
                "SELECT page_sequence,enumeration_complete FROM koinon_content_sync_runs WHERE id=%s",
                (producer.run_id,),
            ).one()
            return work, checkpoint

    assert await worker.run_once(*args) == "reconciling"
    before, checkpoint = progress()
    assert before == {"processing": 2, "admitted": 1}
    assert checkpoint.enumeration_complete
    assert len([path for _, path, query in provider_http.requests if query.get("alt") == "media"]) == 2
    current = await claim_native(SimpleNamespace(producer=producer, files=source_files))
    port, _, _ = await dataset_native(
        current,
        source_database,
        tmp_path,
        monkeypatch,
        enforce_writers=True,
        deployed_writer=folder_roles["KOINON_STRUCTURED_DATABASE_URL"],
    )
    retained_store = managed_originals()
    port.retained = SimpleNamespace(get=lambda: retained_store)
    receipt = await port.execute(current.lease, producer.entry.content)
    await port.acknowledge(current.lease, receipt)
    assert await worker.run_once(*args) == "reconciling"
    assert progress() == ({"imported": 1, "processing": 2}, checkpoint)
    downloads = [path for _, path, query in provider_http.requests if query.get("alt") == "media"]
    assert len(downloads) == len(set(downloads)) == 3
    assert await worker.run_once(*args) == "reconciling"
    assert progress() == ({"imported": 1, "processing": 2}, checkpoint)


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_folder_reports_retained_history_limit_before_downloading_another_file(
    producer,
    source_files,
    worker,
    provider_http,
):
    from pyfly.kernel import RateLimitException

    source_files.settings.max_batches_per_tenant = 1
    provider_http.put(Entry("extra", "Extra.xlsx", "selected", WORKBOOK, producer.entry.content))
    with pytest.raises(RateLimitException) as failure:
        await worker.run_once("tenant", "issuer|alice", producer.run_id)
    assert failure.value.code == "BULK_HISTORY_LIMIT"
    assert len([path for _, path, query in provider_http.requests if query.get("alt") == "media"]) == 1


async def request_json(client, method, route, status=200, **kwargs):
    response = await client.request(method, route, **kwargs)
    assert response.status_code == status, (route, response.json().get("code"), response.json().get("detail"))
    return response.json()


async def validated_upgrade(client, producer, engine, *, compatible: bool | None = True):
    mapping = f"mappings/{producer.mapping_id}"
    active = await request_json(client, "GET", mapping)
    assert (active["schema_version"], active["status"]) == (1, "active")
    capabilities = (await request_json(client, "GET", "capabilities"))["folder_processing"]
    workbook = next(route for route in capabilities["routes"] if route["format"] == ".xlsx")
    with engine.connect() as db:
        historical_revision = db.exec_driver_sql(
            "SELECT public.koinon_adoption_producer(tenant_id,mapping_id,id,published_local_revision)"
            "->>'processor_revision' FROM koinon_content_objects WHERE mapping_id=%s",
            (producer.mapping_id,),
        ).scalar_one_or_none()
    if compatible is None:
        assert historical_revision is None
    else:
        assert (historical_revision == workbook["processor_revision"]) is compatible
    routing = capabilities["routing_revision"]
    selected = {
        **producer.selected.model_dump(mode="json", exclude={"mode", "formats", "schema_version"}),
        "schema_version": 2,
        "source_kind": "folder",
        "processing_policy": {
            "kind": "by_file_type",
            "routing_revision": routing,
            "included_formats": [".xlsx"],
        },
    }

    async def denied(selection):
        response = await request_json(
            client,
            "POST",
            "mapping-validations",
            409,
            json={**selection, **command(active["revision"]), "mapping_id": producer.mapping_id},
        )
        assert response["code"] == "SOURCE_POLICY_UPGRADE_REQUIRED"

    await denied(selected)
    await request_json(client, "POST", f"{mapping}/pause", json=command(active["control_revision"]))
    paused = await request_json(client, "GET", mapping)
    assert (paused["schema_version"], paused["status"]) == (1, "paused")
    await denied({**selected, "root_id": "other-folder"})
    validation = await request_json(
        client,
        "POST",
        "mapping-validations",
        201,
        json={
            **selected,
            **command(paused["revision"]),
            "mapping_id": producer.mapping_id,
        },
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
    preview = await request_json(client, "GET", f"{path}/items")
    assert [(row["name"], row["resolved_mode"]) for row in preview["items"]] == [("Budget.xlsx", "dataset")]
    return selected, paused, validation


async def upgrade(client, producer, engine, *, compatible=True):
    mapping = f"mappings/{producer.mapping_id}"
    selected, paused, validation = await validated_upgrade(client, producer, engine, compatible=compatible)
    receipt = await request_json(
        client,
        "POST",
        f"{mapping}/reviews",
        201 if compatible else 409,
        json={**selected, **command(paused["revision"]), "validation_id": validation["validation_id"]},
    )
    if not compatible:
        assert receipt["code"] == "SOURCE_PUBLICATION_REVIEW_REQUIRED"
        before = await request_json(client, "GET", mapping)
        assert (before["schema_version"], before["status"]) == (1, "paused")
        return
    reviewed = await request_json(client, "GET", f"mapping-reviews/{receipt['policy_id']}/items")
    assert reviewed["can_apply"]
    assert reviewed["normalized_policy"]["destination"] == selected["destination"]
    applied = await request_json(client, "POST", f"{mapping}/apply", json=activation_request(receipt))
    assert applied["disposition"] == "accepted"
    updated = await request_json(client, "GET", mapping)
    assert (updated["schema_version"], updated["status"], updated["policy"]["destination"]) == (
        2,
        "paused",
        selected["destination"],
    )
    resumed = await request_json(
        client, "POST", f"{mapping}/resume", json=command(updated["control_revision"])
    )
    assert resumed["disposition"] == "active" and resumed["run_id"] is None


@asynccontextmanager
async def worker_login(context, publisher):
    """Run the worker's existing repository graph through the deployed publisher login."""
    from pyfly.data.relational.sqlalchemy.transaction_manager import SqlAlchemyTransactionManager
    from pyfly.data.transaction.registry import TransactionManagerRegistry, bind_registry
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from koinon.security.authority import primary_authority

    registry = context.get_bean(TransactionManagerRegistry)
    factory = context.get_bean(SqlAlchemyTransactionManager).sessionmaker
    previous = factory.kw["bind"]
    engine = create_async_engine(publisher.set(drivername="postgresql+asyncpg"))
    try:
        factory.configure(bind=engine)
        with bind_registry(registry):
            async with primary_authority() as unit:
                identity = await unit.resource.execute(
                    text(
                        "SELECT current_user,session_user,rolsuper,rolbypassrls "
                        "FROM pg_roles WHERE rolname=current_user"
                    )
                )
                assert identity.one() == (publisher.username, publisher.username, False, False)
            yield
    finally:
        factory.configure(bind=previous)
        await engine.dispose()


async def run_folder(client, worker, producer, publisher):
    mapping_id = producer.mapping_id
    route = f"mappings/{mapping_id}"
    mapping = await request_json(client, "GET", route)
    queued = await request_json(client, "POST", f"{route}/sync", json=command(mapping["control_revision"]))
    run_id = queued["run_id"]
    async with worker_login(producer.review.context, publisher):
        for _ in range(20):
            status = await worker.run_once("tenant", "issuer|alice", run_id)
            if status not in {"running", "reconciling"}:
                break
    assert status == "succeeded"
    report = await request_json(client, "GET", f"runs/{run_id}")
    items = await request_json(client, "GET", f"runs/{run_id}/items")
    assert report["status"] == "succeeded"
    [row] = items["items"]
    return report, row


def set_verifier(api, client):
    from koinon.integrations.content_sources.mapping_v2_service import FolderPolicies
    from koinon.integrations.content_sources.paused_policy_verification import PausedPolicyVerifier
    from koinon.integrations.content_sources.paused_verification_socket import ConfiguredPausedVerifier

    policies = api.get_bean(FolderPolicies)
    assert isinstance(policies.paused_verifier, ConfiguredPausedVerifier)
    assert policies.paused_verifier is api.get_bean(PausedPolicyVerifier)
    policies.paused_verifier = client


@pytest.fixture
async def workbook_verifiers(
    historical,
    producer,
    source_database,
    provider_http,
    managed_originals,
    socket_dir,
    minio,
    monkeypatch,
    folder_roles,
):
    _, _, key = historical
    target = source_database[0]
    uri = target.render_as_string(hide_password=False)
    retained = managed_originals().resource.settings
    settings = producer.review.context.get_bean(ContentSourceSettings)
    publisher = folder_roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]
    with verification_logins(target) as records:
        try:
            async with verifier_clients(
                records,
                target,
                retained,
                uri,
                socket_dir,
                provider_http,
                settings,
                (minio[1], "retained-bucket", key, monkeypatch),
                paused_publisher=publisher.username,
            ) as (verifier, paused_verifier):
                yield verifier, paused_verifier
        finally:
            await records.close()


@pytest.fixture
def workbook_worker(worker, producer, historical, source_files, managed_originals, workbook_verifiers):
    from koinon.integrations.content_sources.replacement_repository import SqlReplacementAttempts
    from koinon.integrations.content_sources.sync_replacement import SourceReplacements
    from koinon.knowledge.bulk.dataset_native import DatasetBulkNative
    from koinon.knowledge.content import ContentUpdates

    port, _, _ = historical
    verifier = workbook_verifiers[0]
    worker.adoption = verifier
    pipeline = port.facade().domains._resolve(DatasetBulkNative).pipeline
    retained_store = managed_originals()
    attempts = SqlReplacementAttempts(
        producer.writer,
        worker.mappings,
        SimpleNamespace(get=lambda: ContentUpdates(port.facade())),
        SimpleNamespace(get=lambda: source_files),
        structured=SimpleNamespace(get=lambda: pipeline),
        retained=SimpleNamespace(get=lambda: retained_store),
        adoption=verifier,
    )
    worker.replacements = SourceReplacements(attempts)
    return worker, pipeline


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_paused_folder_adopts_and_then_replaces_its_two_sheet_workbook(
    historical,
    producer,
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
    publisher = folder_roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]
    worker, pipeline = workbook_worker
    _, paused_verifier = workbook_verifiers
    async with (
        folder_process("worker", dispatch_sources=False),
        folder_process("api") as api,
        public_client(api) as client,
    ):
        set_verifier(api, paused_verifier)
        await upgrade(client, producer, engine)
        unchanged, adopted = await run_folder(client, worker, producer, publisher)
        assert unchanged["completion_outcome"] == "no_changes"
        await assert_workbook_tables(engine, original.native_asset_id, pipeline, 10)
        with engine.connect() as db:
            assert db.exec_driver_sql(
                "SELECT attempt_id,published_native_version_id,outcome,changed "
                "FROM koinon_content_sync_completion_evidence WHERE run_id=%s",
                (unchanged["id"],),
            ).one() == (
                original.source_attempt_id,
                original.file_version_id,
                "searchable_file",
                False,
            )
            assert db.exec_driver_sql(
                "SELECT id FROM koinon_content_imports WHERE mapping_id=%s",
                (producer.mapping_id,),
            ).scalars().all() == [original.source_attempt_id]
            assert db.exec_driver_sql("SELECT count(*) FROM flyquery_bulk_operations").scalar_one() == 1
        provider_http.put(replace(producer.entry, content=workbook_bytes(30), version="v2"))
        changed, replacement = await run_folder(client, worker, producer, publisher)
        assert changed["completion_outcome"] == "changes_applied"
        with engine.connect() as db:
            attempts = (
                db.exec_driver_sql(
                    "SELECT id FROM koinon_content_imports WHERE mapping_id=%s",
                    (producer.mapping_id,),
                )
                .scalars()
                .all()
            )
            assert len(attempts) == 2 and original.source_attempt_id in attempts
            assert db.exec_driver_sql("SELECT count(*) FROM flyquery_bulk_operations").scalar_one() == 2
            attempt, version, outcome, applied = db.exec_driver_sql(
                "SELECT attempt_id,published_native_version_id,outcome,changed "
                "FROM koinon_content_sync_completion_evidence WHERE run_id=%s",
                (changed["id"],),
            ).one()
            assert (attempt, outcome, applied) == (replacement["attempt_id"], "searchable_file", True)
            assert version != original.file_version_id and attempt != original.source_attempt_id
        await assert_workbook_tables(engine, original.native_asset_id, pipeline, 30)
        for row, remote_version in ((adopted, "v1"), (replacement, "v2")):
            assert (row["status"], row["resolved_mode"]) == ("searchable", "dataset"), row
            assert row["last_publication"]["remote_version"] == row["remote_version"] == remote_version
        assert adopted["attempt_id"] == original.source_attempt_id
        history = await request_json(client, "GET", f"mappings/{producer.mapping_id}/runs")
        assert {item["id"]: item["completion_outcome"] for item in history["items"]} == {
            producer.run_id: "changes_applied",
            unchanged["id"]: "no_changes",
            changed["id"]: "changes_applied",
        }


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["incompatible"], indirect=True)
async def test_changed_workbook_processor_blocks_the_paused_upgrade(
    producer, folder_process, source_database, provider_http, workbook_verifiers
):
    provider_http.put(Entry("other-folder", "Other folder", "drive"))
    async with folder_process("api") as api, public_client(api) as client:
        set_verifier(api, workbook_verifiers[1])
        await upgrade(client, producer, source_database[2], compatible=False)


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_durable_upgrade_cancellation_survives_a_new_api_instance(
    producer, folder_process, source_database, provider_http, historical, folder_roles, monkeypatch
):
    provider_http.put(Entry("other-folder", "Other folder", "drive"))
    route = f"mappings/{producer.mapping_id}/upgrade-operations"
    async with folder_process("api") as api, public_client(api) as client:
        selection, paused, validation = await validated_upgrade(client, producer, source_database[2])
        request = {**selection, **command(paused["revision"]), "validation_id": validation["validation_id"]}
        first = await request_json(client, "POST", route, 202, json=request)
        assert first["state"] == "enumerating"
        replay = await request_json(client, "POST", route, 202, json=request)
        assert replay["operation_id"] == first["operation_id"]
        operation = f"{route}/{first['operation_id']}"
        status = await request_json(client, "GET", operation)
        assert status["verified"] == 0 and not status["sealed"]
        items_route = f"{operation}/items"
        assert await request_json(client, "GET", items_route) == {"items": [], "next_cursor": None}
        for invalid in ({"limit": 0}, {"limit": 101}, {"cursor": "invalid"}):
            await request_json(client, "GET", items_route, 400, params=invalid)
        blocked = await request_json(client, "POST", f"{operation}/review", 409, json=request)
        assert blocked["code"] == "SOURCE_PUBLICATION_REVIEW_REQUIRED"
        renewed = await request_json(client, "POST", f"{operation}/renew", json=request)
        assert renewed["operation_id"] == first["operation_id"]
        import psycopg

        publisher = folder_roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"].set(drivername="postgresql")
        with psycopg.connect(publisher.render_as_string(hide_password=False)) as database:
            database.execute("SELECT koinon_adoption.enumerate_operation(%s, 25)", (first["operation_id"],))
        page = await request_json(client, "GET", items_route)
        assert len(page["items"]) == 1 and page["next_cursor"] is None
        item = page["items"][0]
        assert item["state"] == "pending" and item["object_id"]
        provider_http.remove(producer.entry.id)
        hidden = await request_json(client, "GET", items_route)
        assert hidden["items"] == [{"state": "pending", "object_id": None}]
        provider_http.put(producer.entry)
        canceled = await request_json(client, "POST", f"{operation}/cancel")
        assert canceled["state"] == "canceled"
    async with folder_process("api") as restarted, public_client(restarted) as client:
        assert (await request_json(client, "GET", operation))["state"] == "canceled"
        from datetime import UTC, datetime, timedelta

        from koinon.integrations.content_sources.mapping_v2_service import FolderMappingValidations

        after_expiration = datetime.now(UTC) + timedelta(days=2)
        monkeypatch.setattr(restarted.get_bean(FolderMappingValidations), "_now", lambda: after_expiration)
        recovered = await request_json(client, "POST", route, 202, json=request)
        assert (recovered["operation_id"], recovered["state"]) == (first["operation_id"], "canceled")
        await request_json(
            client, "POST", route, 409, json={**request, "expected_revision": paused["revision"] + 1}
        )
        mapping = await request_json(client, "GET", f"mappings/{producer.mapping_id}")
        assert (mapping["status"], mapping["schema_version"]) == ("paused", 1)


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_apply_ready_folder_upgrade_keeps_the_mapping_paused(
    producer, folder_process, source_database, provider_http, worker
):
    with source_database[2].begin() as migration:
        migration.exec_driver_sql("SELECT canon_revision.enforce_writers(true)")
        migration.exec_driver_sql("SELECT structured_revision.enforce_writers(true)")
    provider_http.remove(producer.entry.id)
    args = ("tenant", "issuer|alice", producer.run_id)
    for _ in range(10):
        if await worker.run_once(*args) == "succeeded":
            break
    else:
        pytest.fail("The initial scan did not finish")
    provider_http.put(producer.entry)
    await assert_durable_apply(producer, folder_process, source_database, provider_http, retained_count=0)


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_worker_and_api_apply_a_folder_with_a_retained_workbook(
    producer, folder_process, source_database, provider_http, workbook_verifiers
):
    await assert_durable_apply(
        producer,
        folder_process,
        source_database,
        provider_http,
        retained_count=1,
        verifier_socket=workbook_verifiers[0].path,
    )


async def assert_durable_apply(
    producer, folder_process, source_database, provider_http, *, retained_count, verifier_socket=None
):
    import asyncio

    provider_http.put(Entry("other-folder", "Other folder", "drive"))
    mapping = f"mappings/{producer.mapping_id}"
    async with (
        folder_process("worker", verifier_socket=verifier_socket),
        folder_process("api") as api,
        public_client(api) as client,
    ):
        selection, paused, validation = await validated_upgrade(
            client, producer, source_database[2], compatible=True if retained_count else None
        )
        body = {**selection, **command(paused["revision"]), "validation_id": validation["validation_id"]}
        started = await request_json(client, "POST", f"{mapping}/upgrade-operations", 202, json=body)
        operation = f"{mapping}/upgrade-operations/{started['operation_id']}"
        async with asyncio.timeout(30):
            while True:
                ready = await request_json(client, "GET", operation)
                if ready["state"] not in ("enumerating", "verifying"):
                    break
                await asyncio.sleep(0.1)
        assert (ready["state"], ready["total"], ready["verified"], ready["sealed"]) == (
            "ready",
            retained_count,
            retained_count,
            True,
        ), ready
        items = await request_json(client, "GET", f"{operation}/items")
        assert [item["state"] for item in items["items"]] == ["verified"] * retained_count
        assert all(item["object_id"] for item in items["items"])
        review = await request_json(client, "POST", f"{operation}/review", 201, json=body)
        apply_request = activation_request(review)
        applied = await request_json(client, "POST", f"{operation}/apply", json=apply_request)
        assert applied["disposition"] == "accepted"
        assert await request_json(client, "POST", f"{operation}/apply", json=apply_request) == applied
        assert (await request_json(client, "GET", operation))["state"] == "applied"
        updated = await request_json(client, "GET", mapping)
        assert (updated["status"], updated["schema_version"]) == ("paused", 2)


@pytest.mark.skipif(
    os.environ.get("KOINON_TEST_MOUNTED_WIZARD") != "1",
    reason="Requires a built management frontend and installed Playwright Chromium",
)
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_browser_recovers_committed_start_and_applies_while_paused(
    producer, folder_process, source_database, workbook_verifiers, tmp_path
):
    """Run with KOINON_TEST_MOUNTED_WIZARD=1 after building the management app."""
    import asyncio
    import socket
    from pathlib import Path

    import uvicorn
    from pyfly.kernel import PyFlyException
    from pyfly.security.oauth2.session_security_filter import OAuth2SessionSecurityFilter
    from pyfly.session.filter import SessionFilter
    from pyfly.session.ports.outbound import SessionStore
    from pyfly.web.adapters.starlette.app import create_app
    from pyfly.web.adapters.starlette.errors import global_exception_handler
    from pyfly.web.adapters.starlette.filter_chain import WebFilterChainMiddleware
    from starlette.applications import Starlette
    from starlette.responses import FileResponse
    from starlette.routing import Mount, Route
    from starlette.staticfiles import StaticFiles

    frontend = Path(__file__).resolve().parents[4] / "frontend"
    assets = frontend / "dist/management/browser"
    assert (assets / "index.html").is_file(), "Build the management frontend first"
    with source_database[2].begin() as migration:
        migration.exec_driver_sql("SELECT canon_revision.enforce_writers(true)")
    mapping = f"mappings/{producer.mapping_id}"
    async with (
        folder_process("worker", verifier_socket=workbook_verifiers[0].path),
        folder_process("api") as api,
        public_client(api) as setup,
    ):
        active = await request_json(setup, "GET", mapping)
        await request_json(setup, "POST", f"{mapping}/pause", json=command(active["control_revision"]))
        mounted = create_app(context=api, actuator_enabled=False)
        mounted.add_exception_handler(PyFlyException, global_exception_handler)
        mounted.add_middleware(
            WebFilterChainMiddleware,
            filters=[SessionFilter(api.get_bean(SessionStore)), OAuth2SessionSecurityFilter()],
        )

        async def index(request):
            return FileResponse(assets / "index.html")

        spa = Starlette(
            routes=[
                Route("/library/synchronization", index),
                Mount("/", app=StaticFiles(directory=assets, html=True)),
            ]
        )

        async def host(scope, receive, send):
            target = mounted if scope["path"].startswith(("/auth/", "/bff/")) else spa
            await target(scope, receive, send)

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
            server = uvicorn.Server(
                uvicorn.Config(host, lifespan="off", access_log=False, log_level="warning")
            )
            serving = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                test = await asyncio.create_subprocess_exec(
                    str(frontend / "node_modules/.bin/playwright"),
                    "test",
                    "e2e/mounted-folder-recovery.spec.ts",
                    "--reporter=list",
                    f"--output={tmp_path / 'browser-results'}",
                    cwd=frontend,
                    env={
                        **os.environ,
                        "KOINON_E2E_BASE_URL": origin,
                        "KOINON_TEST_FOLDER_ID": producer.mapping_id,
                    },
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                try:
                    async with asyncio.timeout(120):
                        output, _ = await test.communicate()
                finally:
                    if test.returncode is None:
                        test.kill()
                        await test.wait()
                assert test.returncode == 0, output.decode()
            finally:
                server.should_exit = True
                await serving
        updated = await request_json(setup, "GET", mapping)
        assert (updated["schema_version"], updated["status"]) == (2, "paused")
        history = await request_json(setup, "GET", f"{mapping}/runs")
        assert [run["id"] for run in history["items"]] == [producer.run_id]
        with source_database[2].connect() as db:
            operations = db.exec_driver_sql(
                "SELECT state FROM koinon_adoption.operations WHERE mapping_id=%s", (producer.mapping_id,)
            ).all()
            assert operations == [("applied",)]
