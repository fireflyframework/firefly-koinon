# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Short primary units and fenced credential rotation, with no provider I/O."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import cast

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import func, or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from koinon.integrations.content_sources.entities import (
    PersonalSourceConnection,
    SourceAuthorizationChallenge,
)
from koinon.integrations.content_sources.errors import SourceError
from koinon.security.authority import primary_authority


@repository(name="content_sources.connection_repository")
class SourceConnectionRepository(Repository[PersonalSourceConnection, str]):
    async def page(self, tenant_id: str, owner: str, *, cursor: str | None, limit: int):
        statement = select(PersonalSourceConnection).where(
            PersonalSourceConnection.tenant_id == tenant_id,
            PersonalSourceConnection.owner == owner,
        )
        if cursor is not None:
            statement = statement.where(PersonalSourceConnection.id > cursor)
        return list(
            await self._require_session().scalars(
                statement.order_by(PersonalSourceConnection.id).limit(limit + 1)
            )
        )

    @staticmethod
    def _owner(tenant_id, owner, identifier):
        return (
            PersonalSourceConnection.id == identifier,
            PersonalSourceConnection.tenant_id == tenant_id,
            PersonalSourceConnection.owner == owner,
        )

    async def owned(
        self, tenant_id: str, owner: str, identifier: str, *, lock: bool = False
    ) -> PersonalSourceConnection | None:
        statement = select(PersonalSourceConnection).where(
            *self._owner(tenant_id, owner, identifier),
        )
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return await self._require_session().scalar(statement)

    async def _lock_revision(self, tenant_id: str, owner: str, identifier: str, revision: int) -> bool:
        # Serialize changes to one grant before its statement-level integrity trigger runs.
        statement = (
            select(PersonalSourceConnection.id)
            .where(*self._owner(tenant_id, owner, identifier), PersonalSourceConnection.revision == revision)
            .with_for_update()
        )
        return await self._require_session().scalar(statement) is not None

    async def complete_authorization(
        self,
        tenant,
        owner,
        identifier,
        revision,
        config_fingerprint,
        account,
        issuer,
        scopes,
        ciphertext,
    ):
        if not await self._lock_revision(tenant, owner, identifier, revision):
            return False
        result = await self._require_session().execute(
            update(PersonalSourceConnection)
            .where(
                *self._owner(tenant, owner, identifier),
                PersonalSourceConnection.revision == revision,
                PersonalSourceConnection.config_fingerprint == config_fingerprint,
                PersonalSourceConnection.provider == account.provider,
                PersonalSourceConnection.status == "pending",
            )
            .values(
                status="connected",
                revision=revision + 1,
                external_subject=account.subject,
                external_tenant=account.tenant_id,
                issuer=issuer,
                scopes=list(scopes),
                secret_ciphertext=ciphertext,
                updated_at=datetime.now(UTC),
            )
        )
        return cast(CursorResult, result).rowcount == 1

    async def reserve_refresh(self, tenant_id, owner, identifier, revision, operation, expires_at):
        if expires_at <= datetime.now(UTC) or not operation:
            raise ValueError("A future refresh deadline and operation identity are required")
        if not await self._lock_revision(tenant_id, owner, identifier, revision):
            return False
        now = datetime.now(UTC)
        if expires_at <= now:
            return False
        result = await self._require_session().execute(
            update(PersonalSourceConnection)
            .where(
                *self._owner(tenant_id, owner, identifier),
                PersonalSourceConnection.revision == revision,
                PersonalSourceConnection.status == "connected",
                # An expired rotation may have consumed the remote refresh token. Reconnect instead of replay.
                PersonalSourceConnection.refresh_operation.is_(None),
            )
            .values(refresh_operation=operation, refresh_expires_at=expires_at, updated_at=now)
        )
        return cast(CursorResult, result).rowcount == 1

    async def complete_refresh(self, tenant_id, owner, identifier, revision, operation, ciphertext, scopes):
        if not await self._lock_revision(tenant_id, owner, identifier, revision):
            return False
        now = datetime.now(UTC)
        result = await self._require_session().execute(
            update(PersonalSourceConnection)
            .where(
                *self._owner(tenant_id, owner, identifier),
                PersonalSourceConnection.revision == revision,
                PersonalSourceConnection.status == "connected",
                PersonalSourceConnection.refresh_operation == operation,
                PersonalSourceConnection.refresh_expires_at > now,
            )
            .values(
                secret_ciphertext=ciphertext,
                scopes=list(scopes),
                revision=revision + 1,
                refresh_operation=None,
                refresh_expires_at=None,
                updated_at=now,
            )
        )
        return cast(CursorResult, result).rowcount == 1

    async def disconnect(self, tenant_id, owner, identifier, revision):
        if not await self._lock_revision(tenant_id, owner, identifier, revision):
            return False
        result = await self._require_session().execute(
            update(PersonalSourceConnection)
            .where(
                *self._owner(tenant_id, owner, identifier),
                PersonalSourceConnection.revision == revision,
            )
            .values(
                status="disconnected",
                secret_ciphertext=None,
                revision=revision + 1,
                refresh_operation=None,
                refresh_expires_at=None,
                updated_at=datetime.now(UTC),
            )
        )
        return cast(CursorResult, result).rowcount == 1


