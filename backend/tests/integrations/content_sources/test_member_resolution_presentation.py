# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Reviewed synchronization choices survive reload without retained source names."""

from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from pyfly.kernel import PyFlyException
from pyfly.security.context import SecurityContext
from pyfly.session.session import HttpSession
from pyfly.web.adapters.starlette.app import create_app
from pyfly.web.adapters.starlette.errors import global_exception_handler
from starlette.middleware.base import BaseHTTPMiddleware
from test_connection_lifecycle import lifecycle as lifecycle
from test_mapping_policy_service import empty_listing as empty_listing
from test_mapping_review import review as review
from test_source_migration_postgres import source_database as source_database

from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.mapping_policies import SourcePolicies
from koinon.integrations.content_sources.sync_dtos import SourcePolicyReviewInput

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("schedule", [{"kind": "manual"}, {"kind": "interval", "seconds": 3600}])
async def test_review_page_restores_normalized_policy_and_next_occurrence(empty_listing, schedule):
    value = empty_listing
    policies = value.context.get_bean(SourcePolicies)
    request = SourcePolicyReviewInput(
        **{**value.request.model_dump(), "formats": [".txt", ".pdf"], "schedule": schedule},
        operation_id=str(uuid4()),
    )
    receipt = await policies.review("issuer|alice", "tenant", "browser-a", request)
    before = datetime.now(UTC)
    page = await policies.items("issuer|alice", "tenant", receipt.policy_id, browser_session="browser-a")
    after = datetime.now(UTC)
    data = page.model_dump(mode="json")
    assert data["normalized_policy"]["formats"] == [".pdf", ".txt"]
    assert data["normalized_policy"]["schedule"] == schedule
    assert data["normalized_policy"]["destination"] == request.destination.model_dump(mode="json")
    assert data["source_root"] is not None
    assert data["source_root"]["item_id"] == request.root_id
    assert data["source_root"]["kind"] == "folder"
    assert data["source_root"]["name"] == "secret remote title"
    assert data["source_root"]["relative_path"] == ["secret remote title", "secret remote title"]
    before_denial = len(value.state.calls)
    with pytest.raises(SourceError):
        await policies.items("issuer|alice", "tenant", receipt.policy_id, browser_session="browser-b")
    assert len(value.state.calls) == before_denial
    if schedule["kind"] == "manual":
        assert data["next_occurrence_at"] is None
    else:
        actual = datetime.fromisoformat(data["next_occurrence_at"].replace("Z", "+00:00"))
        assert before + timedelta(hours=1) <= actual <= after + timedelta(hours=1)


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_excluded_names_are_fresh_and_removed_after_permission_loss(empty_listing, monkeypatch):
    value = empty_listing
    value.state.parents["other"] = ("selected",)
    value.state.parents["z-other"] = ("selected",)
    original = value.service.browser.source
    state = {"name": "Current excluded folder", "denied": False}

    @asynccontextmanager
    async def source(scope, tokens):
        async with original(scope, tokens) as adapter:
            original_get = adapter.get_item

            async def get_item(identifier):
                if identifier == "other" and state["denied"]:
                    raise SourceError("access_denied")
                item = await original_get(identifier)
                return replace(item, name=state["name"]) if identifier == "other" else item

            adapter.get_item = get_item
            yield adapter

    monkeypatch.setattr(value.service.browser, "source", source)
    policies = value.context.get_bean(SourcePolicies)
    receipt = await policies.review(
        "issuer|alice",
        "tenant",
        "browser-a",
        SourcePolicyReviewInput(
            **{**value.request.model_dump(), "excluded_ids": ["other", "z-other"]},
            operation_id=str(uuid4()),
        ),
    )
    app = create_app(context=value.context, actuator_enabled=False)
    app.add_exception_handler(PyFlyException, global_exception_handler)

    async def identity(request, next_handler):
        request.state.security_context = SecurityContext(
            user_id="alice", attributes={"iss": "issuer", "sub": "alice"}
        )
        request.state.session = HttpSession("browser-a")
        return await next_handler(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=identity)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            f"/api/v1/tenants/tenant/content-sources/mappings/{receipt.mapping_id}/excluded-items",
            params={"limit": 1},
        )
        assert response.status_code == 200, response.text
        assert [item["item_id"] for item in response.json()["items"]] == ["other"]
        reviewed = await client.get(
            f"/api/v1/tenants/tenant/content-sources/mapping-reviews/{receipt.policy_id}/excluded-items",
            params={"limit": 1},
        )
        assert reviewed.status_code == 200 and reviewed.json()["items"] == response.json()["items"]
    current = await policies.excluded_items(
        "issuer|alice", "tenant", "browser-a", mapping_id=receipt.mapping_id, limit=1
    )
    assert current.model_dump()["items"] == [
        {
            "item_id": "other",
            "name": "Current excluded folder",
            "kind": "folder",
            "relative_path": ["Current excluded folder"],
        }
    ]
    assert current.next_cursor is not None
    with pytest.raises(SourceError, match="invalid_cursor"):
        await policies.excluded_items(
            "issuer|alice",
            "tenant",
            "browser-a",
            review_id=receipt.policy_id,
            limit=1,
            cursor=current.next_cursor,
        )
    calls = len(value.state.calls)
    with pytest.raises(SourceError):
        await policies.excluded_items(
            "issuer|alice",
            "tenant",
            "browser-b",
            mapping_id=receipt.mapping_id,
            limit=1,
            cursor=current.next_cursor,
        )
    assert len(value.state.calls) == calls
    state["name"] = "Renamed excluded folder"
    page = await policies.excluded_items(
        "issuer|alice", "tenant", "browser-a", review_id=receipt.policy_id, limit=1
    )
    assert page.items[0].name == state["name"]
    state["denied"] = True
    current = await policies.excluded_items(
        "issuer|alice", "tenant", "browser-a", mapping_id=receipt.mapping_id, limit=1
    )
    assert current.items == [] and current.next_cursor is not None
    assert "Renamed excluded folder" not in current.model_dump_json()
    last = await policies.excluded_items(
        "issuer|alice",
        "tenant",
        "browser-a",
        mapping_id=receipt.mapping_id,
        limit=1,
        cursor=current.next_cursor,
    )
    assert [item.item_id for item in last.items] == ["z-other"] and last.next_cursor is None


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_excluded_label_rejects_rename_between_initial_and_ancestry_observations(
    empty_listing, monkeypatch
):
    value = empty_listing
    value.state.parents["other"] = ("selected",)
    policies = value.context.get_bean(SourcePolicies)
    receipt = await policies.review(
        "issuer|alice", "tenant", "browser-a",
        SourcePolicyReviewInput(
            **{**value.request.model_dump(), "excluded_ids": ["other"]},
            operation_id=str(uuid4()),
        ),
    )
    original = value.service.browser.source
    names = []

    @asynccontextmanager
    async def source(scope, tokens):
        async with original(scope, tokens) as adapter:
            original_get = adapter.get_item

            async def get_item(identifier):
                item = await original_get(identifier)
                if identifier == "other":
                    name = "Original private label" if not names else "Renamed private label"
                    names.append(name)
                    return replace(item, name=name)
                return item

            adapter.get_item = get_item
            yield adapter

    monkeypatch.setattr(value.service.browser, "source", source)
    with pytest.raises(SourceError) as caught:
        await policies.excluded_items(
            "issuer|alice", "tenant", "browser-a", review_id=receipt.policy_id, limit=1
        )
    assert names[:2] == ["Original private label", "Renamed private label"]
    assert caught.value.code == "authority_changed"


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("change", ["denied", "ancestor_moved", "download_denied"])
async def test_excluded_labels_recheck_earlier_file_after_later_candidate_changes_authority(
    empty_listing, monkeypatch, change
):
    value = empty_listing
    value.state.parents.update(
        {"a-file": ("a-parent",), "a-parent": ("selected",), "b-file": ("selected",)}
    )
    policies = value.context.get_bean(SourcePolicies)
    receipt = await policies.review(
        "issuer|alice", "tenant", "browser-a",
        SourcePolicyReviewInput(
            **{**value.request.model_dump(), "excluded_ids": ["a-file", "b-file"]},
            operation_id=str(uuid4()),
        ),
    )
    original = value.service.browser.source
    state = {"changed": False}

    @asynccontextmanager
    async def source(scope, tokens):
        async with original(scope, tokens) as adapter:
            original_get = adapter.get_item

            async def get_item(identifier):
                if identifier == "b-file":
                    state["changed"] = True
                    if change == "ancestor_moved":
                        value.state.parents["a-parent"] = ("other",)
                if identifier == "a-file" and state["changed"] and change == "denied":
                    raise SourceError("access_denied")
                item = await original_get(identifier)
                if identifier in {"a-file", "b-file"}:
                    return replace(item, kind="file", name=identifier + ".txt", can_download=True)
                return item

            async def check_access(identifier):
                if identifier == "a-file" and state["changed"] and change == "download_denied":
                    raise SourceError("access_denied")
                return await get_item(identifier)

            adapter.get_item, adapter.check_access = get_item, check_access
            yield adapter

    monkeypatch.setattr(value.service.browser, "source", source)
    with pytest.raises(SourceError) as caught:
        await policies.excluded_items(
            "issuer|alice", "tenant", "browser-a", review_id=receipt.policy_id, limit=2
        )
    assert state["changed"]
    assert caught.value.code in {"access_denied", "authority_changed"}


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_distinct_proposed_review_root_does_not_use_existing_accepted_mapping(
    empty_listing, monkeypatch
):
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.sync_dtos import SourcePolicyApplyInput

    value = empty_listing
    original = value.service.browser.source

    @asynccontextmanager
    async def named(scope, tokens):
        async with original(scope, tokens) as adapter:
            read = adapter.get_item

            async def get_item(identifier):
                item = await read(identifier)
                return replace(item, name="Proposed folder" if identifier == "other" else "Accepted folder")

            adapter.get_item = get_item
            yield adapter

    monkeypatch.setattr(value.service.browser, "source", named)
    policies = value.context.get_bean(SourcePolicies)
    initial = await policies.review(
        "issuer|alice",
        "tenant",
        "browser-a",
        SourcePolicyReviewInput(
            **value.request.model_dump(),
            operation_id=str(uuid4()),
        ),
    )
    await policies.apply(
        "issuer|alice",
        "tenant",
        "browser-a",
        initial.mapping_id,
        SourcePolicyApplyInput(
            operation_id=str(uuid4()),
            expected_revision=1,
            review_id=initial.policy_id,
            review_digest=initial.review_digest,
        ),
    )
    proposed = await policies.review(
        "issuer|alice",
        "tenant",
        "browser-a",
        SourcePolicyReviewInput(
            **{**value.request.model_dump(), "root_id": "other"},
            operation_id=str(uuid4()),
        ),
    )
    page = await policies.items("issuer|alice", "tenant", proposed.policy_id, browser_session="browser-a")
    accepted = await value.context.get_bean(SourceMappings).get("issuer|alice", "tenant", initial.mapping_id)
    assert page.source_root.item_id == "other" and page.source_root.name == "Proposed folder"
    assert (
        accepted.policy.root_id == "selected" and accepted.presentation.source_root.name == "Accepted folder"
    )


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_review_labels_recheck_destination_after_async_source_presentation(empty_listing, monkeypatch):
    from sqlalchemy import update

    from koinon.catalog.entities import Membership
    from koinon.catalog.errors import AccessDenied
    from koinon.security.authority import primary_authority

    value = empty_listing
    policies = value.context.get_bean(SourcePolicies)
    receipt = await policies.review(
        "issuer|alice",
        "tenant",
        "browser-a",
        SourcePolicyReviewInput(
            **value.request.model_dump(),
            operation_id=str(uuid4()),
        ),
    )
    presentation = value.service.connections.presentation
    original = presentation.source_root
    observed = []

    async def revoke_after_presentation(*args):
        result = await original(*args)
        observed.append(result[0].name)
        async with primary_authority(read_only=False):
            await value.records._require_session().execute(
                update(Membership).where(Membership.id == "issuer|alice").values(role="viewer")
            )
        return result

    monkeypatch.setattr(presentation, "source_root", revoke_after_presentation)
    with pytest.raises(AccessDenied):
        await policies.items("issuer|alice", "tenant", receipt.policy_id, browser_session="browser-a")
    assert observed == ["secret remote title"]
