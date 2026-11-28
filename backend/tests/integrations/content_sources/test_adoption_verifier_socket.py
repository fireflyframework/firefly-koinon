# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0

import asyncio
import json
import os
from dataclasses import asdict

from koinon.integrations.content_sources.adoption_work import AdoptionWork


async def test_socket_attests_identity_only_and_denies_other_peers(tmp_path, monkeypatch):
    from koinon.integrations.content_sources.adoption_socket import AdoptionClient, AdoptionSocket

    work = AdoptionWork("tenant", "run", "work", "observation", "worker", 1)
    calls = []

    class Service:
        async def verify_work(self, request):
            calls.append(request)
            return "settled"

    monkeypatch.chdir(tmp_path)
    path = "verifier.sock"
    endpoint = AdoptionSocket(Service(), peer_uid=os.getuid())
    server = await asyncio.start_unix_server(endpoint.handle, path=path, limit=1024)
    async with server:
        client = AdoptionClient(path, expected_uid=os.getuid())
        assert await client.verify_work(work) == "settled"
        assert calls == [work]
        for bad in ({**asdict(work), "sha256": "a" * 64}, {**asdict(work), "job_attempt": True}):
            reader, writer = await asyncio.open_unix_connection(path)
            writer.write(json.dumps(bad).encode() + b"\n")
            await writer.drain()
            assert await reader.readline() == b"unavailable\n"
            writer.close()
            await writer.wait_closed()
        assert calls == [work]
        assert await AdoptionClient(path, expected_uid=os.getuid() + 1).verify_work(work) == "unavailable"
        endpoint.peer_uid = os.getuid() + 1
        assert await client.verify_work(work) == "unavailable"
        assert calls == [work]


def test_listener_recovers_only_its_own_stale_socket(tmp_path, monkeypatch):
    import socket
    import stat
    from pathlib import Path

    import pytest

    from koinon.integrations.content_sources.adoption_runner import _listener

    monkeypatch.chdir(tmp_path)
    path = Path("verify.sock")
    path.symlink_to("elsewhere")
    with pytest.raises(PermissionError), _listener(path):
        pass
    path.unlink()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
        stale.bind(str(path))
    with _listener(path):
        assert stat.S_IMODE(path.stat().st_mode) == 0o660
        with pytest.raises(RuntimeError, match="already in use"), _listener(path):
            pass
    assert not path.exists()


def test_readiness_notifies_local_service_manager(tmp_path, monkeypatch):
    import socket

    from koinon.integrations.content_sources.adoption_runner import _notify

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NOTIFY_SOCKET", "notify.sock")
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as manager:
        manager.bind("notify.sock")
        manager.settimeout(1)
        for state in ("READY=1", "STOPPING=1"):
            _notify(state)
            assert manager.recv(64).decode() == state


async def test_startup_requires_the_configured_observer_peer_without_a_work_request(tmp_path, monkeypatch):
    import pytest

    from koinon.integrations.content_sources.adoption_runner import _require_observer

    monkeypatch.chdir(tmp_path)
    closed = asyncio.Queue()

    async def accept(reader, writer):
        try:
            closed.put_nowait(await reader.read())
        finally:
            writer.close()
            await writer.wait_closed()

    path = "observer.sock"
    with pytest.raises(FileNotFoundError):
        await _require_observer(path, os.getuid())
    async with await asyncio.start_unix_server(accept, path):
        await _require_observer(path, os.getuid())
        assert await asyncio.wait_for(closed.get(), timeout=2) == b""
        with pytest.raises(PermissionError):
            await _require_observer(path, os.getuid() + 1)
        assert await asyncio.wait_for(closed.get(), timeout=2) == b""


async def test_service_releases_its_resources_if_the_observer_is_unavailable(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    import pytest

    from koinon.integrations.content_sources import adoption_runner, provider_observation

    records = SimpleNamespace(ready=AsyncMock(), close=AsyncMock())
    retention = SimpleNamespace(open_reader=AsyncMock(), close=AsyncMock())
    observer = SimpleNamespace(path="absent.sock", expected_uid=1012)
    notify = Mock()
    path = tmp_path / "verify.sock"
    for key in ("DATABASE_URL", "DATABASE_ROLE", "CANON_DATABASE_URL", "CANON_DATABASE_ROLE"):
        monkeypatch.setenv("KOINON_FOLDER_VERIFIER_" + key, "fixture")
    monkeypatch.setenv("KOINON_FOLDER_VERIFIER_SOCKET", str(path))
    monkeypatch.setattr(adoption_runner, "FolderVerifierRecords", lambda *args: records)
    monkeypatch.setattr(adoption_runner, "_retention", lambda: retention)
    monkeypatch.setattr(adoption_runner, "_notify", notify)
    monkeypatch.setattr(adoption_runner.os, "geteuid", lambda: 1010)
    monkeypatch.setattr(adoption_runner.pwd, "getpwnam", lambda _: SimpleNamespace(pw_uid=1011))
    monkeypatch.setattr(provider_observation, "configured_observer", lambda: observer)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileNotFoundError):
        await asyncio.wait_for(adoption_runner.run(), timeout=2)
    assert not path.exists()
    notify.assert_not_called()
    records.close.assert_awaited_once()
    retention.close.assert_awaited_once()
