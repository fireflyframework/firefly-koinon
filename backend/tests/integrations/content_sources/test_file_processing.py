# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""One folder resolves each complete file to one fixed native processor."""

from dataclasses import replace

import pytest
from pydantic import ValidationError

from koinon.integrations.content_sources.api_dtos import SourceProcessingLimits, SourceProcessingPresentation
from koinon.integrations.content_sources.dtos import Account, RemoteItem, SourceScope
from koinon.integrations.content_sources.file_processing import (
    accept_folder_processing_policy,
    build_folder_processing_capabilities,
    resolve_file_processing,
)
from koinon.integrations.content_sources.mapping_v2_dtos import (
    AcceptedFolderProcessingPolicy,
    FolderProcessingPolicyInput,
    folder_processing_digest,
)
from koinon.jobs.errors import JobConflict
from koinon.knowledge.bulk.dtos import UploadFormat


def capabilities(*, dataset_available=True, dataset_revision="c" * 64, extra_document=()):
    formats = [
        UploadFormat(
            mode="document",
            extensions=[".pdf", ".docx", ".pptx", ".csv", ".xlsx", *extra_document],
            available=True,
        ),
        UploadFormat(mode="dataset", extensions=[".csv", ".xlsx", ".csv.gz"], available=dataset_available),
    ]
    summaries = [
        SourceProcessingPresentation(
            mode=entry.mode,
            revision="b" * 64 if entry.mode == "document" else dataset_revision,
            formats=entry.extensions,
            available=entry.available,
            limits=SourceProcessingLimits(),
        )
        for entry in formats
    ]
    return build_folder_processing_capabilities(formats, summaries)


def accepted_policy(current=None, *, included=None):
    current = current or capabilities()
    return accept_folder_processing_policy(
        FolderProcessingPolicyInput(
            kind="by_file_type",
            routing_revision=current.routing_revision,
            included_formats=included or [".pdf", ".xlsx"],
        ),
        current,
    )


def item(name, *, mime="application/octet-stream", kind="file", version="version", can_download=True):
    return RemoteItem(
        SourceScope(Account("google_drive", "subject"), "drive"),
        "object",
        name,
        kind,
        version,
        128,
        mime,
        ("root",),
        can_download,
    )


def test_mixed_folder_routes_pdf_and_spreadsheet_to_one_processor_each():
    policy = accepted_policy()
    current = capabilities()
    document = resolve_file_processing(item("Guide.PDF"), policy, current)
    sheet = resolve_file_processing(item("Budget.xlsx"), policy, current)
    assert (document.mode, document.format, document.reason) == ("document", ".pdf", None)
    assert (sheet.mode, sheet.format, sheet.reason) == ("dataset", ".xlsx", None)
    assert document.processor_revision != sheet.processor_revision


@pytest.mark.parametrize(
    "name", ["../report.pdf", "folder\\report.pdf", "report.pdf\x00", " report.pdf", "x" * 252 + ".pdf"]
)
def test_unsafe_filenames_never_reach_a_processor(name):
    result = resolve_file_processing(item(name), accepted_policy(), capabilities())
    assert result.mode is None
    assert result.reason == "SOURCE_NAME_UNSUPPORTED"


def test_dataset_ownership_wins_over_document_overlap_and_compound_suffix():
    current = capabilities(extra_document=(".gz",))
    policy = accepted_policy(current, included=[".csv", ".csv.gz", ".gz"])
    csv = resolve_file_processing(item("budget.csv", mime="application/pdf"), policy, current)
    compressed = resolve_file_processing(item("budget.CSV.GZ"), policy, current)
    assert (csv.mode, csv.format, csv.reason) == ("dataset", ".csv", None)
    assert (compressed.mode, compressed.format, compressed.reason) == ("dataset", ".csv.gz", None)


