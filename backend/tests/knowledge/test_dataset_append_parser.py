# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from tests.knowledge.test_source_structured_runtime import source_database as source_database
from tests.knowledge.test_source_structured_runtime import structured_database as structured_database


@pytest.mark.integration
async def test_append_name_collision_never_changes_existing_native_table(structured_database):
    from flyquery.core.services.ingestion.stages import parse
    from flyquery.models.entities import File, Table
    from pyfly.kernel import ConflictException
    from sqlalchemy import select, update

    fixture = structured_database
    original, incoming = uuid4(), uuid4()
    async with fixture.source.engine.begin() as connection:
        for file_id in (original, incoming):
            await connection.execute(
                File.__table__.insert().values(
                    id=file_id,
                    tenant_id="retained",
                    workspace_id=fixture.workspace,
                    dataset_id=fixture.dataset,
                    original_filename="orders.csv",
                    file_format="csv",
                    size_bytes=42,
                    content_hash_sha256="a" * 64,
                    object_store_key=str(file_id),
                    uploaded_by="owner",
                )
            )
        await connection.execute(
            update(Table).where(Table.id == fixture.table).values(source_file_id=original)
        )

    with pytest.raises(ConflictException) as error:
        await parse._insert_table(
            table_id=uuid4(),
            tenant_id="retained",
            workspace_id=fixture.workspace,
            dataset_id=fixture.dataset,
            source_file_id=incoming,
            name="orders",
            qualified_name="orders",
            sheet_or_json_path=None,
            session_factory=fixture.source.sessionmaker,
            append_only=True,
        )
    assert error.value.code == "DATASET_APPEND_TABLE_EXISTS"
    async with fixture.source.engine.connect() as connection:
        rows = await connection.execute(
            select(Table.id, Table.source_file_id).where(Table.dataset_id == fixture.dataset)
        )
        assert rows.all() == [(fixture.table, original)]


@pytest.mark.parametrize("table_limit", [1, 128])
async def test_append_parser_never_swallows_a_section_failure_or_exceeds_enumerated_bound(
    tmp_path, monkeypatch, table_limit
):
    from flyquery.config import FlyquerySettings
    from flyquery.core.services.ingestion.reader import ProposedTable
    from flyquery.core.services.ingestion.stages import parse
    from pyfly.kernel import PayloadTooLargeException

    source = tmp_path / "input.xlsx"
    source.write_bytes(b"controlled parser input")
    reader = SimpleNamespace(
        enumerate_tables=AsyncMock(return_value=[ProposedTable(name, name, 1, 1) for name in ("One", "Two")]),
        materialise=AsyncMock(side_effect=RuntimeError("worksheet failed")),
    )
    monkeypatch.setattr(parse, "get_reader", lambda **_: reader)
    monkeypatch.setattr(parse, "_next_version", AsyncMock(return_value=1))
    with pytest.raises(PayloadTooLargeException if table_limit == 1 else RuntimeError):
        await parse.run_parse(
            tenant_id="north",
            workspace_id=uuid4(),
            dataset_id=uuid4(),
            file_id=uuid4(),
            local_temp_path=str(source),
            file_format="xlsx",
            compression="none",
            object_store=object(),
            session_factory=lambda: None,
            settings=FlyquerySettings(),
            append_only=True,
            max_tables=table_limit,
        )
    assert reader.materialise.await_count == (0 if table_limit == 1 else 1)
