# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Changing a paused legacy folder is an explicit review, apply, and resume."""

from dataclasses import replace
from uuid import uuid4

import psycopg
import pytest
from test_connection_lifecycle import lifecycle as lifecycle
from test_file_processing import accepted_policy
from test_mapping_policies_postgres import accept, prepare, review_request
from test_mapping_policies_postgres import policies as policies
from test_mapping_policy_service import empty_listing as empty_listing
from test_mapping_review import review as review
from test_source_concurrency_postgres import source_sessions as source_sessions
from test_source_migration_postgres import load
from test_source_migration_postgres import source_database as source_database

from koinon.integrations.content_sources.mapping_entities import SourceMapping
from koinon.integrations.content_sources.mapping_policies import SourcePolicyRepository
from koinon.integrations.content_sources.mapping_v2_dtos import (
    AcceptedFolderMappingPolicy,
    FolderPolicyReviewInput,
)
from koinon.integrations.content_sources.sync_controls import SourceControlRepository
from koinon.integrations.content_sources.sync_dtos import SourceControlInput, SourcePolicyApplyInput
from koinon.integrations.content_sources.sync_entities import SourceMappingPolicy, SourceSyncState

pytestmark = pytest.mark.integration


async def test_empty_paused_folder_accepts_review_without_starting_or_erasing_old_policy(
    policies, source_sessions, source_database
):
    sessions, capture = policies
    _, uri = source_sessions
    _, role, _ = source_database
    grant = load("deploy/provision_roles.py").grant_folder_adoption_api
    with psycopg.connect(uri) as db:
        grant(db, role)
    runtime = sessions.kw["bind"].url.set(drivername="postgresql")
    with psycopg.connect(runtime.render_as_string(hide_password=False)) as db:
        assert db.execute("SELECT session_user, current_user").fetchone() == (role, role)
        grant(db, role, check=True)
        forbidden = db.execute(
            """
            SELECT has_any_column_privilege(%s,'koinon_adoption.verifications','INSERT'),
                   has_function_privilege(%s,
                       'koinon_adoption.admit(text,text,text,text,text,integer)','EXECUTE')
            """,
            (role, role),
        ).fetchone()
        assert forbidden == (False, False)

    old = review_request()
    first = await prepare(policies, old)
    await accept(policies, first)
    async with sessions.begin() as session:
        await SourceControlRepository(session=session).apply(
            "retained",
            "issuer|alice",
            first.mapping_id,
            "pause",
            SourceControlInput(expected_revision=1, operation_id=str(uuid4())),
        )

    base = old.model_dump(exclude={"operation_id", "validation_id", "mode", "formats", "schema_version"})
    processing = accepted_policy()
    selected = AcceptedFolderMappingPolicy.model_validate(
        {**base, "schema_version": 2, "source_kind": "folder", "processing_policy": processing}
    )
    capture = replace(capture, processing_revision=processing.processing_revision)
    request = FolderPolicyReviewInput.model_validate(
        {
            **base,
            "schema_version": 2,
            "source_kind": "folder",
            "operation_id": str(uuid4()),
            "processing_policy": processing.model_dump(
                include={"kind", "included_formats", "routing_revision"}
            ),
        }
    )
    async with sessions.begin() as session:
        review = await SourcePolicyRepository(session=session).review(
            "retained",
            "issuer|alice",
            request,
            "d" * 64,
            capture,
            selected=selected,
            mapping_id=first.mapping_id,
            expected_revision=1,
            api_version=2,
            upgrade_limit=100,
        )
        saved = await session.get(SourceMappingPolicy, review.policy_id)
        assert saved.policy_json["adoption_review"]["retained_count"] == 0
        assert saved.policy_json["adoption_review"]["baseline"]["policy_id"] == first.policy_id

    apply = SourcePolicyApplyInput(
        operation_id=str(uuid4()),
        expected_revision=review.result_policy_revision,
        review_id=review.policy_id,
        review_digest=review.review_digest,
    )
    async with sessions.begin() as session:
        result = await SourcePolicyRepository(session=session).apply(
            "retained",
            "issuer|alice",
            first.mapping_id,
            apply,
            "d" * 64,
            capture,
            api_version=2,
            upgrade_limit=100,
        )
        assert result.disposition == "accepted"
    async with sessions.begin() as session:
        mapping = await session.get(SourceMapping, first.mapping_id)
        state = await session.get(SourceSyncState, first.mapping_id)
        assert (mapping.schema_version, mapping.status, mapping.revision) == (2, "paused", 2)
        assert (
            state.accepted_policy_id == review.policy_id and not state.enabled and state.next_run_at is None
        )
        original = await session.get(SourceMappingPolicy, first.policy_id)
        assert original.accepted_at and original.schema_version == 1


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("resume_during_review", [False, True])
async def test_folder_upgrade_service_requires_fresh_pause_and_explicit_resume(
    empty_listing, resume_during_review
):
    from folder_execution_fixture import ReviewedFolderWorker

    from koinon.integrations.content_sources.mapping_policies import SourcePolicies
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.mapping_v2_dtos import current_folder_processing
    from koinon.integrations.content_sources.mapping_v2_service import FolderMappings, FolderPolicies
    from koinon.integrations.content_sources.processing_presentation import SourceProcessing
    from koinon.integrations.content_sources.sync_dtos import SourcePolicyReviewInput
    from koinon.jobs.errors import JobConflict

    context = empty_listing.context
    legacy = context.get_bean(SourcePolicies)
    controls = context.get_bean(SourceMappings)
    folder = context.get_bean(FolderPolicies)
    folder_controls = context.get_bean(FolderMappings)
    caller = ("issuer|alice", "tenant")
    browser = "browser-a"
    current = current_folder_processing(context.get_bean(SourceProcessing))
    worker = ReviewedFolderWorker(current)
    folder.execution_readiness = folder_controls.execution_readiness = worker

    def apply_for(reviewed):
        return SourcePolicyApplyInput(
            operation_id=str(uuid4()),
            expected_revision=reviewed.result_policy_revision,
            review_id=reviewed.policy_id,
            review_digest=reviewed.review_digest,
        )

    def command(expected):
        return SourceControlInput(operation_id=str(uuid4()), expected_revision=expected)

    initial = await legacy.review(
        *caller,
        browser,
        SourcePolicyReviewInput(**empty_listing.request.model_dump(), operation_id=str(uuid4())),
    )
    await legacy.apply(*caller, browser, initial.mapping_id, apply_for(initial))
    proposal = FolderPolicyReviewInput(
        **empty_listing.request.model_dump(exclude={"mode", "formats", "schema_version"}),
        schema_version=2,
        source_kind="folder",
        operation_id=str(uuid4()),
        processing_policy={
            "kind": "by_file_type",
            "routing_revision": current.routing_revision,
            "included_formats": [".pdf", ".xlsx"],
        },
    )
    with pytest.raises(JobConflict) as active:
        await folder.review(*caller, browser, proposal, mapping_id=initial.mapping_id, expected_revision=1)
    assert active.value.code == "SOURCE_POLICY_UPGRADE_REQUIRED"
    paused = await controls.execute(*caller, initial.mapping_id, "pause", command(1))
    checked = await folder.review(
        *caller, browser, proposal, mapping_id=initial.mapping_id, expected_revision=1
    )
    assert (await folder.items(*caller, checked.policy_id, browser_session=browser)).can_apply
    if resume_during_review:
        resumed = await controls.execute(
            *caller, initial.mapping_id, "resume", command(paused.control_revision)
        )
        await controls.execute(*caller, initial.mapping_id, "pause", command(resumed.control_revision))
        with pytest.raises(JobConflict) as changed:
            await folder.items(*caller, checked.policy_id, browser_session=browser)
        assert changed.value.code == "SOURCE_REVIEW_CHANGED"
        with pytest.raises(JobConflict) as stale:
            await folder.apply(*caller, browser, initial.mapping_id, apply_for(checked))
        assert stale.value.code == "SOURCE_PUBLICATION_REVIEW_REQUIRED"
        details = await controls.get(*caller, initial.mapping_id)
        assert details.status == "paused" and details.revision == 1
        return
    applied = await folder.apply(*caller, browser, initial.mapping_id, apply_for(checked))
    assert applied.disposition == "accepted"
    details = await folder_controls.get(*caller, initial.mapping_id)
    assert details.status == "paused" and details.can_resume and not details.can_sync
    resumed = await folder_controls.execute(
        *caller, initial.mapping_id, "resume", command(details.control_revision)
    )
    assert resumed.disposition == "active" and resumed.run_id is None
