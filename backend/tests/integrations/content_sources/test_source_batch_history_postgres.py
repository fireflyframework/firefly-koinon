# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise source capacity through the ordinary synchronization and native publication services."""

from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import psycopg
import pytest
import test_sync_publication_service
from provider_http_fixture import WORKBOOK, Entry
from provider_http_fixture import provider_http as provider_http
from pyfly.kernel import RateLimitException
from test_connection_lifecycle import lifecycle as lifecycle
from test_folder_activation_journey_postgres import folder_process as folder_process
from test_folder_activation_journey_postgres import folder_roles as folder_roles
from test_folder_sync_execution_postgres import (
    claim_native,
    dataset_native,
    document_pipeline,
    next_folder_scan,
)
from test_folder_sync_execution_postgres import mixed_intake as mixed_intake
from test_mapping_policy_service import empty_listing as empty_listing
from test_mapping_review import review as review
from test_paused_folder_upgrade_postgres import CALLER, worker_login
from test_paused_folder_upgrade_postgres import producer as producer
from test_paused_folder_upgrade_postgres import worker as worker
from test_source_migration_postgres import load, upgrade_sources
from test_source_migration_postgres import source_database as source_database
from test_sync_publication_service import source_files as source_files

from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.knowledge.bulk.dtos import FileBatchCreate
from koinon.knowledge.bulk.repositories import BulkRepository


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_retained_limit_keeps_checkpoint_and_native_acknowledgement_releases_only_history(
    producer,
    source_files,
    worker,
    provider_http,
    source_database,
    managed_originals,
    folder_roles,
    tmp_path,
    monkeypatch,
):
    engine = source_database[2]
    source_files.settings.max_batches_per_tenant = 2
    for number in (2, 3):
        provider_http.put(
            Entry(str(number), f"More-{number}.xlsx", "selected", WORKBOOK, producer.entry.content)
        )
    with engine.begin() as db:
        db.exec_driver_sql("SELECT intake_capacity.configure_retained_item_limit(2,'integration capacity')")
    args = ("tenant", "issuer|alice", producer.run_id)

    def usage():
        with engine.connect() as db:
            return db.exec_driver_sql("SELECT * FROM intake_capacity.inspect_usage('tenant')").one()

    def checkpoint():
        with engine.connect() as db:
            return db.exec_driver_sql(
                "SELECT page_sequence, enumeration_complete FROM koinon_content_sync_runs WHERE id=%s",
                (producer.run_id,),
            ).one()

    with pytest.raises(RateLimitException) as exhausted:
        await worker.run_once(*args)
    assert exhausted.value.code == "BULK_HISTORY_LIMIT"
    before = usage()
    assert (before.charged_batches, before.retained_items) == (2, 2)
    saved = checkpoint()
    assert saved.enumeration_complete
    current = await claim_native(SimpleNamespace(producer=producer, files=source_files))
    port, _, _ = await dataset_native(
        current,
        source_database,
        tmp_path,
        monkeypatch,
        enforce_writers=True,
        deployed_writer=folder_roles["KOINON_STRUCTURED_DATABASE_URL"],
    )
    port.retained = SimpleNamespace(get=managed_originals)
    receipt = await port.execute(current.lease, producer.entry.content)
    assert usage() == before
    settle = BulkRepository.settle_source_batch

    async def interrupt_after_release(self, *args):
        assert await settle(self, *args)
        raise RuntimeError("interrupt the primary completion transaction")

    async with worker_login(producer.review.context, folder_roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]):
        with monkeypatch.context() as interruption:
            interruption.setattr(BulkRepository, "settle_source_batch", interrupt_after_release)
            with pytest.raises(RuntimeError, match="interrupt the primary completion transaction"):
                await port.acknowledge(current.lease, receipt)
        assert usage() == before
        await port.acknowledge(current.lease, receipt)
        await port.acknowledge(current.lease, receipt)
    after = usage()
    assert after.charged_batches == 1
    assert (after.retained_items, after.reserved_bytes) == (before.retained_items, before.reserved_bytes)

    # Capacity failures defer the canonical job. Make this fixture's queued retry immediately due.
    def retry_now():
        with engine.begin() as db:
            db.exec_driver_sql(
                "UPDATE lattice_jobs SET available_at=now() WHERE id="
                "(SELECT job_id FROM koinon_content_sync_runs WHERE id=%s)",
                (producer.run_id,),
            )

    retry_now()
    with pytest.raises(RateLimitException) as retained:
        await worker.run_once(*args)
    assert retained.value.code == "BULK_RETAINED_ITEM_LIMIT"
    mappings = producer.review.context.get_bean(SourceMappings)
    status = await mappings.run(*CALLER, producer.run_id)
    assert status.counters == {"BULK_RETAINED_ITEM_LIMIT": 1, "capacity_used": 2, "capacity_limit": 2}
    assert checkpoint() == saved
    assert len([1 for _, _, query in provider_http.requests if query.get("alt") == "media"]) == 2

    with engine.begin() as db:
        db.exec_driver_sql("SELECT intake_capacity.configure_retained_item_limit(3,'resume test')")
    retry_now()
    assert await worker.run_once(*args) == "reconciling"
    assert checkpoint() == saved
    assert (await mappings.run(*CALLER, producer.run_id)).counters == {}
    final = usage()
    assert (final.charged_batches, final.retained_items) == (2, 3)
    assert len([1 for _, _, query in provider_http.requests if query.get("alt") == "media"]) == 3


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_concurrent_item_limit_change_rolls_back_direct_batch_and_allows_exact_replay(
    producer,
    source_files,
    source_database,
    monkeypatch,
):
    engine = source_database[2]
    destination = producer.selected.destination
    request = FileBatchCreate.model_validate(
        {
            "destination": destination.model_dump(),
            "items": [
                {
                    "client_item_id": str(i),
                    "filename": f"file-{i}.md",
                    "mode": "document",
                    "size_bytes": 1,
                    "sha256": sha256(b"x").hexdigest(),
                }
                for i in (1, 2)
            ],
        }
    )
    charge = source_files.records.charge_batch

    async def lowered_policy(tenant, batch):
        with engine.begin() as admin:
            admin.exec_driver_sql(
                "SELECT intake_capacity.configure_retained_item_limit(1,'concurrent change')"
            )
        return await charge(tenant, batch)

    with monkeypatch.context() as change:
        change.setattr(source_files.records, "charge_batch", lowered_policy)
        with pytest.raises(RateLimitException) as rejected:
            await source_files.create(*CALLER, request, "same-direct-key")
    assert rejected.value.code == "BULK_RETAINED_ITEM_LIMIT"
    with engine.begin() as admin:
        usage = admin.exec_driver_sql("SELECT * FROM intake_capacity.inspect_usage('tenant')").one()
        assert (usage.charged_batches, usage.retained_items, usage.reserved_bytes) == (0, 0, 0)
        assert admin.exec_driver_sql("SELECT count(*) FROM koinon_bulk_items").scalar_one() == 0
        admin.exec_driver_sql("SELECT intake_capacity.configure_retained_item_limit(2,'approved increase')")
    admitted = await source_files.create(*CALLER, request, "same-direct-key")
    assert (await source_files.create(*CALLER, request, "same-direct-key")).id == admitted.id
    with engine.connect() as admin:
        usage = admin.exec_driver_sql("SELECT * FROM intake_capacity.inspect_usage('tenant')").one()
        assert (usage.charged_batches, usage.retained_items, usage.reserved_bytes) == (1, 2, 2)


