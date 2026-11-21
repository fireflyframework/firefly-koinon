# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""API-role persistence for resumable verification of a paused folder."""

import base64
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import TypeAdapter
from pyfly.container import repository
from sqlalchemy import text

from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.folder_policy_upgrades import (
    UpgradeItem,
    UpgradeItemPage,
    UpgradeScope,
    UpgradeStatus,
)
from koinon.integrations.content_sources.mapping_v2_service import FolderPolicies
from koinon.integrations.content_sources.mapping_validation import canonical, digest
from koinon.integrations.content_sources.sync_controls import _conflict
from koinon.security.authority import primary_authority

_STATUS = TypeAdapter(UpgradeStatus)
_ITEMS = text("""SELECT koinon_adoption.operation_items_page(
    :tenant,:actor,:mapping,:operation,:browser,:after,:limit)""")
_ROWS = TypeAdapter(tuple[UpgradeItem, ...])
_REPLAY = text("""SELECT koinon_adoption.replay_operation(
    :tenant,:actor,:mapping,:client,:browser,:validation,:revision,CAST(:selection AS jsonb))""")
_START = text("""SELECT koinon_adoption.start_operation(
    :tenant,:actor,:mapping,:validation,:client,:browser,CAST(:selection AS jsonb),:bound,:lifetime)""")
_RENEW = text("""SELECT koinon_adoption.renew_operation(
    :operation,:tenant,:actor,:mapping,:validation,:browser,CAST(:selection AS jsonb))""")
_READ = text("SELECT koinon_adoption.operation_status(:tenant,:actor,:mapping,:operation,:browser)")
_CANCEL = text("SELECT koinon_adoption.cancel_operation(:tenant,:actor,:mapping,:operation,:browser)")


@repository(name="content_sources.folder_upgrade_operations")
class SqlFolderUpgradeOperations:
    def __init__(self, policies: FolderPolicies):
        self.policies = policies

    async def _query(self, scope: UpgradeScope, statement, **parameters):
        await self.policies.sessions.require(scope.actor, scope.browser_session)
        return await self.policies.records._upgrade_check(
            statement,
            tenant=scope.tenant,
            actor=scope.actor,
            mapping=scope.mapping_id,
            browser=digest(scope.browser_session),
            **parameters,
        )

    async def _execute(self, scope: UpgradeScope, statement, **parameters) -> UpgradeStatus:
        return _STATUS.validate_python(await self._query(scope, statement, **parameters))

    async def items(
        self, scope: UpgradeScope, operation_id: UUID, limit: int, cursor: str | None
    ) -> UpgradeItemPage:
        vault = self.policies.reviews.connections.vault
        binding = (scope.tenant, scope.actor, str(operation_id), "folder-upgrade-page")
        context = digest([scope.mapping_id, scope.browser_session])
        after = None
        if cursor is not None:
            try:
                if len(cursor) > 16384:
                    raise ValueError
                data = vault.decrypt(*binding, base64.b64decode(cursor, altchars=b"-_", validate=True))
                if (
                    data["scope"] != context
                    or not isinstance(data["after"], str)
                    or datetime.fromisoformat(data["expires"]) <= datetime.now(UTC)
                ):
                    raise ValueError
                after = data["after"]
            except Exception:
                raise SourceError("invalid_cursor") from None
        async with primary_authority(read_only=False):
            page = await self._query(scope, _ITEMS, operation=operation_id, after=after, limit=limit)
        next_cursor = None
        if page["next_after"] is not None:
            expires = min(
                await self.policies.sessions.require_with_expiry(scope.actor, scope.browser_session),
                datetime.now(UTC) + timedelta(minutes=15),
            )
            data = {"scope": context, "after": page["next_after"], "expires": expires.isoformat()}
            next_cursor = base64.urlsafe_b64encode(vault.encrypt(*binding, data)).decode("ascii")
        return UpgradeItemPage(_ROWS.validate_python(page["items"]), next_cursor)

    async def status(self, scope: UpgradeScope, operation_id: UUID) -> UpgradeStatus:
        # Reading can persist an expiration or a change to the folder population.
        async with primary_authority(read_only=False):
            return await self._execute(scope, _READ, operation=operation_id)

    async def cancel(self, scope: UpgradeScope, operation_id: UUID) -> UpgradeStatus:
        async with primary_authority(read_only=False):
            return await self._execute(scope, _CANCEL, operation=operation_id)

    async def _validated(self, scope, request, statement, **parameters):
        policies = self.policies
        policies._limits(request)
        await policies.sessions.require(scope.actor, scope.browser_session)
        await policies.reviews.authority.catalog._refresh_managed_memberships(scope.actor)
        selected = policies._selection(request)
        sealed, selected, revision = await policies._seal(
            scope.actor,
            scope.tenant,
            scope.browser_session,
            request.validation_id,
            selected,
            mapping_id=scope.mapping_id,
        )
        if revision != request.expected_revision:
            raise _conflict("SOURCE_VALIDATION_CHANGED")
        async with primary_authority(read_only=False):
            if not await policies._scope(scope.actor, scope.tenant, selected, scope.mapping_id):
                raise SourceError("scope_mismatch")
            await policies.validations.locked_assert_eligible(
                scope.actor, scope.tenant, scope.browser_session, sealed
            )
            return await self._execute(
                scope,
                statement,
                validation=sealed.validation_id,
                selection=sealed.selection_json,
                **parameters,
            )

    async def start(self, scope, request) -> UpgradeStatus:
        client = UUID(request.operation_id)
        selection = request.model_dump(
            mode="json", exclude={"expected_revision", "operation_id", "validation_id"}
        )
        async with primary_authority(read_only=False):
            previous = await self._query(
                scope,
                _REPLAY,
                client=client,
                validation=request.validation_id,
                revision=request.expected_revision,
                selection=canonical(selection),
            )
        if previous is not None:
            return _STATUS.validate_python(previous)
        return await self._validated(
            scope,
            request,
            _START,
            client=client,
            bound=self.policies.settings.sync_max_scan_items,
            lifetime=self.policies.settings.sync_upgrade_lifetime_seconds,
        )

    async def renew(self, scope, operation_id, request) -> UpgradeStatus:
        return await self._validated(scope, request, _RENEW, operation=operation_id)
