# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Outbound ports for an account's locations and a selected drive's content."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Protocol

from koinon.integrations.content_sources.discovery_dtos import DiscoveryCursor, LocationPage
from koinon.integrations.content_sources.dtos import Account, SourceScope
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.ports import ContentSource, DelegatedTokenSource


class SourceDiscovery(Protocol):
    def drive_operation(self, site_id: str | None) -> str: ...
    async def sites(self, query: str, cursor: DiscoveryCursor | None = None) -> LocationPage: ...
    async def drives(self, *, site_id: str | None, cursor: DiscoveryCursor | None) -> LocationPage: ...


class ContentSourceFactory(Protocol):
    def source(
        self, scope: SourceScope, tokens: DelegatedTokenSource
    ) -> AbstractAsyncContextManager[ContentSource]: ...

    def discovery(
        self, account: Account, tokens: DelegatedTokenSource
    ) -> AbstractAsyncContextManager[SourceDiscovery]: ...


@dataclass(frozen=True, slots=True)
class OperationToken:
    account: Account
    token: str = field(repr=False)

    async def access_token(self, account: Account) -> str:
        if account != self.account:
            raise SourceError("access_denied")
        return self.token
