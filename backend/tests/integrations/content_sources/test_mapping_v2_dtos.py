# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Folder proposals retain exact user choices and reject mixed-version inputs."""

import pytest
from pydantic import ValidationError

from koinon.integrations.content_sources.mapping_v2_dtos import FolderMappingReviewInput


def proposal(**changes):
    return {
        "schema_version": 2,
        "source_kind": "folder",
        "connection_id": "connection",
        "drive_id": "drive",
        "root_id": "root",
        "destination": {"workspace_id": "workspace", "project_id": "project", "parent_id": "folder"},
        "recursive": True,
        "removal_policy": "pause_for_review",
        "processing_policy": {
            "kind": "by_file_type",
            "routing_revision": "a" * 64,
            "included_formats": [".xlsx", ".pdf"],
        },
        **changes,
    }


def test_folder_proposal_canonicalizes_formats_and_stable_exclusions():
    result = FolderMappingReviewInput.model_validate(proposal(excluded_ids=["z", "a"]))
    assert result.processing_policy.included_formats == [".pdf", ".xlsx"]
    assert result.excluded_ids == ["a", "z"]
    assert FolderMappingReviewInput.model_validate(result.model_dump(mode="json")) == result


@pytest.mark.parametrize(
    "formats", [[".PDF"], [".pdf", ".pdf"], ["../pdf"], [".csv.gz.exe"], [".a" * 65], [".pdf\n"]]
)
def test_folder_proposal_rejects_ambiguous_formats(formats):
    data = proposal()
    data["processing_policy"]["included_formats"] = formats
    with pytest.raises(ValidationError):
        FolderMappingReviewInput.model_validate(data)


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": 1},
        {"schema_version": True},
        {"schema_version": 2.0},
        {"source_kind": "file"},
        {"mode": "dataset"},
        {"formats": [".pdf"]},
        {"recursive": "true"},
        {"excluded_ids": ["same", "same"]},
        {"excluded_ids": ["bad\nidentifier"]},
        {"drive_id": "drive\x00"},
        {"root_id": "root\n"},
    ],
)
def test_folder_proposal_rejects_old_or_unsafe_source_rules(changes):
    with pytest.raises(ValidationError):
        FolderMappingReviewInput.model_validate(proposal(**changes))


def test_folder_proposal_never_accepts_caller_derived_routes():
    data = proposal()
    data["processing_policy"]["routes"] = [
        {"format": ".pdf", "mode": "dataset", "processor_revision": "a" * 64}
    ]
    with pytest.raises(ValidationError):
        FolderMappingReviewInput.model_validate(data)


def test_folder_proposal_requires_an_explicit_schema_version():
    data = proposal()
    del data["schema_version"]
    with pytest.raises(ValidationError):
        FolderMappingReviewInput.model_validate(data)


def test_mixed_folder_can_review_one_dataset_but_not_duplicate_replacement_objects():
    replacement = {
        "object_id": "object",
        "remote_version": "version",
        "content_sha256": "a" * 64,
        "baseline_sha256": "b" * 64,
        "new_locator_set_sha256": "c" * 64,
        "replacements": [{"new_locator": "sheet", "previous_table_id": None}],
    }
    result = FolderMappingReviewInput.model_validate(proposal(replacement_resolutions=[replacement]))
    assert result.replacement_resolutions[0].object_id == "object"
    with pytest.raises(ValidationError):
        FolderMappingReviewInput.model_validate(proposal(replacement_resolutions=[replacement, replacement]))


def test_folder_proposal_bounds_total_replacement_review_bytes():
    resolutions = [
        {
            "object_id": f"object-{index}",
            "remote_version": "version",
            "content_sha256": "a" * 64,
            "baseline_sha256": "b" * 64,
            "new_locator_set_sha256": "c" * 64,
            "replacements": [
                {"new_locator": str(locator) + "x" * 2044, "previous_table_id": None} for locator in range(16)
            ],
        }
        for index in range(16)
    ]
    with pytest.raises(ValidationError, match="bounded review size"):
        FolderMappingReviewInput.model_validate(proposal(replacement_resolutions=resolutions))
