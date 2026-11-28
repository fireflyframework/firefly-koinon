# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise the durable operation boundary with controllable time and fenced work."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.folder_policy_upgrades import (
    FolderPolicyUpgrades,
    FolderUpgradeRunner,
    UpgradeClaim,
    UpgradeScope,
    UpgradeStatus,
)

NOW = datetime(2026, 11, 20, tzinfo=UTC)
SCOPE = UpgradeScope("workspace-owner", "tenant", "folder", "session")


class Store:
    def __init__(self):
        self.id = uuid4()
        self.view = UpgradeStatus(self.id, "verifying", 4, 0, 0, True, NOW, NOW + timedelta(hours=1))
        self.claim = UpgradeClaim(self.id, "item", 1, NOW + timedelta(minutes=2))
        self.failures = []

    async def status(self, scope, operation_id):
        return self.view

    async def next_operation(self):
        return self.id

    async def enumerate(self, operation_id, page_size):
        assert 1 <= page_size <= 256
        return self.view.state

    async def claim_item(self, operation_id):
        return self.claim

    async def fail(self, claim, reason):
        if claim == self.claim:
            self.failures.append(reason)


class Authority:
    def __init__(self):
        self.active = True
        self.source_visible = False

    async def require(self, scope):
        if not self.active:
            raise SourceError("access_denied")

    async def can_disclose_object(self, scope, object_id):
        return self.source_visible


async def test_status_rechecks_access_and_hides_unreadable_item():
    store, authority = Store(), Authority()
    store.view = replace(store.view, state="access_required", failed=1, issue="denied", object_id="private")
    service = FolderPolicyUpgrades(authority, store, None)
    assert (await service.status(SCOPE, store.id)).object_id is None
    authority.source_visible = True
    assert (await service.status(SCOPE, store.id)).object_id == "private"
    authority.active = False
    with pytest.raises(SourceError, match="access_denied"):
        await service.cancel(SCOPE, store.id)


async def test_worker_never_sends_unsealed_or_expired_work_to_verifier():
    store = Store()

    class Verifier:
        async def verify(self, claim):
            pytest.fail("the worker dispatched ineligible work")

    runner = FolderUpgradeRunner(store, Verifier(), clock=lambda: NOW)
    store.view = replace(store.view, state="enumerating", sealed=False)
    await runner.advance()
    store.view = replace(store.view, state="verifying", sealed=True)
    store.claim = replace(store.claim, expires_at=NOW)
    assert not await runner.advance()
    assert not store.failures


@pytest.mark.parametrize("result", ["denied", "changed", "retryable", "unavailable"])
async def test_verifier_failure_reaches_only_the_current_lease(result):
    store = Store()

    class Verifier:
        async def verify(self, claim):
            if claim.lease == 1:
                store.claim = replace(claim, lease=2)
            return result

    runner = FolderUpgradeRunner(store, Verifier(), clock=lambda: NOW)
    await runner.advance()
    assert not store.failures
    await runner.advance()
    assert store.failures == [result]


async def test_lost_reply_does_not_turn_a_committed_verification_into_failure():
    store = Store()

    class Verifier:
        async def verify(self, claim):
            store.claim = None  # The verifier committed and released its lease.
            raise TimeoutError

    runner = FolderUpgradeRunner(store, Verifier(), clock=lambda: NOW)
    await runner.advance()
    assert not store.failures
    assert not await runner.advance()


async def test_worker_cancellation_preserves_the_lease_for_recovery():
    store = Store()

    class Verifier:
        async def verify(self, claim):
            raise asyncio.CancelledError

    runner = FolderUpgradeRunner(store, Verifier(), clock=lambda: NOW)
    with pytest.raises(asyncio.CancelledError):
        await runner.advance()
    assert not store.failures


async def test_session_revoked_while_checking_item_cannot_retrieve_status():
    store = Store()
    store.view = replace(store.view, state="needs_review", failed=1, issue="changed", object_id="item")

    class Revoked(Authority):
        async def can_disclose_object(self, scope, object_id):
            self.active = False
            return True

    service = FolderPolicyUpgrades(Revoked(), store, None)
    with pytest.raises(SourceError, match="access_denied"):
        await service.status(SCOPE, store.id)


async def test_unknown_operation_or_issue_cannot_leak_another_operations_status():
    store = Store()
    service = FolderPolicyUpgrades(Authority(), store, None)
    with pytest.raises(SourceError, match="invalid_response"):
        await service.status(SCOPE, uuid4())
    with pytest.raises(SourceError, match="invalid_response"):
        replace(store.view, issue="internal provider diagnostic")


async def test_worker_rejects_claim_for_a_different_operation_before_verifying():
    store = Store()
    store.claim = replace(store.claim, operation_id=uuid4())
    with pytest.raises(SourceError, match="scope_mismatch"):
        await FolderUpgradeRunner(store, None, clock=lambda: NOW).advance()
    assert not store.failures


@pytest.mark.parametrize("action", ["start", "renew", "review", "apply", "status", "cancel"])
async def test_every_command_denies_a_revoked_session_before_accessing_the_store(action):
    authority = Authority()
    authority.active = False
    service = FolderPolicyUpgrades(authority, None, None)
    args = {
        "start": (None,),
        "renew": (uuid4(), None),
        "review": (uuid4(), None),
        "apply": (uuid4(), None),
        "status": (uuid4(),),
        "cancel": (uuid4(),),
    }
    with pytest.raises(SourceError, match="access_denied"):
        await getattr(service, action)(SCOPE, *args[action])


async def test_successful_dispatch_checks_one_item_per_advance():
    store = Store()
    first = store.claim
    second = replace(first, object_id="second")

    class Verifier:
        def __init__(self):
            self.verified = []

        async def verify(self, claim):
            self.verified.append(claim.object_id)
            store.claim = second if claim == first else None
            return "verified"

    verifier = Verifier()
    runner = FolderUpgradeRunner(store, verifier, clock=lambda: NOW)
    assert await runner.advance()
    assert verifier.verified == ["item"]
    assert await runner.advance()
    assert verifier.verified == ["item", "second"]
    assert not await runner.advance()
    assert not store.failures