async def publish_mixed_history(mixed, database, roles, tmp_path, monkeypatch, originals):
    from flycanon.data import TenantGucCustomizer
    from pyfly.data.relational.datasource_registry import DataSourceRegistry

    receipts = {}
    value = mixed.producer
    for _ in range(2):
        current = await claim_native(mixed)
        if current.lease.mode == "dataset":
            port, _, _ = await dataset_native(
                current,
                database,
                tmp_path,
                monkeypatch,
                enforce_writers=True,
                deployed_writer=roles["KOINON_STRUCTURED_DATABASE_URL"],
            )
            dataset_port = port
        else:
            with database[2].begin() as admin:
                admin.exec_driver_sql("SELECT canon_revision.enforce_writers(true)")
            registry = value.review.context.get_bean(DataSourceRegistry)
            writer = roles["KOINON_CANON_DATABASE_URL"].set(drivername="postgresql+asyncpg")
            native = registry.register("source_native", writer.render_as_string(hide_password=False))
            registry.add_customizer(TenantGucCustomizer(native.name), datasource=native.name)
            port, _, _ = await document_pipeline(current, native, tmp_path, create_schema=False)
        port.retained = SimpleNamespace(get=originals)
        async with worker_login(value.review.context, roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]):
            receipt = await port.execute(current.lease, current.content)
            await port.acknowledge(current.lease, receipt)
        receipts[current.lease.mode] = receipt
    return receipts, dataset_port


