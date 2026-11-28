# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Folder API policies cannot borrow legacy one-mode or file-root semantics."""

import pytest
from pyfly.kernel import ConflictException
from test_connection_lifecycle import lifecycle as lifecycle
from test_file_processing import accepted_policy, capabilities, item
from test_mapping_policy_service import empty_listing as empty_listing
from test_mapping_review import review as review
from test_mapping_v2_dtos import proposal
from test_source_migration_postgres import source_database as source_database
from test_sync_scheduler_service import scheduled_service as scheduled_service

from koinon.integrations.content_sources.mapping_preview import import_choice
from koinon.integrations.content_sources.mapping_v2_dtos import AcceptedFolderMappingPolicy
from koinon.integrations.content_sources.mapping_validation import effective_selection


def folder_policy():
    return AcceptedFolderMappingPolicy.model_validate(
        proposal(processing_policy=accepted_policy().model_dump(mode="json"))
    )


def test_folder_policy_rejects_a_current_file_root_instead_of_coercing_recursion():
    with pytest.raises(ConflictException) as error:
        effective_selection(folder_policy(), "file")
    assert error.value.code == "SOURCE_INVALID_SELECTION"


def test_preview_uses_the_same_per_file_route_as_execution():
    policy = folder_policy()
    document = import_choice(item("Guide.pdf"), policy, capabilities())
    dataset = import_choice(item("Budget.xlsx"), policy, capabilities())
    assert (document.mode, document.format, document.reason) == ("document", ".pdf", None)
    assert (dataset.mode, dataset.format, dataset.reason) == ("dataset", ".xlsx", None)
    assert document.processor_revision != dataset.processor_revision


def test_accepted_policy_parser_preserves_derived_routes_and_rejects_unaccepted_proposals():
    from pydantic import ValidationError

    from koinon.integrations.content_sources import mapping_v2_dtos as contracts

    assert callable(getattr(contracts, "parse_mapping_policy", None))
    parsed = contracts.parse_mapping_policy(folder_policy().model_dump(mode="json"))
    assert parsed.processing_policy.routes[1].mode == "dataset"
    with pytest.raises(ValidationError):
        contracts.parse_mapping_policy(proposal())


def test_legacy_known_id_remains_usable_but_v1_rejects_folder_without_labels():
    from types import SimpleNamespace

    from koinon.integrations.content_sources.mapping_service import SourceMappings

    service = SourceMappings(None, None, None, None, None, None)
    assert callable(getattr(service, "_check_api_schema", None))
    service._check_api_schema(SimpleNamespace(schema_version=1))
    with pytest.raises(ConflictException) as error:
        service._check_api_schema(SimpleNamespace(schema_version=2, name="Protected folder"))
    assert error.value.code == "SOURCE_API_VERSION_REQUIRED"
    assert "Protected folder" not in str(error.value)


async def test_v1_population_guard_precedes_cursor_decoding_and_page_hydration():
    from contextlib import asynccontextmanager

    import koinon.integrations.content_sources.mapping_service as services
    from koinon.integrations.content_sources.mapping_service import SourceMappings

    class Connections:
        async def _authorize(self, actor, tenant):
            assert (actor, tenant) == ("owner", "tenant")

    class Mappings:
        async def has_folder_policy(self, tenant, actor):
            return (tenant, actor) == ("tenant", "owner")

    @asynccontextmanager
    async def authority(**kwargs):
        yield

    # Only the transaction boundary is replaced; no page or presentation can be read.
    original = services.primary_authority
    services.primary_authority = authority
    try:
        service = SourceMappings(None, Connections(), None, Mappings(), None, None)
        with pytest.raises(ConflictException) as error:
            await service.list("owner", "tenant", cursor="malformed")
        assert error.value.code == "SOURCE_API_VERSION_REQUIRED"
    finally:
        services.primary_authority = original


