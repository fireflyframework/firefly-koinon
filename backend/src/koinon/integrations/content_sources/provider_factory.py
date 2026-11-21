# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Compose delegated provider adapters with the installation's transport policy."""

from pyfly.container import component

from koinon.integrations.content_sources.discovery import GoogleDriveDiscovery, GraphDiscovery
from koinon.integrations.content_sources.dtos import Account, SourceScope
from koinon.integrations.content_sources.google_drive import GoogleDriveSource
from koinon.integrations.content_sources.microsoft import OneDriveSource, SharePointSource
from koinon.integrations.content_sources.ports import DelegatedTokenSource
from koinon.integrations.content_sources.provider_ports import ContentSourceFactory
from koinon.integrations.content_sources.settings import ContentSourceSettings


@component(name="content_sources.provider_factory")
class DelegatedSourceFactory(ContentSourceFactory):
    def __init__(self, settings: ContentSourceSettings):
        self.settings = settings

    def discovery(self, account: Account, tokens: DelegatedTokenSource):
        adapter = GoogleDriveDiscovery if account.provider == "google_drive" else GraphDiscovery
        return adapter(account, tokens, **self.settings.transport_options())

    def source(self, scope: SourceScope, tokens: DelegatedTokenSource):
        options = self.settings.transport_options()
        if scope.account.provider == "google_drive":
            return GoogleDriveSource(scope, tokens, **options)
        adapter = {"onedrive": OneDriveSource, "sharepoint": SharePointSource}[scope.account.provider]
        return adapter(
            scope, tokens, **options, download_hosts=frozenset(self.settings.microsoft_download_hosts)
        )
