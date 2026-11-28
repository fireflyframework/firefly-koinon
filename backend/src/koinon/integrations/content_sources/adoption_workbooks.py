# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Verify the complete Structured projection by replaying its retained input."""

import asyncio
import hashlib
import inspect
import json
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from flyquery.core.services.ingestion.compression import decompress_to_temp
from flyquery.core.services.ingestion.format_detect import detect_format
from flyquery.core.services.ingestion.reader import TableExtractionRules
from flyquery.core.services.ingestion.reader_factory import get_reader
from flyquery.core.services.ingestion.resources import resource_scope
from flyquery.core.services.ingestion.stages.parse import _sanitise_name

from koinon.integrations.content_sources.file_intake_port import changed
from koinon.knowledge.bulk.structured_dtos import StructuredCommitReceipt


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


async def replay_workbook(original: Path, extraction: dict, receipt: StructuredCommitReceipt) -> None:
    """Require one exact materialization for every published table, in native order."""
    filename = extraction["original_filename"]
    file_format = extraction["file_format"]
    compression = extraction["compression"]
    options = {
        key: extraction[key] for key in ("workspace_locale", "type_infer_sample_rows", "max_title_rows")
    }
    lineage = extraction["sections"]
    if (
        len(lineage) != len(receipt.tables)
        or original.stat().st_size != receipt.size_bytes
        or await asyncio.to_thread(_sha256, original) != receipt.sha256
        or not isinstance(options["workspace_locale"], str)
        or not 1 <= len(options["workspace_locale"]) <= 64
        or type(options["type_infer_sample_rows"]) is not int
        or not 1 <= options["type_infer_sample_rows"] <= 1_000_000
        or type(options["max_title_rows"]) is not int
        or not 0 <= options["max_title_rows"] <= 1024
    ):
        raise changed()
    with original.open("rb") as contents:
        if detect_format(filename, contents.read(256)) != (file_format, compression):
            raise changed()
    reader = get_reader(file_format=file_format, compression="none")
    implementation = type(reader).__module__ + "." + type(reader).__qualname__
    reader_file = inspect.getsourcefile(type(reader))
    if not reader_file:
        raise changed()
    reader_sha256 = await asyncio.to_thread(_sha256, Path(reader_file))
    with TemporaryDirectory(dir=original.parent) as scratch, resource_scope(None), ExitStack() as cleanup:
        # Readers can use the suffix when opening a workbook. Its basename is never caller-controlled.
        source = Path(scratch) / f"input.{file_format}"
        if compression == "none":
            source.hardlink_to(original)
        else:
            archive = Path(scratch) / f"input.{file_format}.{compression}"
            archive.hardlink_to(original)
            expanded = Path(await decompress_to_temp(str(archive), compression))
            cleanup.callback(expanded.unlink, missing_ok=True)
            # Both outputs live on the verifier temporary filesystem.
            source.hardlink_to(expanded)
        proposed = await reader.enumerate_tables(str(source), TableExtractionRules())
        if len(proposed) != len(receipt.tables):
            raise changed()
        output = Path(scratch) / "table.parquet"
        for index, (section, table) in enumerate(zip(proposed, receipt.tables, strict=True)):
            observed = lineage[index]
            if (
                observed["table_id"] != str(table.table_id)
                or observed["implementation"] != implementation
                or observed["implementation_sha256"] != reader_sha256
                or observed["sheet_or_json_path"] != section.sheet_or_json_path
                or (section.sheet_or_json_path is not None and observed["table_label"] != section.name)
            ):
                raise changed()
            native_name = Path(filename).stem if len(proposed) == 1 else section.name
            if (table.ordinal, table.name, table.sheet_or_json_path) != (
                index,
                _sanitise_name(native_name),
                section.sheet_or_json_path,
            ):
                raise changed()
            result = await reader.materialise(str(source), section, str(output), **options)
            schema = sorted((column.name, column.data_type) for column in result.columns)
            if (
                len(schema) != table.n_columns
                or result.n_rows_actual != table.n_rows_actual
                or hashlib.sha256(json.dumps(schema).encode()).hexdigest() != table.schema_sha256
                or output.stat().st_size != table.parquet_byte_size
                or await asyncio.to_thread(_sha256, output) != table.parquet_sha256
            ):
                raise changed()
            output.unlink()
