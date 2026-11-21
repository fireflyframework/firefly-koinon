# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Compose delegated provider adapters with the installation's transport policy."""

from contextlib import asynccontextmanager
from contextvars import ContextVar

from koinon_storage.client_lifecycle import ClientLifecycle
from pyfly.client.ports.outbound import StreamingHttpClientPort
from pyfly.container import component

from koinon.integrations.content_sources.discovery import GoogleDriveDiscovery, GraphDiscovery
from koinon.integrations.content_sources.dtos import Account, SourceScope
from koinon.integrations.content_sources.google_drive import GoogleDriveSource
from koinon.integrations.content_sources.microsoft import OneDriveSource, SharePointSource
from koinon.integrations.content_sources.ports import DelegatedTokenSource
from koinon.integrations.content_sources.provider_ports import ContentSourceFactory
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.integrations.content_sources.transport import source_http_client


@component(name="content_sources.provider_factory")
class DelegatedSourceFactory(ContentSourceFactory):
    def __init__(self, settings: ContentSourceSettings):
        self.settings = settings
        self._connections: ContextVar[tuple[SourceScope, StreamingHttpClientPort] | None] = ContextVar(
            "content_source_publication_connections", default=None
        )

    @asynccontextmanager
    async def publication_connections(self, scope: SourceScope):
        client = source_http_client(self.settings.transport_options()["timeout"])
        owner = ClientLifecycle()
        previous = self._connections.set((scope, client))
        try:
            yield
        finally:
            self._connections.reset(previous)
            await owner.aclose(client.stop)

    def discovery(self, account: Account, tokens: DelegatedTokenSource):
        adapter = GoogleDriveDiscovery if account.provider == "google_drive" else GraphDiscovery
        return adapter(account, tokens, **self.settings.transport_options())

    def source(self, scope: SourceScope, tokens: DelegatedTokenSource):
        options = self.settings.transport_options()
        preparation = self._connections.get()
        client = preparation[1] if preparation is not None and preparation[0] == scope else None
        if scope.account.provider == "google_drive":
            return GoogleDriveSource(scope, tokens, http_client=client, **options)
        adapter = {"onedrive": OneDriveSource, "sharepoint": SharePointSource}[scope.account.provider]
        return adapter(
            scope,
            tokens,
            http_client=client,
            **options,
            download_hosts=frozenset(self.settings.microsoft_download_hosts),
        )