def test_unavailable_dataset_owner_cannot_fall_back_or_be_an_intentional_skip():
    current = capabilities(dataset_available=False)
    policy = accepted_policy(current, included=[".pdf"])
    assert not any(route.format == ".xlsx" for route in current.routes)
    unavailable = resolve_file_processing(item("budget.xlsx"), policy, current)
    unsupported = resolve_file_processing(item("archive.zip"), policy, current)
    deselected = resolve_file_processing(item("guide.docx"), policy, current)
    assert unavailable.reason == "SOURCE_PARSER_UNAVAILABLE" and unavailable.mode is None
    assert unsupported.reason == "SOURCE_FORMAT_UNSUPPORTED"
    assert deselected.reason == "SOURCE_FORMAT_UNSELECTED"


def test_new_format_and_processing_drift_require_review():
    policy = accepted_policy()
    added = capabilities(extra_document=(".txt",))
    changed = capabilities(dataset_revision="e" * 64)
    assert resolve_file_processing(item("new.txt"), policy, added).reason == "SOURCE_FORMAT_REVIEW_REQUIRED"
    assert resolve_file_processing(item("guide.pdf"), policy, added).reason == "SOURCE_PROCESSING_CHANGED"
    assert resolve_file_processing(item("budget.xlsx"), policy, changed).reason == "SOURCE_PROCESSING_CHANGED"
    with pytest.raises(JobConflict, match="Processing settings changed"):
        accept_folder_processing_policy(
            FolderProcessingPolicyInput(
                kind="by_file_type",
                routing_revision=policy.routing_revision,
                included_formats=[".pdf"],
            ),
            changed,
        )


@pytest.mark.parametrize(
    "mime,extension,mode,export_subtype",
    [
        ("application/vnd.google-apps.document", ".docx", "document", "wordprocessingml.document"),
        ("application/vnd.google-apps.presentation", ".pptx", "document", "presentationml.presentation"),
        ("application/vnd.google-apps.spreadsheet", ".xlsx", "dataset", "spreadsheetml.sheet"),
    ],
)
def test_google_native_export_is_one_fixed_representation(mime, extension, mode, export_subtype):
    current = capabilities()
    policy = accepted_policy(current, included=[extension])
    result = resolve_file_processing(item("Quarterly", mime=mime), policy, current)
    assert (result.filename, result.format, result.mode, result.export_mime, result.reason) == (
        "Quarterly" + extension,
        extension,
        mode,
        f"application/vnd.openxmlformats-officedocument.{export_subtype}",
        None,
    )


@pytest.mark.parametrize("provider", ["sharepoint", "onedrive"])
def test_binary_from_graph_is_routed_by_filename_without_requesting_a_drive_export(provider):
    current = capabilities()
    remote = replace(
        item("Budget.xlsx", mime="application/vnd.google-apps.spreadsheet"),
        scope=SourceScope(Account(provider, "subject", "tenant"), "drive"),
    )
    result = resolve_file_processing(remote, accepted_policy(current), current)
    assert (result.filename, result.mode, result.export_mime, result.reason) == (
        "Budget.xlsx",
        "dataset",
        None,
        None,
    )


def test_unknown_native_mime_never_uses_filename_and_kind_change_never_intakes():
    current, policy = capabilities(), accepted_policy()
    unknown = resolve_file_processing(
        item("drawing.pdf", mime="application/vnd.google-apps.drawing"), policy, current
    )
    changed = resolve_file_processing(item("budget.xlsx"), policy, current, published_mode="document")
    assert unknown.reason == "SOURCE_FORMAT_UNSUPPORTED" and unknown.mode is None
    assert changed.reason == "SOURCE_PROCESSING_KIND_CHANGED" and changed.mode is None


def test_acceptance_digest_changes_with_selection_and_rejects_forged_membership():
    current = capabilities()
    one = accepted_policy(current, included=[".pdf"])
    both = accepted_policy(current)
    assert one.processing_revision != both.processing_revision
    assert one.available_formats == both.available_formats
    data = both.model_dump(mode="json")
    data["routes"][0]["format"] = ".exe"
    data["processing_revision"] = folder_processing_digest(data)
    with pytest.raises(ValidationError, match="exactly match"):
        AcceptedFolderProcessingPolicy.model_validate(data)


