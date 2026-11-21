# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""The verifier sends only leased identities to its isolated provider observer."""

import asyncio
import base64
import os
from uuid import uuid4

import pytest
from provider_http_fixture import PDF, Entry
from provider_http_fixture import provider_http as provider_http
from test_provider_observation import EXPECTED_SHA, authority
from test_provider_observation import socket_dir as socket_dir

from koinon.integrations.content_sources.folder_upgrade_worker_socket import OperationVerificationWork
from koinon.integrations.content_sources.provider_observation import (
    ObservationUnavailable,
    ProviderObservationClient,
    ProviderObservationSocket,
)
from koinon.integrations.content_sources.provider_observation_host import DelegatedProviderObservation
from koinon.integrations.content_sources.settings import ContentSourceSettings


@pytest.mark.parametrize("provider", ["google_drive", "sharepoint"])
async def test_operation_observer_rechecks_the_leased_identity_after_folder_download(
    provider_http, socket_dir, provider
):
    work = OperationVerificationWork(str(uuid4()), "row", 7)
    settings = ContentSourceSettings(master_key=base64.urlsafe_b64encode(os.urandom(32)).decode())
    row = authority(settings, provider)
    provider_http.put(Entry("file", "read.pdf", "selected", PDF, b"abc", "v1"))

    class Lease:
        reads = 0
        expire_on = 4

        async def candidate(self, identity):
            self.reads += 1
            return row if identity == work and self.reads < self.expire_on else None

    lease = Lease()
    service = DelegatedProviderObservation(lease, provider_http, settings)
    endpoint = ProviderObservationSocket(service, peer_uid=os.getuid())
    path = str(socket_dir / "operation.sock")
    async with await asyncio.start_unix_server(endpoint.handle, path, limit=1024):
        client = ProviderObservationClient(path, expected_uid=os.getuid())
        observed = await client.observe(work)
        assert (observed.item_id, observed.sha256, observed.size) == ("file", EXPECTED_SHA, 3)
        with pytest.raises(ObservationUnavailable):
            await client.observe(work)
    assert lease.reads == 4


@pytest.mark.parametrize(
    ("failure", "result"),
    [
        ("access_denied", "denied"),
        ("throttled", "retryable"),
        ("version_changed", "changed"),
    ],
)
async def test_only_operation_verifiers_receive_classified_provider_failure(socket_dir, failure, result):
    from koinon.integrations.content_sources.adoption_work import PausedVerificationWork
    from koinon.integrations.content_sources.errors import SourceError
    from koinon.integrations.content_sources.provider_observation import OperationObservationFailure

    class UnavailableProvider:
        async def observe(self, work):
            raise SourceError(failure)

    work = OperationVerificationWork(str(uuid4()), "pinned", 2)
    endpoint = ProviderObservationSocket(UnavailableProvider(), peer_uid=os.getuid())
    path = str(socket_dir / "reason.sock")
    async with await asyncio.start_unix_server(endpoint.handle, path, limit=1024):
        client = ProviderObservationClient(path, expected_uid=os.getuid())
        with pytest.raises(OperationObservationFailure) as observed:
            await client.observe(work)
        assert observed.value.result == result
        with pytest.raises(ObservationUnavailable) as previous:
            await client.observe(PausedVerificationWork(work.operation_id, work.object_id))
        assert type(previous.value) is ObservationUnavailable
