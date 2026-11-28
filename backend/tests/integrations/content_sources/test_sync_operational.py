# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Installation processing presentation reports only effective, enforced bounds."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from flycanon.config import CanonSettings
from flyquery.config import FlyquerySettings


def test_document_limits_are_restrictive_and_revision_ignores_private_storage_paths():
    from koinon.integrations.content_sources.processing_presentation import processing_summary

    native = CanonSettings(max_bytes=4096, file_wall_seconds=110, file_chunks_max=100)
    bulk = SimpleNamespace(max_batch_bytes=50000, processing_timeout_seconds=90)
    summary = processing_summary("document", native, bulk, 2048, [".txt", ".md"])
    assert summary.limits.max_file_bytes == 2048
    assert summary.limits.max_processing_seconds is None
    assert summary.limits.max_chunks == 100
    assert summary.formats == [".md", ".txt"]
    assert summary.available and summary.authority == "installation"
    native.object_store_localfs_root = "/private/changed"
    assert processing_summary("document", native, bulk, 2048, [".txt", ".md"]).revision == summary.revision
    native.chunk_size_tokens += 100
    assert processing_summary("document", native, bulk, 2048, [".txt", ".md"]).revision != summary.revision
    assert "private" not in summary.model_dump_json()


def test_dataset_limits_do_not_invent_text_or_chunk_limits():
    from koinon.integrations.content_sources.processing_presentation import processing_summary

    native = FlyquerySettings(max_file_bytes=1000, ingest_reader_timeout_seconds=45)
    bulk = SimpleNamespace(max_batch_bytes=50000, processing_timeout_seconds=90)
    summary = processing_summary("dataset", native, bulk, 2048, [".csv"])
    assert summary.limits.max_file_bytes == 1000
    assert summary.limits.max_processing_seconds is None
    assert summary.limits.max_text_bytes is None and summary.limits.max_chunks is None
    native.ingest_excel_max_cells -= 1
    assert processing_summary("dataset", native, bulk, 2048, [".csv"]).revision != summary.revision


@pytest.mark.parametrize("setting,value", [
    ("default_locale", "en-GB"),
    ("sample_n", 42),
    ("profile_row_threshold", 42),
    ("pii_scanner", "disabled"),
    ("pii_policy_samples", "reject"),
])
def test_dataset_processing_change_invalidates_reviewed_processing(setting, value):
    from koinon.integrations.content_sources.processing_presentation import (
        assert_processing_revision,
        processing_summary,
    )
    from koinon.jobs.errors import JobConflict

    native = FlyquerySettings(default_locale="en-US")
    bulk = SimpleNamespace(max_batch_bytes=50000, processing_timeout_seconds=90)
    reviewed = processing_summary("dataset", native, bulk, 2048, [".csv"])
    assert assert_processing_revision(reviewed, reviewed.revision) == reviewed

    native = FlyquerySettings(**{**native.model_dump(), setting: value})
    current = processing_summary("dataset", native, bulk, 2048, [".csv"])
    with pytest.raises(JobConflict) as caught:
        assert_processing_revision(current, reviewed.revision)
    assert caught.value.code == "SOURCE_PROCESSING_CHANGED"


def test_processing_binding_rejects_unknown_and_changed_installed_behavior():
    from koinon.integrations.content_sources.processing_presentation import (
        assert_processing_revision,
        processing_summary,
    )
    from koinon.jobs.errors import JobConflict

    native = CanonSettings(max_bytes=4096)
    bulk = SimpleNamespace(max_batch_bytes=50000, processing_timeout_seconds=90)
    original = processing_summary("document", native, bulk, 2048, [".txt"])
    assert assert_processing_revision(original, original.revision) == original
    native.chunk_size_tokens += 1
    current = processing_summary("document", native, bulk, 2048, [".txt"])
    for recorded in (None, original.revision):
        with pytest.raises(JobConflict) as caught:
            assert_processing_revision(current, recorded)
        assert caught.value.code == "SOURCE_PROCESSING_CHANGED"


def test_operational_facts_are_policy_bound_and_never_inferred_from_succeeded_status():
    from koinon.integrations.content_sources.sync_presentation import operational_projection

    now = datetime(2026, 11, 13, tzinfo=UTC)
    mapping = SimpleNamespace(status="active")
    state = SimpleNamespace(
        accepted_policy_id="new",
        enabled=True,
        next_run_at=now + timedelta(minutes=10),
        scheduler_retry_not_before=now + timedelta(minutes=1),
    )
    policy = SimpleNamespace(
        id="new", revision=3, policy_json={"request": {"schedule": {"kind": "interval"}}}
    )
    previous = SimpleNamespace(
        id="old-run",
        policy_id="old",
        status="succeeded",
        mapping_revision=2,
        created_at=now - timedelta(hours=1),
        finished_at=now,
        source_checked_at=now,
        source_check_kind="full",
        completion_outcome="changes_applied",
    )
    latest = SimpleNamespace(
        **{**vars(previous), "id": "latest", "policy_id": "new", "completion_outcome": None}
    )
    result = operational_projection(mapping, state, policy, (None, latest, previous, previous), now=now)
    assert result.last_complete_check is None and result.last_successful_sync is None
    assert result.latest_run.id == "latest" and result.current_run is None
    assert result.dispatch_retry_not_before == now + timedelta(minutes=1)
    result = operational_projection(mapping, state, policy, (None, latest, latest, latest), now=now)
    assert result.last_complete_check.run_id == "latest" and result.last_successful_sync is None
    state.scheduler_retry_not_before = None
    result = operational_projection(mapping, state, policy, (None, latest, latest, latest), now=now)
    assert result.status_reason == "unknown_outcome"
