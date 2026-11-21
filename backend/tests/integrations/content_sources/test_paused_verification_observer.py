# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A paused challenge asks the credential host for one live observation by identity."""

import asyncio
import base64
import os
from uuid import uuid4

import pytest
from provider_http_fixture import PDF, Entry
from provider_http_fixture import provider_http as provider_http
from test_provider_observation import EXPECTED_SHA, authority
from test_provider_observation import socket_dir as socket_dir

from koinon.integrations.content_sources.provider_observation import (
    ObservationUnavailable,
    ProviderObservationClient,
    ProviderObservationSocket,
)
from koinon.integrations.content_sources.provider_observation_host import DelegatedProviderObservation
from koinon.integrations.content_sources.settings import ContentSourceSettings


@pytest.mark.parametrize("provider", ["google_drive", "sharepoint"])
async def test_challenge_observes_live_scoped_provider_and_rechecks_approval(
    provider_http, socket_dir, provider
):
    from koinon.integrations.content_sources.adoption_work import PausedVerificationWork

    work = PausedVerificationWork(str(uuid4()), "object")
    settings = ContentSourceSettings(master_key=base64.urlsafe_b64encode(os.urandom(32)).decode())
    row = authority(settings, provider)
    provider_http.put(Entry("file", "read.pdf", "selected", PDF, b"abc", "v1"))

    class Candidates:
        remaining = 2

        async def candidate(self, identity):
            self.remaining -= 1
            return row if self.remaining >= 0 and identity == work else None

    candidates = Candidates()
    service = DelegatedProviderObservation(candidates, provider_http, settings)
    endpoint = ProviderObservationSocket(service, peer_uid=os.getuid())
    path = str(socket_dir / "paused-observer.sock")
    async with await asyncio.start_unix_server(endpoint.handle, path, limit=1024):
        client = ProviderObservationClient(path, expected_uid=os.getuid())
        observed = await client.observe(work)
        assert (observed.sha256, observed.size, observed.item_id) == (EXPECTED_SHA, 3, "file")
        candidates.remaining = 1
        with pytest.raises(ObservationUnavailable):
            await client.observe(work)
        assert candidates.remaining == -1