async def replace_mixed_dataset(mixed, port, originals):
    from io import BytesIO

    from openpyxl import load_workbook

    from koinon.integrations.content_sources.mapping_entities import SourceMapping
    from koinon.integrations.content_sources.mapping_v2_service import FolderMappings
    from koinon.integrations.content_sources.replacement_repository import SqlReplacementAttempts
    from koinon.integrations.content_sources.sync_entities import SourceMappingPolicy
    from koinon.integrations.content_sources.sync_replacement import SourceReplacements
    from koinon.integrations.content_sources.sync_runs import SourceRunRepository
    from koinon.knowledge.bulk.dataset_native import DatasetBulkNative
    from koinon.knowledge.content import ContentUpdates
    from koinon.security.authority import primary_authority

    value = mixed.producer
    mappings = value.review.context.get_bean(FolderMappings)
    async with primary_authority():
        session = value.guard._require_session()
        mapping = await session.get(SourceMapping, value.admission.mapping_id)
        policy = await session.get(SourceMappingPolicy, value.execution.policy_id)
    capture = await mappings.remote_capture(value.admission.owner, value.admission.tenant_id, mapping, policy)
    async with primary_authority(read_only=False):
        session = value.guard._require_session()
        assert await SourceRunRepository(session=session).finish(value.execution, capture=capture)
    workbook = load_workbook(BytesIO(value.contents["sheet"]))
    workbook.active["B2"] = 40
    content = BytesIO()
    workbook.save(content)
    workbook.close()
    value.contents["sheet"] = content.getvalue()
    value.changed["items"]["sheet"] = replace(
        value.changed["items"]["sheet"], version="v2", size_bytes=len(value.contents["sheet"])
    )
    lease, pins = await next_folder_scan(mixed)
    sheet = next(pin for pin in pins if pin.object_id == value.pins[1].object_id)
    attempts = SqlReplacementAttempts(
        value.writer,
        value.review.context.get_bean(SourceMappings),
        SimpleNamespace(get=lambda: ContentUpdates(port.facade())),
        SimpleNamespace(get=lambda: mixed.files),
        structured=SimpleNamespace(get=lambda: port.facade().domains._resolve(DatasetBulkNative).pipeline),
        retained=SimpleNamespace(get=originals),
    )
    result = await SourceReplacements(attempts).execute(
        replace(value.admission, run_id=lease.run_id, items=(sheet,)), lease
    )
    assert result.outcome == "acknowledged"
    return result.attempt_id


def open_recovery(db, batch, upload, identity):
    db.execute(
        "INSERT INTO koinon_bulk_recoveries(id,batch_id,upload_id,key_hash,request_hash,fenced_revision,"
        "generation,owner_hash,lease_until,permit_held,completed) "
        "SELECT %s,b.id,%s,%s,%s,b.revision,1,%s,now()+interval '1 minute',true,false "
        "FROM koinon_bulk_batches b WHERE b.id=%s",
        (identity, upload, identity, identity, identity, batch),
    )


