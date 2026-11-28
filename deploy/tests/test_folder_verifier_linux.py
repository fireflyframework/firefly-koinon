# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise both configured worker request types across their Linux service identities."""

import asyncio
import configparser
import grp
import os
import pwd
import select
import subprocess
import sys
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import pytest

UNITS = Path(__file__).resolve().parents[1] / "production"
ROLES = {
    "worker": "folder-verifier-worker.conf",
    "verifier": "folder-verifier.service",
    "observer": "koinon-provider-observer.service",
}
OPERATION_ID = UUID("185a6d5a-e410-4b92-a501-fd1e0d44e75d")


def _unit(role):
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    with (UNITS / ROLES[role]).open() as source:
        parser.read_file(source)
    return parser["Service"]


def _identity(unit):
    return {
        "user": pwd.getpwnam(unit["User"]).pw_uid,
        "group": grp.getgrnam(unit["Group"]).gr_gid,
        "extra_groups": [grp.getgrnam(group).gr_gid for group in unit["SupplementaryGroups"].split()],
    }


def _adoption():
    from koinon.integrations.content_sources.adoption_work import AdoptionWork

    return AdoptionWork("tenant", "run", "work", "observation", "worker", 5)


def _operation():
    from koinon.integrations.content_sources.adoption_work import OperationVerificationWork

    return OperationVerificationWork(str(OPERATION_ID), "workbook", 7)


def _observation():
    from koinon.integrations.content_sources.adoption_verification import ObservedProviderFile

    body = b"socket transport fixture"
    return ObservedProviderFile(
        "google_drive", "subject", None, "drive", "file", "version", 3, sha256(body).hexdigest(), len(body)
    )


async def _run_server(role):
    from koinon.integrations.content_sources.adoption_runner import _listener, _require_observer
    from koinon.integrations.content_sources.folder_upgrade_worker_socket import WorkerVerificationSocket
    from koinon.integrations.content_sources.provider_observation import (
        ProviderObservationSocket,
        configured_observer,
        observer_identities,
    )

    observer_uid, worker_uid, verifier_uid = observer_identities()
    observed_work = []

    class FixtureProvider:
        async def observe(self, work):
            observed_work.append(work)
            return _observation()

    if role == "observer":
        assert os.geteuid() == observer_uid
        endpoint = ProviderObservationSocket(FixtureProvider(), peer_uid=verifier_uid)
        path = os.environ["KOINON_PROVIDER_OBSERVATION_SOCKET"]
    else:
        assert os.geteuid() == verifier_uid
        observer = configured_observer()
        await _require_observer(observer.path, observer.expected_uid)

        class FixtureVerification:
            async def verify_work(self, work):
                return "settled" if await observer.observe(work) == _observation() else "unavailable"

            async def verify_operation(self, work):
                return "verified" if await observer.observe(work) == _observation() else "unavailable"

        service = FixtureVerification()
        endpoint = WorkerVerificationSocket(
            service, verify_operation=service.verify_operation, peer_uid=worker_uid
        )
        path = os.environ["KOINON_FOLDER_VERIFIER_SOCKET"]

    with _listener(Path(path)) as listener:
        async with await asyncio.start_unix_server(endpoint.handle, sock=listener, limit=1024):
            print("ready", flush=True)
            await asyncio.to_thread(sys.stdin.buffer.read, 1)
    if role == "observer":
        assert observed_work == [_adoption(), _operation()]


async def _run_worker():
    from koinon.integrations.content_sources.adoption_socket import ConfiguredAdoptionClient
    from koinon.integrations.content_sources.folder_policy_upgrades import UpgradeClaim
    from koinon.integrations.content_sources.folder_upgrade_worker_socket import ConfiguredOperationVerifier

    assert os.geteuid() == _identity(_unit("worker"))["user"] != 0
    assert await ConfiguredAdoptionClient().verify_work(_adoption()) == "settled"
    claim = UpgradeClaim(OPERATION_ID, "workbook", 7, datetime(2099, 1, 1, tzinfo=UTC))
    client = ConfiguredOperationVerifier()
    assert await client.verify(claim) == "verified"
    os.environ["KOINON_FOLDER_VERIFIER_USER"] = _unit("observer")["User"]
    assert await client.verify(claim) == "unavailable"


@contextmanager
def _server(role, env):
    unit = _unit(role)
    identity = _identity(unit)
    directory = Path(
        env["KOINON_FOLDER_VERIFIER_SOCKET" if role == "verifier" else "KOINON_PROVIDER_OBSERVATION_SOCKET"]
    ).parent
    directory.mkdir()
    os.chown(directory, identity["user"], identity["group"])
    directory.chmod(int(unit["RuntimeDirectoryMode"], 8))
    with subprocess.Popen(
        [sys.executable, __file__, role], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, **identity
    ) as process:
        try:
            assert select.select([process.stdout], [], [], 40)[0], f"{role} startup timed out"
            assert process.stdout.readline() == b"ready\n", f"{role} failed to start"
            yield
        finally:
            process.stdin.close()
            try:
                status = process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
            finally:
                os.chown(directory, os.geteuid(), os.getegid())
        assert status == 0, f"{role} exited with status {status}"


@pytest.mark.skipif(
    os.environ.get("KOINON_LINUX_FOLDER_TRANSPORT") != "1", reason="isolated Linux qualification"
)
def test_configured_worker_and_verifier_reach_their_authenticated_linux_peers():
    assert sys.platform == "linux" and os.geteuid() == 0, "Use a disposable root-run Linux test environment"
    with TemporaryDirectory(prefix="koinon-peers-", dir="/tmp") as root:
        directory = Path(root)
        directory.chmod(0o711)
        env = {
            "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
            "PYTHONDONTWRITEBYTECODE": "1",
            "KOINON_FOLDER_VERIFIER_PEER_USER": _unit("worker")["User"],
            "KOINON_FOLDER_VERIFIER_USER": _unit("verifier")["User"],
            "KOINON_PROVIDER_OBSERVATION_USER": _unit("observer")["User"],
            "KOINON_FOLDER_VERIFIER_SOCKET": str(
                directory / _unit("verifier")["RuntimeDirectory"] / "verify.sock"
            ),
            "KOINON_PROVIDER_OBSERVATION_SOCKET": str(
                directory / _unit("observer")["RuntimeDirectory"] / "observe.sock"
            ),
        }
        with _server("observer", env), _server("verifier", env):
            subprocess.run(
                [sys.executable, __file__, "worker"],
                check=True,
                timeout=40,
                env=env,
                **_identity(_unit("worker")),
            )
        assert not Path(env["KOINON_FOLDER_VERIFIER_SOCKET"]).exists()
        assert not Path(env["KOINON_PROVIDER_OBSERVATION_SOCKET"]).exists()


if __name__ == "__main__":
    role = sys.argv[1]
    asyncio.run(_run_worker() if role == "worker" else _run_server(role))