def test_v2_review_and_validation_keep_folder_contract_and_operation_identity():
    from uuid import uuid4

    from pydantic import ValidationError

    from koinon.integrations.content_sources import mapping_v2_dtos as contracts

    assert hasattr(contracts, "FolderPolicyReviewInput")
    operation = str(uuid4())
    review = contracts.FolderPolicyReviewInput.model_validate({**proposal(), "operation_id": operation})
    assert review.operation_id == operation
    validation = contracts.FolderMappingValidationInput.model_validate(
        {**proposal(), "operation_id": operation}
    )
    assert validation.selection().processing_policy.included_formats == [".pdf", ".xlsx"]
    with pytest.raises(ValidationError):
        contracts.FolderMappingValidationInput.model_validate(
            {**proposal(), "operation_id": operation, "mapping_id": "existing"}
        )


def test_server_normalization_binds_routes_and_requires_current_processing(monkeypatch):
    from types import SimpleNamespace

    from koinon.integrations.content_sources import mapping_v2_dtos as contracts
    from koinon.integrations.content_sources.mapping_v2_dtos import FolderMappingReviewInput
    from koinon.jobs.errors import JobConflict

    assert callable(getattr(contracts, "normalize_mapping_policy", None))
    current = capabilities()
    monkeypatch.setattr(contracts, "current_folder_processing", lambda processing: current)
    request = FolderMappingReviewInput.model_validate(
        proposal(
            processing_policy={
                "kind": "by_file_type",
                "routing_revision": current.routing_revision,
                "included_formats": [".pdf", ".xlsx"],
            }
        )
    )
    selected = contracts.normalize_mapping_policy(request, SimpleNamespace())
    assert selected.processing_policy.routes[0].mode == "document"
    assert selected.processing_policy.routes[1].mode == "dataset"
    assert selected.processing_policy.processing_revision == accepted_policy().processing_revision
    monkeypatch.setattr(
        contracts, "current_folder_processing", lambda processing: capabilities(dataset_revision="e" * 64)
    )
    with pytest.raises(JobConflict) as error:
        contracts.require_mapping_processing(
            selected, SimpleNamespace(), selected.processing_policy.processing_revision
        )
    assert error.value.code == "SOURCE_PROCESSING_CHANGED"


def test_page_tokens_cannot_cross_api_families_or_owners():
    import base64
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace
    from uuid import uuid4

    from koinon.integrations.content_sources.credentials import SourceCredentialVault
    from koinon.integrations.content_sources.errors import SourceError
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.mapping_v2_service import FolderMappings
    from koinon.integrations.content_sources.mapping_validation import ValidationTokens
    from koinon.integrations.content_sources.settings import ContentSourceSettings

    vault = SourceCredentialVault(
        ContentSourceSettings(master_key=base64.b64encode(bytes(range(32))).decode())
    )
    connection = SimpleNamespace(vault=vault)
    legacy = SourceMappings(None, connection, None, None, None, None)
    folder = FolderMappings(None, connection, None, None, None, None)
    for issuer, reader in ((legacy, folder), (folder, legacy)):
        token = issuer._next("owner", "tenant", "mappings", "after")
        assert issuer._page("owner", "tenant", "mappings", token, 25) == "after"
        with pytest.raises(SourceError, match="invalid_cursor"):
            reader._page("owner", "tenant", "mappings", token, 25)
        with pytest.raises(SourceError, match="invalid_cursor"):
            issuer._page("another", "tenant", "mappings", token, 25)
    row = SimpleNamespace(
        tenant_id="tenant",
        owner="owner",
        id=uuid4(),
        session_hash="s" * 64,
        request_sha256="r" * 64,
        revision=1,
        expires_at=datetime.now(UTC) + timedelta(minutes=1),
    )
    legacy_tokens, folder_tokens = ValidationTokens(vault), ValidationTokens(vault, 2)
    token = folder_tokens.issue(row, "continue")
    assert folder_tokens.read(row, token, "continue", datetime.now(UTC))["revision"] == 1
    with pytest.raises(SourceError, match="invalid_cursor"):
        legacy_tokens.read(row, token, "continue", datetime.now(UTC))


