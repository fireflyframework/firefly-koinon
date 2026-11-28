# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Preparation discovery conveys recovery metadata without moving browser authority."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_connection_lifecycle import lifecycle as lifecycle
from test_mapping_review import review as review
from test_source_migration_postgres import source_database as source_database
from test_validation_postgres import validation_service as validation_service
from test_validation_service import token_context

from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.mapping_validation import SourceMappingValidations, digest
from koinon.integrations.content_sources.mapping_validation_repository import (
    SourceMappingValidationRepository,
)


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_mounted_preparation_routes_require_browser_owner_and_return_no_payload(
    validation_service, review
):
    import httpx
    from pyfly.kernel import PyFlyException
    from pyfly.security.context import SecurityContext
    from pyfly.session.session import HttpSession
    from pyfly.web.adapters.starlette.app import create_app
    from pyfly.web.adapters.starlette.errors import global_exception_handler
    from starlette.middleware.base import BaseHTTPMiddleware

    service, body, state = validation_service
    created = await service.begin_validation("issuer|alice", "tenant", "browser-a", body)
    app = create_app(context=review.context, actuator_enabled=False)
    app.add_exception_handler(PyFlyException, global_exception_handler)

    async def identity(request, next_handler):
        subject = request.headers.get("x-test-subject", "alice")
        request.state.security_context = SecurityContext(
            user_id=subject, attributes={"iss": "issuer", "sub": subject}
        )
        if request.headers.get("x-test-browser", "yes") == "yes":
            request.state.session = HttpSession("browser-a")
        return await next_handler(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=identity)
    base = "/api/v1/tenants/tenant/content-sources/mapping-validations"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        listed = await client.get(base)
        assert listed.status_code == 200, listed.text
        assert listed.json()["items"][0]["validation_id"] == str(created.validation_id)
        assert "continuation_token" not in listed.text and "destination" not in listed.text
        assert (await client.get(base, headers={"x-test-browser": "no"})).status_code == 403
        assert (await client.get(base, headers={"x-test-subject": "bob"})).status_code == 403
        discarded = await client.post(
            base + f"/{created.validation_id}/discard", json={"expected_revision": created.revision}
        )
        assert discarded.status_code == 200, discarded.text
        assert discarded.json()["state"] == "cleaning"
        stale = await client.post(
            base + f"/{created.validation_id}/discard", json={"expected_revision": created.revision}
        )
        assert stale.status_code == 409 and "continuation_token" not in stale.text
    assert state["opens"] == 0


def preparation(**changes):
    now = datetime(2026, 11, 13, tzinfo=UTC)
    return SimpleNamespace(
        **{
            "id": uuid4(),
            "tenant_id": "tenant",
            "owner": "alice",
            "revision": 3,
            "state": "scanning",
            "created_at": now - timedelta(minutes=1),
            "expires_at": now + timedelta(hours=1),
            "session_hash": digest("original"),
            "request_ciphertext": b"private",
            "root_proof_ciphertext": b"private",
            "walk_ciphertext": b"private",
            "checkpoint_ciphertext": b"private",
            "connection_id": "private",
            "mapping_id": "private",
            "manifest_sha256": "private",
            "reserved_bytes": 1024,
            "payload_released_at": None,
            **changes,
        }
    )


@pytest.mark.parametrize("state", ["scanning", "verifying", "checking_changes", "complete"])
def test_recovery_list_does_not_transfer_continuation_to_another_session(state):
    service = object.__new__(SourceMappingValidations)
    row = preparation(state=state)
    summary = service._summary(row, "other", row.created_at)
    assert not summary.can_resume and summary.can_abandon and not summary.same_session
    assert summary.recovery_reason == "different_session"
    assert set(summary.model_dump()) == {
        "validation_id",
        "revision",
        "state",
        "created_at",
        "expires_at",
        "can_resume",
        "can_abandon",
        "same_session",
        "recovery_reason",
    }
    # Existing status and continuation binding is deliberately unchanged.
    with pytest.raises(SourceError, match="access_denied"):
        service._bound(row, "alice", "tenant", "other", live=False)


@pytest.mark.parametrize(
    "state,reason,resume",
    [
        ("scanning", None, True),
        ("verifying", None, True),
        ("checking_changes", None, True),
        ("complete", None, False),
        ("blocked", "blocked", False),
        ("stale", "unavailable", False),
        ("cleaning", "cleaning", False),
        ("abandoned", "unavailable", False),
    ],
)
def test_recovery_summary_reports_only_live_resumable_states(state, reason, resume):
    service = object.__new__(SourceMappingValidations)
    row = preparation(state=state)
    summary = service._summary(row, "original", row.created_at)
    assert summary.can_resume is resume
    assert summary.recovery_reason == reason
    assert summary.can_abandon is (state not in {"cleaning", "abandoned"})


def test_expiry_is_logical_and_cleanup_does_not_claim_capacity_is_released():
    service = object.__new__(SourceMappingValidations)
    row = preparation()
    summary = service._summary(row, "original", row.expires_at)
    assert summary.state == "expired" and not summary.can_resume
    assert summary.recovery_reason == "expired" and summary.can_abandon
    SourceMappingValidationRepository.start_cleanup(row, row.expires_at, "expired")
    summary = service._summary(row, "original", row.expires_at)
    assert summary.state == "cleaning" and summary.recovery_reason == "cleaning"
    assert row.reserved_bytes == 1024 and row.payload_released_at is None
    assert not summary.can_abandon


def test_owned_page_cursor_binds_owner_tenant_endpoint_and_expiry():
    tokens, token_row, now = token_context()
    row = preparation()
    cursor = tokens.page("tenant", "alice", row, now)
    assert tokens.read_page("tenant", "alice", cursor, now) == (row.created_at, row.id)
    for tenant, actor in [("other", "alice"), ("tenant", "bob")]:
        with pytest.raises(SourceError, match="invalid_cursor"):
            tokens.read_page(tenant, actor, cursor, now)
    with pytest.raises(SourceError, match="invalid_cursor"):
        tokens.read_page("tenant", "alice", cursor, now + timedelta(minutes=15))
    foreign = tokens.issue(token_row, "items", position=1)
    with pytest.raises(SourceError, match="invalid_cursor"):
        tokens.read_page("tenant", "alice", foreign, now)