@repository(name="content_sources.challenge_repository")
class SourceChallengeRepository(Repository[SourceAuthorizationChallenge, str]):
    @asynccontextmanager
    async def authorization_transaction(self) -> AsyncIterator[None]:
        try:
            async with asyncio.timeout(5), primary_authority(read_only=False):
                await self.bound_transaction()
                yield
        except (TimeoutError, PoolTimeoutError):
            raise SourceError("authorization_timeout") from None
        except DBAPIError as error:
            # PostgreSQL transaction, statement and lock deadlines, respectively.
            if getattr(error.orig, "sqlstate", None) in {"25P04", "57014", "55P03"}:
                raise SourceError("authorization_timeout") from None
            raise

    async def bound_transaction(self, seconds: float = 5) -> None:
        if not 0 < seconds <= 5:
            raise ValueError("Source authorization transaction exceeds its deadline")
        session = self._require_session()
        if session.get_bind().dialect.name == "postgresql":
            # PostgreSQL 17 bounds even cancellation-shielded native completion.
            limit = f"{max(1, int(seconds * 1000))}ms"
            await session.execute(
                select(
                    func.set_config("transaction_timeout", limit, True),
                    func.set_config("statement_timeout", limit, True),
                    func.set_config("lock_timeout", limit, True),
                )
            )

    async def database_time(self) -> datetime:
        session = self._require_session()
        if session.get_bind().dialect.name == "postgresql":
            return (await session.execute(select(func.clock_timestamp()))).scalar_one()
        return datetime.now(UTC)

    async def complete(
        self, tenant, owner, identifier, session_hash, *, connection_id, revision, config_fingerprint
    ):
        row = await self._require_session().scalar(
            select(SourceAuthorizationChallenge)
            .where(
                SourceAuthorizationChallenge.id == identifier,
                SourceAuthorizationChallenge.tenant_id == tenant,
                SourceAuthorizationChallenge.owner == owner,
                SourceAuthorizationChallenge.session_hash == session_hash,
                SourceAuthorizationChallenge.connection_id == connection_id,
                SourceAuthorizationChallenge.connection_revision == revision,
                SourceAuthorizationChallenge.config_fingerprint == config_fingerprint,
                SourceAuthorizationChallenge.status == "exchanging",
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None or row.expires_at <= await self.database_time():
            return False
        row.status, row.secret_ciphertext = "completed", None
        return True

    async def consume(
        self,
        tenant,
        owner,
        identifier,
        session_hash,
        state_hash,
        config_fingerprint,
        *,
        connection_id,
        revision,
    ) -> SourceAuthorizationChallenge | None:
        """Lock the exact challenge; its caller decrypts and clears before committing."""
        row = await self._require_session().scalar(
            select(SourceAuthorizationChallenge)
            .where(
                SourceAuthorizationChallenge.id == identifier,
                SourceAuthorizationChallenge.tenant_id == tenant,
                SourceAuthorizationChallenge.owner == owner,
                SourceAuthorizationChallenge.session_hash == session_hash,
                SourceAuthorizationChallenge.state_hash == state_hash,
                SourceAuthorizationChallenge.config_fingerprint == config_fingerprint,
                SourceAuthorizationChallenge.connection_id == connection_id,
                SourceAuthorizationChallenge.connection_revision == revision,
                SourceAuthorizationChallenge.status == "pending",
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        # A lock wait may cross expiry; transaction-start time is not an authority clock.
        if row is None or row.expires_at <= await self.database_time():
            return None
        return row

    @staticmethod
    def _unusable(now):
        return (
            SourceAuthorizationChallenge.secret_ciphertext.is_not(None),
            or_(
                SourceAuthorizationChallenge.expires_at <= now,
                SourceAuthorizationChallenge.status.in_(("exchanging", "completed")),
            ),
        )

    async def cleanup_backlog(self) -> tuple[int, float]:
        now = await self.database_time()
        count, oldest = (
            await self._require_session().execute(
                select(func.count(), func.min(SourceAuthorizationChallenge.expires_at)).where(
                    *self._unusable(now)
                )
            )
        ).one()
        return count, max(0.0, (now - oldest).total_seconds()) if oldest is not None else 0.0

    async def clear_unusable_secrets(self, limit: int) -> int:
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("Source authorization cleanup exceeds installation bounds")
        identifiers = list(
            await self._require_session().scalars(
                select(SourceAuthorizationChallenge.id)
                .where(*self._unusable(await self.database_time()))
                .order_by(SourceAuthorizationChallenge.expires_at, SourceAuthorizationChallenge.id)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        )
        if not identifiers:
            return 0
        # Never hydrate ciphertext in the maintenance worker; the locked IDs are enough.
        result = await self._require_session().execute(
            update(SourceAuthorizationChallenge)
            .where(SourceAuthorizationChallenge.id.in_(identifiers))
            .values(secret_ciphertext=None)
            .execution_options(synchronize_session=False)
        )
        return cast(CursorResult, result).rowcount
