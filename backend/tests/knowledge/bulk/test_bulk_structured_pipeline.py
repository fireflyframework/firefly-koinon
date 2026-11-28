# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
import hashlib
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from pyfly.kernel import ConflictException

from koinon.knowledge.bulk.dtos import BulkDestination
from koinon.knowledge.bulk.queue import BulkLease
from koinon.knowledge.bulk.structured_dtos import (
    StructuredCommitReceipt,
    StructuredOperationIdentity,
    StructuredOperationState,
)


@pytest.mark.parametrize(
    ("incomplete", "missing_source_producer"),
    [(False, None), (True, None), (False, "prepare"), (False, "finalize")],
)
async def test_prepared_dataset_resume_publishes_without_processing_replay(
    tmp_path, monkeypatch, incomplete, missing_source_producer
):
    from flyquery.core.services.ingestion.reader import ColumnSchema, MaterialiseResult, ProposedTable
    from flyquery.core.services.ingestion.stages.parse import ParsedTable

    from koinon.knowledge.bulk import structured_pipeline as module

    identity = StructuredOperationIdentity(
        operation_id=uuid4(),
        tenant_id="north",
        workspace_id=uuid4(),
        dataset_id=uuid4(),
        file_id=uuid4(),
        actor="owner",
        catalog_source_id="source",
        catalog_dataset_id="asset",
        catalog_file_version_id="version",
        filename="facts.csv",
        sha256=hashlib.sha256(b"original").hexdigest(),
        size_bytes=8,
    )
    lease = BulkLease(
        job_id="job",
        item_id=str(identity.operation_id),
        batch_id="batch",
        tenant_id="north",
        subject="owner",
        token_id=None,
        worker_id="worker",
        attempt=1,
        source_id="source",
        asset_id="asset",
        filename="facts.csv",
        size_bytes=8,
        sha256=identity.sha256,
        mode="dataset",
        destination=BulkDestination(workspace_id="workspace", project_id="project", parent_id="parent"),
    )
    active = {"gate": 0, "unit": 0}
    source_admission = object() if missing_source_producer == "prepare" else None
    state = None

    @asynccontextmanager
    async def publication(*args):
        active["gate"] += 1
        try:
            yield source_admission
        finally:
            active["gate"] -= 1

    class Unit:
        async def get(self, _):
            return state

        async def admit(self, _):
            nonlocal state
            assert active["gate"] and active["unit"]
            state = StructuredOperationState(identity=identity, status="admitted")
            return state

        async def plan(self, _, plan):
            nonlocal state
            assert active["gate"] and active["unit"]
            state = state.model_copy(update={"plan": plan})
            return state

        async def prepared(self, _, tables):
            nonlocal state
            assert active["gate"] and active["unit"]
            state = state.model_copy(update={"prepared": tables, "status": "prepared"})
            return state

        async def publication(self, _):
            assert active["gate"] and active["unit"]
            return state

        async def commit(self, _):
            nonlocal state
            assert active["gate"] and active["unit"]
            state = state.model_copy(
                update={
                    "status": "committed",
                    "receipt": StructuredCommitReceipt(
                        file_id=identity.file_id,
                        dataset_id=identity.dataset_id,
                        sha256=identity.sha256,
                        size_bytes=8,
                        object_key="raw/owned",
                        tables=state.prepared,
                    ),
                }
            )
            return state

    @asynccontextmanager
    async def write():
        active["unit"] += 1
        try:
            yield Unit()
        finally:
            active["unit"] -= 1

    raw = tmp_path / "raw.csv"
    parquet = tmp_path / "output.parquet"
    receive = AsyncMock()

    async def received(**values):
        assert state.status == "admitted" and active["gate"] and values["file_id"] == identity.file_id
        raw.write_bytes(b"original")
        return SimpleNamespace(
            local_temp_path=str(raw),
            file_format="csv",
            compression="none",
            size_bytes=8,
            file_id=identity.file_id,
            content_hash_sha256=identity.sha256,
        )

    receive.side_effect = received

    async def parsed(**values):
        assert values["extract_only"] is True and values["append_only"] is True and values["max_tables"] == 16
        ids = await values["reserve_tables"]((ProposedTable("facts", None, 1, 1),))
        assert state.plan and ids[0] == state.plan[0].table_id
        assert state.plan[0].member_key == "root"
        assert state.plan[0].parser_fingerprint == "koinon.source-member-locators.v1"
        parquet.write_bytes(b"parquet")
        return [
            ParsedTable(
                table_id=ids[0],
                name="facts",
                qualified_name="bulk.facts",
                sheet_or_json_path=None,
                parquet_key="parquet/owned",
                result=MaterialiseResult(
                    "parquet/owned", 7, 1, (ColumnSchema("column0", "INTEGER", False, 0),)
                ),
                local_parquet_path=str(parquet),
                lineage_receipt={
                    "run_id": str(uuid4()),
                    "parquet_sha256": hashlib.sha256(b"parquet").hexdigest(),
                    "parquet_byte_size": 7,
                },
            )
        ]

    parse = AsyncMock(side_effect=parsed)

    async def reconciled(**values):
        return SimpleNamespace(snapshot_id=values["snapshot_id"], n_columns=1, n_rows_actual=1)

    embed = AsyncMock(
        return_value={"objects_processed": 2, "embeddings_written": 1 if incomplete else 2, "model": "bound"}
    )
    published = AsyncMock()

    async def publish(**values):
        assert active["gate"] and active["unit"] and values["emit_event"] is False

    published.side_effect = publish
    for name, value in {
        "run_receive": receive,
        "run_parse": parse,
        "run_reconcile": AsyncMock(side_effect=reconciled),
        "run_sample": AsyncMock(),
        "run_profile": AsyncMock(),
        "run_embed": embed,
        "run_publish": published,
    }.items():
        monkeypatch.setattr(module, name, value)
    operations = SimpleNamespace(
        configuration=lambda: SimpleNamespace(default_locale="en-US"),
        native=lambda: SimpleNamespace(sessionmaker=object()),
        write=write,
    )
    queue = SimpleNamespace(
        check=AsyncMock(),
        _check=AsyncMock(),
        publication=publication,
        reserve_tables=AsyncMock(
            side_effect=lambda _, plans: tuple(
                p.model_copy(update={"catalog_table_id": f"catalog-{p.ordinal}"}) for p in plans
            )
        ),
    )
    stores = SimpleNamespace(get=Mock(return_value=object()))
    workspaces = SimpleNamespace(
        get=lambda: SimpleNamespace(
            get=AsyncMock(return_value={"tenant_id": "north", "storage_used_bytes": 0}),
            track_storage=AsyncMock(),
        )
    )
    pipeline = module.StructuredBulkPipeline(
        operations, queue, stores, workspaces, SimpleNamespace(get=lambda: object())
    )
    if missing_source_producer == "prepare":
        stores.get.return_value = None
        with pytest.raises(ConflictException) as failed:
            await pipeline.prepare(lease, identity, b"original")
        assert failed.value.code == "SOURCE_PUBLICATION_DENIED"
        assert state is None
        receive.assert_not_awaited()
        return
    if incomplete:
        with pytest.raises(ConflictException) as failed:
            await pipeline.prepare(lease, identity, b"original")
        assert failed.value.code == "BULK_EMBEDDING_INCOMPLETE" and state.status == "admitted"
        published.assert_not_awaited()
    else:
        prepared = await pipeline.prepare(lease, identity, b"original")
        assert prepared.status == "prepared" and len(prepared.prepared) == 1
        assert prepared.prepared[0].qualified_name == "bulk.facts"
        assert prepared.prepared[0].sheet_or_json_path is None
        legacy = prepared.prepared[0].model_dump(mode="json", by_alias=True)
        legacy.pop("qualified_name")
        legacy.pop("sheet_or_json_path", None)
        from koinon.knowledge.bulk.structured_dtos import PreparedStructuredTable

        restored = PreparedStructuredTable.model_validate(legacy)
        assert restored.model_dump(mode="json", by_alias=True) == legacy
        stores.get.reset_mock()
        receive.reset_mock()
        parse.reset_mock()
        embed.reset_mock()
        if missing_source_producer == "finalize":
            source_admission = object()
            pipeline.publishers = SimpleNamespace(get=lambda: None)
            with pytest.raises(ConflictException) as failed:
                await pipeline.finalize(lease, identity)
            assert failed.value.code == "SOURCE_PUBLICATION_DENIED"
            assert state.status == "prepared"
            published.assert_not_awaited()
            return
        final = await pipeline.finalize(lease, identity)
        assert final.status == "committed" and final.receipt.sha256 == identity.sha256
        receive.assert_not_awaited()
        parse.assert_not_awaited()
        embed.assert_not_awaited()
        stores.get.assert_not_called()
        published.assert_awaited_once()
    assert not raw.exists() and not parquet.exists()


