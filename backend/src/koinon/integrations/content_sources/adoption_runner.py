# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Run the isolated historical folder verifier under its dedicated service identity."""

import asyncio
import errno
import os
import pwd
import signal
import socket
import stat
from contextlib import AsyncExitStack, contextmanager
from pathlib import Path

from pyfly.core import Config

from koinon.integrations.content_sources.adoption_postgres import FolderVerifierRecords
from koinon.integrations.content_sources.adoption_socket import _peer_uid
from koinon.integrations.content_sources.adoption_verification import (
    NativeFolderVerification,
    PausedFolderVerification,
)
from koinon.integrations.content_sources.folder_operation_verifier import (
    FolderOperationRecords,
    FolderOperationVerification,
)
from koinon.integrations.content_sources.folder_upgrade_worker_socket import WorkerVerificationSocket
from koinon.integrations.content_sources.paused_verification_records import PausedVerificationRecords
from koinon.integrations.content_sources.paused_verification_socket import (
    DEFAULT_PAUSED_SOCKET,
    PausedVerificationSocket,
)
from koinon.operations.configuration import storage_fields
from koinon.storage.retained_originals import ManagedRetentionResource


def _retention():
    settings: dict[str, str | int] = {
        key: os.environ["KOINON_" + alias]
        for key, alias in storage_fields()["retained-originals"].items()
        if "KOINON_" + alias in os.environ
    }
    for key in ("request_timeout_seconds", "max_object_bytes"):
        if key in settings:
            settings[key] = int(settings[key])
    return ManagedRetentionResource(
        Config(
            {"koinon": {"process": {"role": "folder_verifier"}, "storage": {"retained-originals": settings}}}
        )
    )


def _notify(state):
    target = os.environ.get("NOTIFY_SOCKET")
    if target:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as channel:
            channel.sendto(state.encode(), "\0" + target[1:] if target.startswith("@") else target)


@contextmanager
def _listener(path: Path):
    directory = path.parent.lstat()
    if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.geteuid() or directory.st_mode & 0o022:
        raise PermissionError("Verifier runtime directory must be private to its service owner")
    try:
        old = path.lstat()
    except FileNotFoundError:
        old = None
    if old is not None:
        if not stat.S_ISSOCK(old.st_mode) or old.st_uid != os.geteuid():
            raise PermissionError("Unexpected entry at the verifier socket path")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(1)
            if probe.connect_ex(str(path)) != errno.ECONNREFUSED:
                raise RuntimeError("The verifier socket is already in use")
        if not os.path.samestat(old, path.lstat()):
            raise RuntimeError("The verifier socket changed during startup")
        path.unlink()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(path))
        own = path.lstat()
        try:
            path.chmod(0o660)
            listener.listen(8)
            listener.setblocking(False)
            yield listener
        finally:
            if path.exists() and os.path.samestat(own, path.lstat()):
                path.unlink()


async def _require_observer(path: str, expected_uid: int) -> None:
    async with asyncio.timeout(2):
        _, writer = await asyncio.open_unix_connection(path)
        try:
            if _peer_uid(writer.get_extra_info("socket")) != expected_uid:
                raise PermissionError("The configured provider observer has an unexpected peer identity")
        finally:
            writer.close()
            await writer.wait_closed()


def worker_verification_socket(records, retention, observer, *, peer_uid: int, slots: asyncio.Semaphore):
    operations = FolderOperationVerification(FolderOperationRecords(records), retention, observer)
    return WorkerVerificationSocket(
        NativeFolderVerification(records, retention, observer),
        verify_operation=operations.verify,
        peer_uid=peer_uid,
        slots=slots,
    )


async def run():
    from koinon.integrations.content_sources.provider_observation import configured_observer

    prefix = "KOINON_FOLDER_VERIFIER_"
    records = FolderVerifierRecords(
        *(
            os.environ[prefix + key]
            for key in ("DATABASE_URL", "DATABASE_ROLE", "CANON_DATABASE_URL", "CANON_DATABASE_ROLE")
        )
    )
    retention = _retention()
    path = Path(os.environ.get(prefix + "SOCKET", "/run/koinon-folder-verifier/verify.sock"))
    peer_uid = pwd.getpwnam(os.environ.get(prefix + "PEER_USER", "koinon-worker")).pw_uid
    if not path.is_absolute() or peer_uid in {0, os.geteuid()} or os.geteuid() == 0:
        raise ValueError("The folder verifier requires distinct unprivileged service accounts")
    observer = configured_observer()
    slots = asyncio.Semaphore(2)
    endpoint = worker_verification_socket(records, retention, observer, peer_uid=peer_uid, slots=slots)
    paused_endpoint = None
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        await records.ready()
        await retention.open_reader()
        await _require_observer(observer.path, observer.expected_uid)
        api_uid = pwd.getpwnam(os.environ.get("KOINON_PAUSED_FOLDER_VERIFIER_PEER_USER", "koinon")).pw_uid
        paused_path = Path(os.environ.get("KOINON_PAUSED_FOLDER_VERIFIER_SOCKET", DEFAULT_PAUSED_SOCKET))
        if (
            api_uid in {0, peer_uid, os.geteuid(), observer.expected_uid}
            or not paused_path.is_absolute()
            or paused_path.parent.resolve() == path.parent.resolve()
        ):
            raise ValueError("Paused verification requires a separate API identity and runtime directory")
        paused_records = PausedVerificationRecords(records)
        await paused_records.ready()
        paused_endpoint = PausedVerificationSocket(
            PausedFolderVerification(paused_records, retention, observer), peer_uid=api_uid, slots=slots
        )
        async with AsyncExitStack() as stack:
            for address, server in ((path, endpoint), (paused_path, paused_endpoint)):
                listener = stack.enter_context(_listener(address))
                await stack.enter_async_context(
                    await asyncio.start_unix_server(server.handle, sock=listener, limit=1024, backlog=8)
                )
            _notify("READY=1")
            await stop.wait()
            _notify("STOPPING=1")
    finally:
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(sig)
        if paused_endpoint is not None:
            await asyncio.gather(endpoint.drain(), paused_endpoint.drain())
        else:
            await endpoint.drain()
        try:
            await retention.close()
        finally:
            await records.close()


if __name__ == "__main__":
    asyncio.run(run())