@pytest.mark.parametrize(
    "field,value",
    [
        ("available_formats", [".xlsx", ".pdf"]),
        ("processor_revisions", {"document": "b" * 64, "dataset": "e" * 64}),
        ("exports", []),
        ("processing_revision", "f" * 64),
    ],
)
def test_normalized_policy_rejects_inconsistent_or_unverified_derived_values(field, value):
    data = accepted_policy().model_dump(mode="json")
    data[field] = value
    with pytest.raises(ValidationError):
        AcceptedFolderProcessingPolicy.model_validate(data)


def test_rehashed_forged_route_is_not_admitted_by_the_current_registry():
    data = accepted_policy().model_dump(mode="json")
    data["routes"][1]["mode"] = "document"
    data["routes"][1]["processor_revision"] = "b" * 64
    data["processor_revisions"] = {"document": "b" * 64}
    data["processing_revision"] = folder_processing_digest(data)
    forged = AcceptedFolderProcessingPolicy.model_validate(data)
    result = resolve_file_processing(item("budget.xlsx"), forged, capabilities())
    assert result.mode is None and result.reason == "SOURCE_PROCESSING_CHANGED"


def test_routing_revision_does_not_depend_on_registry_order_or_add_duplicate_routes():
    records = [
        UploadFormat(mode="document", extensions=[".txt", ".pdf"], available=True),
        UploadFormat(mode="dataset", extensions=[".csv"], available=True),
    ]
    processing = list(capabilities(extra_document=(".txt",)).processing)
    forward = build_folder_processing_capabilities(records, processing)
    reverse = build_folder_processing_capabilities(list(reversed(records)), list(reversed(processing)))
    assert forward.routing_revision == reverse.routing_revision
    assert [route.format for route in forward.routes] == [".csv", ".pdf", ".txt"]


def test_installed_registry_and_native_settings_produce_bounded_mixed_routes():
    from flycanon.config import CanonSettings
    from flyquery.config import FlyquerySettings

    from koinon.integrations.content_sources.processing_presentation import processing_summary
    from koinon.knowledge.bulk.settings import BulkSettings
    from koinon.knowledge.bulk.upload_formats import upload_formats

    formats = upload_formats()
    settings = BulkSettings()
    processing = [
        processing_summary(
            mode,
            native,
            settings,
            settings.max_file_bytes,
            [
                extension
                for record in formats
                if record.mode == mode and record.available
                for extension in record.extensions
            ],
        )
        for mode, native in (("document", CanonSettings()), ("dataset", FlyquerySettings()))
    ]
    current = build_folder_processing_capabilities(formats, processing)
    routes = {route.format: route for route in current.routes}
    assert 2 <= len(routes) <= 100
    assert routes[".pdf"].mode == "document"
    assert routes[".csv"].mode == "dataset"
    policy = accepted_policy(current, included=[".csv", ".pdf"])
    assert resolve_file_processing(item("ledger.csv"), policy, current).mode == "dataset"
    assert resolve_file_processing(item("guide.pdf"), policy, current).mode == "document"


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"kind": "folder"}, "SOURCE_FORMAT_UNSUPPORTED"),
        ({"kind": "shortcut"}, "SOURCE_FORMAT_UNSUPPORTED"),
        ({"version": None}, "SOURCE_FORMAT_UNSUPPORTED"),
        ({"can_download": False}, "SOURCE_DOWNLOAD_DENIED"),
    ],
)
def test_non_file_or_unreadable_observations_have_no_processing_route(change, reason):
    result = resolve_file_processing(item("guide.pdf", **change), accepted_policy(), capabilities())
    assert result.mode is None and result.reason == reason