@pytest.mark.parametrize("context", ["absent", "different", "expired", "detached"])
async def test_source_stage_keeps_lease_check_outside_its_own_live_observer(context):
    import asyncio
    from contextvars import copy_context

    from flyquery.core.services.ingestion import lineage

    from koinon.integrations.content_sources.source_structured import StructuredSourceProducer
    from koinon.knowledge.bulk.structured_pipeline import StructuredBulkPipeline

    sink = SimpleNamespace(emit=AsyncMock())
    producer = StructuredSourceProducer(
        None,
        None,
        None,
        SimpleNamespace(
            actor="actor",
            tenant_id="tenant",
            workspace_id=uuid4(),
            dataset_id=uuid4(),
        ),
        None,
        SimpleNamespace(sink=lambda **kwargs: sink),
        uuid4(),
    )
    queue = SimpleNamespace(
        check=AsyncMock(side_effect=ConflictException("Lease expired", code="BULK_LEASE_LOST"))
    )
    pipeline = StructuredBulkPipeline(None, queue, None, None, None)

    async def denied_stage():
        with pytest.raises(ConflictException) as denied:
            async with pipeline._stage(object(), producer.operation, producer, "run", "sample"):
                pytest.fail("Revoked work entered the native sample stage")
        assert denied.value.code == "BULK_LEASE_LOST"

    if context == "absent":
        await denied_stage()
    elif context == "different":
        with lineage.observe(sink):
            await denied_stage()
    elif context == "expired":
        with lineage.observe(producer):
            saved = copy_context()
        assert not saved.run(lineage.is_observing, producer)
        await asyncio.create_task(denied_stage(), context=saved)
    else:
        with lineage.observe(producer):
            await asyncio.create_task(denied_stage())
    sink.emit.assert_not_awaited()


async def test_source_stage_releases_input_publication_before_external_work():
    from flyquery.core.services.ingestion import lineage

    from koinon.knowledge.bulk.structured_pipeline import StructuredBulkPipeline

    execution, identity, admission = object(), object(), object()
    held = False
    events = []

    @asynccontextmanager
    async def publication(lease):
        nonlocal held
        assert lease is execution
        held = True
        try:
            yield admission
        finally:
            held = False

    async def emit(event, **values):
        events.append((values["kind"], held))

    producer = SimpleNamespace(
        admission=admission,
        execution=execution,
        operation=identity,
        current_for_task=True,
        check=lambda: None,
        emit=emit,
    )
    pipeline = StructuredBulkPipeline(None, SimpleNamespace(publication=publication), None, None, None)
    with lineage.observe(producer):
        async with pipeline._stage(execution, identity, producer, "abc", "sample"):
            assert not held
            assert events == [("stage_input", True)]
    assert events == [("stage_input", True), ("stage_completed", False)]
