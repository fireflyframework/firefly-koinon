# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Replacement discovery parses actual request-owned files without materializing tables."""

import gzip
import hashlib
from dataclasses import replace

import pytest
from flyquery.config import FlyquerySettings
from pyfly.kernel import ConflictException

from koinon.integrations.content_sources.dtos import Account, RemoteItem, SourceScope
from koinon.integrations.content_sources.mapping_dtos import MappingReviewInput
from koinon.integrations.content_sources.replacement_datasets import discover
from koinon.integrations.content_sources.replacement_preview import (
    SourceReplacementPreviews,
)
from koinon.integrations.content_sources.replacement_preview_port import ReplacementPreviewCapture


async def test_real_csv_discovery_preserves_only_member_metadata_and_cleans_scratch(tmp_path):
    content = b"amount,country\n12,Spain\n34,France\n"
    settings = FlyquerySettings(ingest_scratch_root=str(tmp_path))
    result = await discover("Invoices.csv", content, settings)
    assert result.content_sha256 == hashlib.sha256(content).hexdigest()
    assert len(result.proposed) == 1 and result.proposed[0].name == "Invoices"
    assert result.proposed[0].n_columns == 2
    assert "Spain" not in result.model_dump_json()
    assert list(tmp_path.iterdir()) == []


async def test_compressed_discovery_rejects_expansion_and_removes_request_owned_files(tmp_path):
    from flyquery.core.services.ingestion.resources import IngestionResourceLimitError

    settings = FlyquerySettings(ingest_scratch_root=str(tmp_path), ingest_decompressed_max_bytes=32)
    compressed = gzip.compress(b"amount\n" + b"12345\n" * 100)
    with pytest.raises(IngestionResourceLimitError):
        await discover("Invoices.csv.gz", compressed, settings)
    assert list(tmp_path.iterdir()) == []


def remote_selection():
    scope = SourceScope(Account("google_drive", "subject"), "drive")
    root = RemoteItem(scope, "root", "Reports", "folder", "root-v1", None, "", ())
    item = RemoteItem(scope, "file", "Invoices.csv", "file", "v2", 40, "text/csv", ("root",), True)

    class Provider:
        async def check_access(self, identifier):
            return await self.get_item(identifier)

        async def root(self):
            return root

        async def get_item(self, identifier):
            return root if identifier == "root" else self.item

    provider = Provider()
    provider.item = item
    selected = MappingReviewInput(
        connection_id="connection",
        drive_id="drive",
        root_id="root",
        mode="dataset",
        formats=[".csv"],
        removal_policy="retire",
        recursive=True,
        destination={"workspace_id": "workspace", "project_id": "project", "parent_id": "folder"},
    )
    capture = ReplacementPreviewCapture(
        identity=(),
        connection=selected.connection_id,
        scope=scope,
        item_id="file",
        selected=selected,
        root_ancestry=("root",),
        authority_sha256="a" * 64,
        baseline_sha256="b" * 64,
        previous_members=(),
    )
    return provider, capture


async def test_preview_remote_selection_uses_real_ancestry_and_accepted_format():
    provider, capture = remote_selection()
    item, proof, choice = await SourceReplacementPreviews._preview_remote(provider, capture, "v2")
    assert item.item_id == "file" and proof.ancestors("file") == ("root",)
    assert choice.filename == "Invoices.csv" and choice.reason is None


async def test_preview_requires_current_download_access_not_only_metadata_visibility():
    from koinon.integrations.content_sources.errors import SourceError

    provider, capture = remote_selection()

    async def denied(identifier):
        raise SourceError("access_denied")

    provider.check_access = denied
    with pytest.raises(SourceError, match="access_denied"):
        await SourceReplacementPreviews._preview_remote(provider, capture, "v2")


@pytest.mark.parametrize("change", ["version", "excluded", "format", "root_ancestry", "scope"])
async def test_preview_remote_selection_rejects_changed_or_unselected_original(change):
    provider, capture = remote_selection()
    if change == "version":
        provider.item = replace(provider.item, version="v3")
    elif change == "excluded":
        capture = replace(capture, selected=capture.selected.model_copy(update={"excluded_ids": ["file"]}))
    elif change == "format":
        provider.item = replace(provider.item, name="Invoices.txt")
    elif change == "scope":
        provider.item = replace(provider.item, scope=SourceScope(Account("google_drive", "other"), "drive"))
    else:
        capture = replace(capture, root_ancestry=("root", "moved"))
    from koinon.integrations.content_sources.errors import SourceError

    with pytest.raises((ConflictException, SourceError)):
        await SourceReplacementPreviews._preview_remote(provider, capture, "v2")
