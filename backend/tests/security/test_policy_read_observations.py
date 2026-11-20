# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Read observations must not become grants across time, credentials, or writes."""

from datetime import UTC, datetime, timedelta

import pytest
from pyfly.data.transaction import TransactionTemplate
from pyfly.security.context import SecurityContext
from pyfly.security.context_holder import SecurityContextHolder
from sqlalchemy import update
from test_primary_authority import ISSUER, SUBJECT, TOKEN_ID
from test_primary_authority import authority as authority

from koinon.catalog.entities import Membership
from koinon.catalog.errors import AccessDenied
from koinon.corporate_identity.entities import CorporateGrant, CorporateMapping, CorporateProvider
from koinon.security.authority import primary_authority
from koinon.tokens.entities import PersonalToken


async def test_cached_memberships_still_apply_the_current_token(authority):
    authority.catalog.restriction = authority.restriction
    async with TransactionTemplate("primary").transaction() as writer:
        await writer.resource.execute(update(Membership).values(active=True))
        await writer.resource.execute(
            update(PersonalToken)
            .where(PersonalToken.id == TOKEN_ID)
            .values(revoked_at=None, scopes=["catalog:read"])
        )
    with pytest.raises(AccessDenied):
        async with primary_authority():
            await authority.catalog.authorize(SUBJECT, "tenant", "members:write")
            with SecurityContextHolder.using(
                SecurityContext(
                    user_id="principal",
                    attributes={"iss": ISSUER, "sub": "principal", "koinon_token_id": TOKEN_ID},
                )
            ):
                await authority.catalog.authorize(SUBJECT, "tenant", "members:write")


async def test_managed_membership_expiry_is_checked_even_in_a_fixed_snapshot(authority, monkeypatch):
    async with TransactionTemplate("primary").transaction() as writer:
        await writer.resource.execute(update(CorporateProvider).values(status="active"))
        await writer.resource.execute(update(CorporateMapping).values(enabled=True))
        await writer.resource.execute(update(CorporateGrant).values(active=True))

    class Later(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return authority.seeded_at + timedelta(hours=2)

    with pytest.raises(AccessDenied):
        async with primary_authority():
            await authority.managed.authorize(SUBJECT, "tenant", "identity:manage")
            monkeypatch.setattr("koinon.catalog.service.datetime", Later)
            await authority.managed.authorize(SUBJECT, "tenant", "identity:manage")


async def test_writer_observes_membership_changes_within_its_own_transaction(authority):
    async with TransactionTemplate("primary").transaction() as writer:
        await writer.resource.execute(update(Membership).values(active=True))
        assert len(await authority.catalog.memberships(SUBJECT)) == 1
        await writer.resource.execute(update(Membership).values(active=False))
        assert await authority.catalog.memberships(SUBJECT) == []


def token_context(token_id=TOKEN_ID):
    return SecurityContextHolder.using(
        SecurityContext(
            user_id="principal",
            attributes={"iss": ISSUER, "sub": "principal", "koinon_token_id": token_id},
        )
    )


async def enable_token(authority):
    async with TransactionTemplate("primary").transaction() as writer:
        await writer.resource.execute(update(PersonalToken).values(revoked_at=None))


async def test_observed_token_still_expires_inside_the_same_snapshot(authority, monkeypatch):
    await enable_token(authority)

    class Later(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return authority.seeded_at + timedelta(hours=2)

    with token_context(), pytest.raises(AccessDenied, match="no longer valid"):
        async with primary_authority():
            assert (await authority.restriction.grant(SUBJECT)).id == TOKEN_ID
            monkeypatch.setattr("koinon.tokens.authorization.datetime", Later)
            await authority.restriction.grant(SUBJECT)


@pytest.mark.parametrize("change", ["credential", "subject"])
async def test_observed_token_cannot_authorize_another_credential_or_subject(authority, change):
    await enable_token(authority)
    with pytest.raises(AccessDenied):
        async with primary_authority():
            with token_context():
                assert (await authority.restriction.grant(SUBJECT)).id == TOKEN_ID
            with token_context("missing" if change == "credential" else TOKEN_ID):
                await authority.restriction.grant("another|subject" if change == "subject" else SUBJECT)


async def test_writer_observes_token_revocation_in_its_own_transaction(authority):
    await enable_token(authority)
    with token_context(), pytest.raises(AccessDenied):
        async with TransactionTemplate("primary").transaction() as writer:
            assert (await authority.restriction.grant(SUBJECT)).id == TOKEN_ID
            await writer.resource.execute(update(PersonalToken).values(revoked_at=authority.seeded_at))
            await authority.restriction.grant(SUBJECT)


async def test_token_observations_end_with_the_policy_snapshot(authority):
    await enable_token(authority)
    with token_context():
        async with primary_authority():
            assert (await authority.restriction.grant(SUBJECT)).id == TOKEN_ID
        async with TransactionTemplate("primary").transaction() as writer:
            await writer.resource.execute(update(PersonalToken).values(revoked_at=authority.seeded_at))
        with pytest.raises(AccessDenied):
            await authority.restriction.grant(SUBJECT)
