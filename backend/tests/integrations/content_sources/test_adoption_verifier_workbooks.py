# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Replaying only part of an earlier workbook must never verify its publication."""

import gzip
import hashlib
import inspect
import json
from pathlib import Path
from uuid import uuid4

import pytest
from flyquery.core.services.ingestion.reader import TableExtractionRules
from flyquery.core.services.ingestion.reader_factory import get_reader
from flyquery.core.services.ingestion.resources import resource_scope
from flyquery.core.services.ingestion.stages.parse import _sanitise_name
from openpyxl import Workbook
from pyfly.kernel import ConflictException

from koinon.knowledge.bulk.structured_dtos import PreparedStructuredTable, StructuredCommitReceipt


@pytest.mark.parametrize("compression", ["none", "gz"])
async def test_replay_requires_every_published_worksheet_and_its_exact_contents(tmp_path, compression):
    from koinon.integrations.content_sources.adoption_workbooks import replay_workbook

    book = Workbook()
    for index, title in enumerate(("Sales", "Returns")):
        sheet = book.active if index == 0 else book.create_sheet()
        sheet.title = title
        sheet.append(["item", "quantity"])
        for number in range(1, 9):
            sheet.append([f"SKU{number}", number + index])
    original = tmp_path / "quarter.xlsx"
    book.save(original)
    options = dict(workspace_locale="en-US", type_infer_sample_rows=8192, max_title_rows=3)
    tables = []
    reader = get_reader(file_format="xlsx", compression="none")
    with resource_scope(None):
        sections = await reader.enumerate_tables(str(original), TableExtractionRules())
        for index, section in enumerate(sections):
            path = tmp_path / f"published-{index}.parquet"
            result = await reader.materialise(str(original), section, str(path), **options)
            schema = sorted((c.name, c.data_type) for c in result.columns)
            tables.append(
                PreparedStructuredTable(
                    ordinal=index,
                    table_id=uuid4(),
                    snapshot_id=uuid4(),
                    name=_sanitise_name(section.name),
                    catalog_table_id=f"table{index}",
                    lineage_run_id=uuid4(),
                    n_columns=len(schema),
                    n_rows_actual=result.n_rows_actual,
                    parquet_key=path.name,
                    parquet_byte_size=path.stat().st_size,
                    parquet_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                    schema_sha256=hashlib.sha256(json.dumps(schema).encode()).hexdigest(),
                    sheet_or_json_path=section.sheet_or_json_path,
                )
            )
    assert len(tables) == 2
    if compression == "gz":
        compressed = tmp_path / "quarter.xlsx.gz"
        compressed.write_bytes(gzip.compress(original.read_bytes()))
        original = compressed
    receipt = StructuredCommitReceipt(
        file_id=uuid4(),
        dataset_id=uuid4(),
        sha256=hashlib.sha256(original.read_bytes()).hexdigest(),
        size_bytes=original.stat().st_size,
        object_key="native/original",
        tables=tuple(tables),
    )
    reader_file = inspect.getfile(type(reader))
    extraction = dict(
        original_filename=original.name,
        file_format="xlsx",
        compression=compression,
        **options,
        sections=[
            dict(
                table_id=str(t.table_id),
                table_label=s.name,
                sheet_or_json_path=s.sheet_or_json_path,
                implementation=type(reader).__module__ + "." + type(reader).__qualname__,
                implementation_sha256=hashlib.sha256(Path(reader_file).read_bytes()).hexdigest(),
            )
            for t, s in zip(tables, sections, strict=True)
        ],
    )
    await replay_workbook(original, extraction, receipt)
    for incomplete in (
        receipt.model_copy(update={"tables": tuple(tables[:1])}),
        receipt.model_copy(
            update={
                "tables": (
                    tables[0],
                    tables[1].model_copy(update={"parquet_sha256": tables[0].parquet_sha256}),
                )
            }
        ),
    ):
        with pytest.raises(ConflictException):
            await replay_workbook(
                original,
                {**extraction, "sections": extraction["sections"][: len(incomplete.tables)]},
                incomplete,
            )
    extraction["sections"][1]["implementation_sha256"] = "0" * 64
    with pytest.raises(ConflictException):
        await replay_workbook(original, extraction, receipt)