def test_folder_validation_family_survives_payload_cleanup():
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from koinon.integrations.content_sources.errors import SourceError
    from koinon.integrations.content_sources.mapping_v2_service import FolderMappingValidations
    from koinon.integrations.content_sources.mapping_validation import SourceMappingValidations, digest

    legacy = object.__new__(SourceMappingValidations)
    folder = object.__new__(FolderMappingValidations)
    row = SimpleNamespace(
        owner="owner",
        tenant_id="tenant",
        api_version=2,
        session_hash=digest("session"),
        request_ciphertext=None,
        expires_at=datetime.now(UTC) + timedelta(minutes=1),
    )
    folder._bound(row, "owner", "tenant", "session")
    with pytest.raises(SourceError, match="access_denied"):
        legacy._bound(row, "owner", "tenant", "session")


def test_control_digest_binds_api_family_without_changing_legacy_digest():
    import hashlib
    import json

    from koinon.integrations.content_sources.sync_controls import control_digest
    from koinon.integrations.content_sources.sync_dtos import SourceControlInput

    request = SourceControlInput(operation_id="00000000-0000-4000-8000-000000000001", expected_revision=1)
    original = hashlib.sha256(
        json.dumps(
            ["mapping", "pause", request.model_dump(mode="json"), None],
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()
    assert control_digest("mapping", "pause", request, None) == original
    assert control_digest("mapping", "pause", request, None, api_version=2) != original


def test_folder_receipt_keeps_its_wire_discriminant_under_the_installed_http_serializer():
    from datetime import UTC, datetime
    from uuid import uuid4

    from pyfly.web.json import PyFlyJsonSerializer

    from koinon.integrations.content_sources.mapping_v2_dtos import FolderPolicyOperationOutput

    receipt = FolderPolicyOperationOutput(
        receipt_id=str(uuid4()),
        operation_id=str(uuid4()),
        action="review",
        mapping_id="mapping",
        policy_id="policy",
        expected_policy_revision=None,
        result_policy_revision=1,
        review_digest="a" * 64,
        review_expires_at=datetime.now(UTC),
        disposition="reviewed",
    )
    encoded = PyFlyJsonSerializer().to_response_data(receipt)
    assert encoded["schema"] == "koinon.source-policy-operation.v2"
    assert "schema_name" not in encoded
    assert encoded == receipt.model_dump(mode="json", by_alias=True)
    assert encoded == receipt.model_dump(mode="json", by_alias=False)


async def test_legacy_validation_fixture_replays_before_flush_without_crossing_api_families():
    from sqlalchemy.ext.asyncio import AsyncSession
    from test_validation_postgres import header

    from koinon.integrations.content_sources.mapping_validation_repository import (
        SourceMappingValidationRepository,
    )
    from koinon.jobs.errors import JobConflict

    stored = header(api_version=1)

    class ExistingValidation(SourceMappingValidationRepository):
        async def tenant_lock(self, tenant):
            assert tenant == stored.tenant_id

        async def operation(self, tenant, actor, operation):
            assert (tenant, actor, operation) == (
                stored.tenant_id,
                stored.owner,
                stored.operation_id,
            )
            return stored

    # No SQL is issued: only the existing-row boundary is replaced so the actual
    # repository replay comparison runs on transient mapped entities.
    records = ExistingValidation(session=AsyncSession())
    replay = header()
    replay.operation_id = stored.operation_id
    result = await records.admit(replay)
    assert result.id == stored.id
    assert result.expires_at == stored.expires_at
    foreign = header(api_version=2)
    foreign.operation_id = stored.operation_id
    with pytest.raises(JobConflict) as error:
        await records.admit(foreign)
    assert error.value.code == "IDEMPOTENCY_CONFLICT"


def test_preview_rejects_replacing_a_document_with_a_dataset():
    from koinon.integrations.content_sources import mapping_preview

    assert callable(getattr(mapping_preview, "preserve_native_kind", None))
    proposed = {
        "resolved_mode": "dataset",
        "processing_revision": "a" * 64,
        "collision": "none",
        "reason": None,
    }
    mapping_preview.preserve_native_kind(proposed, "canon")
    assert proposed == {
        "resolved_mode": None,
        "processing_revision": None,
        "collision": "local_edit",
        "reason": "SOURCE_PROCESSING_KIND_CHANGED",
    }


@pytest.fixture
def folder_source(review, monkeypatch):
    from contextlib import asynccontextmanager

    from koinon.integrations.content_sources.dtos import ChangePage, Cursor, ItemPage, RemoteItem

    original = review.service.browser.source

    @asynccontextmanager
    async def source(scope, tokens):
        async with original(scope, tokens) as adapter:
            get = adapter.get_item

            async def current(identifier):
                if identifier in {"guide", "forecast"}:
                    return RemoteItem(
                        scope,
                        identifier,
                        "Guide.pdf" if identifier == "guide" else "Forecast.xlsx",
                        "file",
                        "v1",
                        7,
                        "application/octet-stream",
                        ("other",),
                        True,
                    )
                return await get(identifier)

            async def children(folder, cursor=None):
                return ItemPage(
                    (await current("guide"), await current("forecast")) if folder == "other" else (), None
                )

            async def start_cursor():
                return Cursor(scope, "changes", "initial")

            async def changes(cursor):
                assert cursor.scope == scope
                return ChangePage((), None, Cursor(scope, "changes", "terminal"))

            adapter.get_item, adapter.children, adapter.check_access = current, children, current
            adapter.start_cursor, adapter.changes = start_cursor, changes
            yield adapter

    monkeypatch.setattr(review.service.browser, "source", source)
    return review


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_postgres_mixed_review_retains_exact_routes_and_legacy_receipts(folder_source):
    from uuid import uuid4

    from pyfly.kernel import ServiceUnavailableException
    from sqlalchemy import select

    from koinon.integrations.content_sources.errors import SourceError
    from koinon.integrations.content_sources.mapping_entities import SourceMapping
    from koinon.integrations.content_sources.mapping_policies import SourcePolicies
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.mapping_v2_dtos import (
        FolderPolicyReviewInput,
        current_folder_processing,
    )
    from koinon.integrations.content_sources.mapping_v2_service import FolderMappings, FolderPolicies
    from koinon.integrations.content_sources.processing_presentation import SourceProcessing
    from koinon.integrations.content_sources.sync_dtos import SourcePolicyApplyInput, SourcePolicyReviewInput
    from koinon.integrations.content_sources.sync_entities import SourceMappingPolicy, SourcePolicyOperation
    from koinon.security.authority import primary_authority

    context = folder_source.context
    legacy_policies, legacy_mappings = context.get_bean(SourcePolicies), context.get_bean(SourceMappings)
    policies, mappings = context.get_bean(FolderPolicies), context.get_bean(FolderMappings)
    old = await legacy_policies.review(
        "issuer|alice",
        "tenant",
        "browser-a",
        SourcePolicyReviewInput(
            **folder_source.request.model_dump(),
            operation_id=str(uuid4()),
        ),
    )
    current = current_folder_processing(context.get_bean(SourceProcessing))
    request = FolderPolicyReviewInput(
        **folder_source.request.model_dump(exclude={"mode", "formats", "root_id", "schema_version"}),
        schema_version=2,
        source_kind="folder",
        root_id="other",
        operation_id=str(uuid4()),
        processing_policy={
            "kind": "by_file_type",
            "routing_revision": current.routing_revision,
            "included_formats": [".pdf", ".xlsx"],
        },
    )
    reviewed = await policies.review("issuer|alice", "tenant", "browser-a", request)
    assert reviewed.model_dump(mode="json")["schema"] == "koinon.source-policy-operation.v2"
    async with primary_authority():
        session = policies.records._require_session()
        mapping = await session.get(SourceMapping, reviewed.mapping_id)
        policy = await session.get(SourceMappingPolicy, reviewed.policy_id)
        operation = await session.scalar(
            select(SourcePolicyOperation).where(
                SourcePolicyOperation.operation_id == request.operation_id,
            )
        )
        assert (mapping.schema_version, policy.schema_version, policy.api_version, operation.api_version) == (
            2,
            2,
            2,
            2,
        )
        assert policy.policy_json["request"] == mapping.request_json
        assert (
            policy.policy_json["processing_revision"]
            == mapping.request_json["processing_policy"]["processing_revision"]
        )
        assert mapping.status == "reviewed"
    page = await policies.items("issuer|alice", "tenant", reviewed.policy_id, browser_session="browser-a")
    assert {(value.name, value.resolved_mode) for value in page.items} == {
        ("Guide.pdf", "document"),
        ("Forecast.xlsx", "dataset"),
    }
    assert page.can_apply is False
    assert page.processing_unavailable_reason == "unavailable"
    with pytest.raises(ServiceUnavailableException) as unavailable:
        await policies.apply(
            "issuer|alice",
            "tenant",
            "browser-a",
            reviewed.mapping_id,
            SourcePolicyApplyInput(
                operation_id=str(uuid4()),
                expected_revision=1,
                review_id=reviewed.policy_id,
                review_digest=reviewed.review_digest,
            ),
        )
    assert unavailable.value.code == "SOURCE_PROCESSING_UNAVAILABLE"
    with pytest.raises(ConflictException) as version:
        await legacy_mappings.list("issuer|alice", "tenant", limit=1, cursor="malformed")
    assert version.value.code == "SOURCE_API_VERSION_REQUIRED"
    with pytest.raises(ConflictException) as version:
        await legacy_mappings.get("issuer|alice", "tenant", reviewed.mapping_id)
    assert version.value.code == "SOURCE_API_VERSION_REQUIRED"
    assert (await mappings.get("issuer|alice", "tenant", reviewed.mapping_id)).schema_version == 2
    assert (await legacy_mappings.get("issuer|alice", "tenant", old.mapping_id)).id == old.mapping_id
    receipt = await legacy_mappings.operation(
        "issuer|alice", "tenant", old.mapping_id, old.operation_id, "review"
    )
    assert receipt.receipt.model_dump(mode="json", by_alias=True) == old.model_dump(
        mode="json", by_alias=True
    )
    with pytest.raises(SourceError, match="access_denied"):
        await mappings.operation("issuer|alice", "tenant", old.mapping_id, old.operation_id, "review")
    values = await mappings.list("issuer|alice", "tenant")
    assert {value["schema_version"] for value in values["items"]} == {1, 2}


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize(
    ("changed_fields", "receipt_family", "code"),
    [
        ({"schema_version": 2}, 1, "SOURCE_SCHEDULE_CLAIM_CHANGED"),
        ({"owner": "issuer|other"}, 1, "SOURCE_SCHEDULE_CLAIM_CHANGED"),
        ({"tenant": "another"}, 1, "SOURCE_SCHEDULE_CLAIM_CHANGED"),
        ({"revision": 900}, 1, "SOURCE_SCHEDULE_CLAIM_CHANGED"),
        ({}, 2, "IDEMPOTENCY_CONFLICT"),
    ],
)
async def test_scheduled_receipt_replay_checks_family_before_provider_io(
    scheduled_service, changed_fields, receipt_family, code
):
    from dataclasses import replace

    from koinon.integrations.content_sources.sync_controls import control_digest
    from koinon.integrations.content_sources.sync_dtos import SourceControlInput, SourceControlOutput
    from koinon.integrations.content_sources.sync_entities import SourceControlOperation
    from koinon.jobs.errors import JobConflict
    from koinon.security.authority import primary_authority

    review, policies, scheduler, _ = scheduled_service
    (claim,) = await scheduler.claim_due()
    request = SourceControlInput(operation_id=claim.operation_id, expected_revision=claim.revision)
    result = SourceControlOutput(
        operation_id=claim.operation_id,
        receipt_id="receipt",
        action="sync",
        control_revision=claim.revision + 1,
        disposition="queued",
    )
    async with primary_authority(read_only=False):
        policies.records._require_session().add(
            SourceControlOperation(
                id=result.receipt_id,
                tenant_id=claim.tenant,
                owner=claim.owner,
                operation_id=claim.operation_id,
                mapping_id=claim.mapping,
                action="sync",
                expected_revision=claim.revision,
                result_revision=result.control_revision,
                api_version=receipt_family,
                payload_sha256=control_digest(claim.mapping, "sync", request, None, claim.occurrence),
                result_json=result.model_dump(mode="json"),
            )
        )
    calls = len(review.state.calls)
    with pytest.raises(JobConflict) as rejected:
        await scheduler.mappings.execute(
            claim.owner,
            claim.tenant,
            claim.mapping,
            "sync",
            request,
            _occurrence=claim.occurrence,
            _claim=replace(claim, **changed_fields),
        )
    assert rejected.value.code == code
    assert len(review.state.calls) == calls


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_new_folder_requires_the_same_worker_at_commit_and_replays_after_outage(folder_source):
    from uuid import uuid4

    from folder_execution_fixture import ReviewedFolderWorker
    from pyfly.kernel import ServiceUnavailableException

    from koinon.integrations.content_sources.mapping_v2_dtos import (
        FolderPolicyReviewInput,
        current_folder_processing,
    )
    from koinon.integrations.content_sources.mapping_v2_service import FolderMappings, FolderPolicies
    from koinon.integrations.content_sources.processing_presentation import SourceProcessing
    from koinon.integrations.content_sources.sync_dtos import SourceControlInput, SourcePolicyApplyInput

    context = folder_source.context
    current = current_folder_processing(context.get_bean(SourceProcessing))
    policies, mappings = context.get_bean(FolderPolicies), context.get_bean(FolderMappings)
    owner, tenant, browser = "issuer|alice", "tenant", "browser-a"
    reviewed = await policies.review(
        owner,
        tenant,
        browser,
        FolderPolicyReviewInput(
            **folder_source.request.model_dump(exclude={"mode", "formats", "root_id", "schema_version"}),
            schema_version=2,
            source_kind="folder",
            root_id="other",
            operation_id=str(uuid4()),
            processing_policy={
                "kind": "by_file_type",
                "routing_revision": current.routing_revision,
                "included_formats": [".pdf", ".xlsx"],
            },
        ),
    )
    apply = SourcePolicyApplyInput(
        review_id=reviewed.policy_id,
        review_digest=reviewed.review_digest,
        expected_revision=reviewed.result_policy_revision,
        operation_id=str(uuid4()),
    )

    class ReplacedObservation(ReviewedFolderWorker):
        async def hold(self, requirements, observation_id):
            self.observation_id = str(uuid4())
            return await super().hold(requirements, observation_id)

    policies.execution_readiness = ReplacedObservation(current)
    with pytest.raises(ServiceUnavailableException) as changed:
        await policies.apply(owner, tenant, browser, reviewed.mapping_id, apply)
    assert changed.value.code == "SOURCE_PROCESSING_UNAVAILABLE"
    details = await mappings.get(owner, tenant, reviewed.mapping_id)
    assert details.control_revision is None

    worker = ReviewedFolderWorker(current)
    policies.execution_readiness = mappings.execution_readiness = worker
    page = await policies.items(owner, tenant, reviewed.policy_id, browser_session=browser)
    assert page.can_apply
    applied = await policies.apply(owner, tenant, browser, reviewed.mapping_id, apply)
    details = await mappings.get(owner, tenant, reviewed.mapping_id)
    assert details.can_sync and not details.can_resume
    start = SourceControlInput(operation_id=str(uuid4()), expected_revision=details.control_revision)
    run = await mappings.execute(owner, tenant, reviewed.mapping_id, "sync", start)
    worker.running = False
    assert await policies.apply(owner, tenant, browser, reviewed.mapping_id, apply) == applied
    assert await mappings.execute(owner, tenant, reviewed.mapping_id, "sync", start) == run
    with pytest.raises(ServiceUnavailableException) as unavailable:
        await mappings.execute(
            owner,
            tenant,
            reviewed.mapping_id,
            "sync",
            start.model_copy(update={"operation_id": str(uuid4())}),
        )
    assert unavailable.value.code == "SOURCE_PROCESSING_UNAVAILABLE"
