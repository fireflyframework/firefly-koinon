# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Build exact dataset baselines and discover members in request-owned scratch storage."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

from koinon.integrations.content_sources.lifecycle import _no_remote_unit
from koinon.integrations.content_sources.replacement_operations import changed


def dataset_baseline(previous, policy_id):
    from koinon.knowledge.bulk.structured_dtos import DatasetReplacementBaseline

    receipt = previous.acknowledgement_json["native_receipt"]
    plans = {
        member["catalog_table_id"]: member
        for member in previous.descriptor_json["members"]
        if member.get("action") != "remove"
    }
    if (
        receipt["domain"] != "structured"
        or set(plans) != {member["catalog_table_id"] for member in receipt["tables"]}
        or len(plans) != len(receipt["tables"])
        or any(
            (
                plans[member["catalog_table_id"]]["table_id"],
                plans[member["catalog_table_id"]]["snapshot_id"],
            )
            != (member["table_id"], member["snapshot_id"])
            for member in receipt["tables"]
        )
    ):
        raise changed()
    revision = "cpv1:" + previous.acknowledgement_sha256
    return DatasetReplacementBaseline.model_validate(
        {
            "dataset_id": receipt["native_asset_id"],
            "catalog_dataset_id": previous.asset_id,
            "source_attempt_id": previous.attempt_id,
            "imported_version_id": previous.attempt_id,
            "catalog_file_version_id": receipt["file_version_id"],
            "policy_id": policy_id,
            "local_revision": revision,
            "source_generation": previous.descriptor_json["identity"]["generation"],
            "policy_revision": previous.descriptor_json["identity"]["mapping_revision"],
            "sha256": receipt["sha256"],
            "native_file_id": receipt["native_file_id"],
            "members": [
                {
                    **{key: member[key] for key in ("table_id", "catalog_table_id", "snapshot_id")},
                    "member_key": plans[member["catalog_table_id"]]["member_key"],
                    "source_file_id": receipt["native_file_id"],
                    "local_revision": revision,
                    "sha256": receipt["sha256"],
                }
                for member in receipt["tables"]
            ],
        }
    )


async def discover(filename, content, settings):
    """Read the complete bounded member manifest without model calls or native writes."""
    from flyquery.core.services.ingestion.compression import decompress_to_temp
    from flyquery.core.services.ingestion.format_detect import detect_format
    from flyquery.core.services.ingestion.reader import TableExtractionRules
    from flyquery.core.services.ingestion.reader_factory import get_reader
    from flyquery.core.services.ingestion.resources import resource_scope

    from koinon.knowledge.bulk.structured_dtos import SourceReplacementDiscovery

    _no_remote_unit()
    file_format, compression = detect_format(filename, content[:8192])
    with (
        resource_scope(settings),
        TemporaryDirectory(prefix="koinon-source-discovery-", dir=settings.ingest_scratch_root) as directory,
    ):
        path = Path(directory) / "original"
        path.write_bytes(content)
        unpacked = None
        try:
            if compression != "none":
                unpacked = await decompress_to_temp(str(path), compression)
            reader = get_reader(file_format=file_format, compression="none")
            proposed = tuple(await reader.enumerate_tables(unpacked or str(path), TableExtractionRules()))
            return SourceReplacementDiscovery.capture(
                filename=filename,
                file_format=file_format,
                compression=compression,
                content_sha256=hashlib.sha256(content).hexdigest(),
                proposed=proposed,
            )
        finally:
            if unpacked is not None:
                Path(unpacked).unlink(missing_ok=True)