def race_recovery_and_settlement(target, roles, batch, upload, attempt, digest):
    def writer(role):
        return psycopg.connect(
            roles[role]
            .set(drivername="postgresql", database=target.database)
            .render_as_string(hide_password=False)
        )

    settle = "SELECT intake_capacity.settle_source_batch('tenant',%s,%s,%s)"
    args = (batch, attempt, digest)
    with (
        writer("KOINON_DATABASE_URL") as recovery,
        writer("KOINON_ANSWER_PUBLISHER_DATABASE_URL") as publisher,
    ):
        for connection in (recovery, publisher):
            connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        recovery.execute(
            "UPDATE koinon_bulk_recoveries SET permit_held=false,completed=true WHERE id='pre-upgrade'"
        )
        recovery.commit()
        # Pin each snapshot before the competing transaction writes the exact batch.
        publisher.execute("SELECT pg_current_snapshot()")
        open_recovery(recovery, batch, upload, "contender")
        recovery.commit()
        with pytest.raises(psycopg.errors.SerializationFailure):
            publisher.execute(settle, args)
        publisher.rollback()
        with pytest.raises(psycopg.errors.CheckViolation, match="Exact retained source publication"):
            publisher.execute(settle, args)
        publisher.rollback()
        recovery.execute(
            "UPDATE koinon_bulk_recoveries SET permit_held=false,completed=true WHERE id='contender'"
        )
        recovery.commit()
        recovery.execute("SELECT pg_current_snapshot()")
        assert publisher.execute(settle, args).fetchone() == (True,)
        publisher.commit()
        with pytest.raises(psycopg.errors.SerializationFailure):
            open_recovery(recovery, batch, upload, "after-release")
        recovery.rollback()
        with pytest.raises(psycopg.errors.CheckViolation, match="Acknowledged intake cannot be reopened"):
            open_recovery(recovery, batch, upload, "after-release")
        recovery.rollback()
        assert publisher.execute(settle, args).fetchone() == (False,)


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed"], indirect=True)
class TestPopulatedSourceHistory:
    producer = staticmethod(test_sync_publication_service.producer)

    async def test_backfill_preserves_receipts_and_serializes_recovery(
        self, mixed_intake, managed_originals, folder_roles, source_database, tmp_path, monkeypatch
    ):
        restore = load("deploy/tests/test_source_batch_history.py").populated_predecessor
        receipts, port = await publish_mixed_history(
            mixed_intake, source_database, folder_roles, tmp_path, monkeypatch, managed_originals
        )
        async with worker_login(
            mixed_intake.producer.review.context, folder_roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]
        ):
            successor = await replace_mixed_dataset(mixed_intake, port, managed_originals)
        proof = """
            SELECT i.mode,i.batch_id,i.winning_upload_id,h.attempt_id,h.acknowledgement_sha256,
                   h.acknowledgement_json::text,i.receipt_json::text,v.key,v.version_id
            FROM koinon_bulk_items i JOIN koinon_content_imports a ON a.intake_item_id=i.id
            JOIN koinon_content_publication_baselines h ON h.attempt_id=a.id
            JOIN koinon_content_original_versions v ON v.attempt_id=a.id ORDER BY i.mode
        """
        with source_database[2].connect() as live:
            before = live.exec_driver_sql(proof).all()
            assert live.exec_driver_sql(
                "SELECT h.previous_attempt_id,o.published_native_version_id=v.native_version_id "
                "FROM koinon_content_publication_baselines h "
                "JOIN koinon_content_objects o ON o.id=h.object_id "
                "JOIN koinon_content_imported_versions v ON v.attempt_id=h.attempt_id WHERE h.attempt_id=%s",
                (successor,),
            ).one() == (receipts["dataset"].source_attempt_id, True)
            reserved = live.exec_driver_sql(
                "SELECT reserved_bytes FROM koinon_bulk_quotas WHERE id='tenant:tenant'"
            ).scalar_one()
        assert [row.mode for row in before] == ["dataset", "document"]
        for row in before:
            assert row.attempt_id == receipts[row.mode].source_attempt_id

        for recovering in (False, True):
            with restore(source_database[0]) as (target, engine):
                doc = before[1]
                if recovering:
                    with psycopg.connect(
                        target.set(drivername="postgresql").render_as_string(hide_password=False)
                    ) as db:
                        open_recovery(db, doc.batch_id, doc.winning_upload_id, "pre-upgrade")
                upgrade_sources(engine, "koinon_0097_intake_capacity")
                with engine.connect() as db:
                    assert db.exec_driver_sql(proof).all() == before
                    for row in before:
                        expected = (
                            (None, None)
                            if recovering and row.mode == "document"
                            else (row.attempt_id, row.acknowledgement_sha256)
                        )
                        assert (
                            db.exec_driver_sql(
                                "SELECT released_attempt_id,released_acknowledgement_sha256 "
                                "FROM intake_capacity.charges WHERE batch_id=%s",
                                (row.batch_id,),
                            ).one()
                            == expected
                        )
                    assert db.exec_driver_sql(
                        "SELECT * FROM intake_capacity.inspect_usage('tenant')"
                    ).one() == (
                        int(recovering),
                        2,
                        100000,
                        reserved,
                    )
                if recovering:
                    # Apply the same deployed grants to the restored database.
                    with monkeypatch.context() as env:
                        env.setenv(
                            "KOINON_MIGRATION_DATABASE_URL",
                            target.set(drivername="postgresql").render_as_string(hide_password=False),
                        )
                        for key, url in folder_roles.items():
                            env.setenv(
                                key, url.set(database=target.database).render_as_string(hide_password=False)
                            )
                        load("deploy/provision_roles.py").provision(grants=True)
                    race_recovery_and_settlement(
                        target,
                        folder_roles,
                        doc.batch_id,
                        doc.winning_upload_id,
                        doc.attempt_id,
                        doc.acknowledgement_sha256,
                    )


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_backfill_keeps_a_native_commit_without_primary_acknowledgement_charged(
    producer, source_files, worker, folder_roles, managed_originals, source_database, tmp_path, monkeypatch
):
    restore = load("deploy/tests/test_source_batch_history.py").populated_predecessor
    publisher = folder_roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]
    async with worker_login(producer.review.context, publisher):
        assert await worker.run_once("tenant", "issuer|alice", producer.run_id) in {"running", "reconciling"}
    current = await claim_native(SimpleNamespace(producer=producer, files=source_files))
    port, _, _ = await dataset_native(
        current,
        source_database,
        tmp_path,
        monkeypatch,
        enforce_writers=True,
        deployed_writer=folder_roles["KOINON_STRUCTURED_DATABASE_URL"],
    )
    port.retained = SimpleNamespace(get=managed_originals)
    async with worker_login(producer.review.context, publisher):
        receipt = await port.execute(current.lease, producer.entry.content)
        assert (await port.inspect_committed(current.lease)).receipt == receipt
    with restore(source_database[0]) as (_, engine):
        with engine.connect() as db:
            assert db.exec_driver_sql(
                "SELECT h.acknowledgement_sha256,n.receipt_json->>'source_attempt_id' "
                "FROM koinon_content_publication_baselines h JOIN koinon_content_imports a "
                "ON a.id=h.attempt_id JOIN flyquery_bulk_operations n ON n.id::text=a.intake_item_id "
                "WHERE h.attempt_id=%s",
                (receipt.source_attempt_id,),
            ).one() == (None, receipt.source_attempt_id)
        upgrade_sources(engine, "koinon_0097_intake_capacity")
        with engine.connect() as db:
            assert db.exec_driver_sql(
                "SELECT retained_item_count,released_attempt_id,released_acknowledgement_sha256 "
                "FROM intake_capacity.charges WHERE batch_id=%s",
                (current.lease.batch_id,),
            ).one() == (1, None, None)
            assert db.exec_driver_sql(
                "SELECT charged_batches,retained_items FROM intake_capacity.inspect_usage('tenant')"
            ).one() == (1, 1)
