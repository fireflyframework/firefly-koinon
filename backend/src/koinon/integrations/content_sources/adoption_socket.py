# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bounded identity-only requests between the scheduler and the isolated verifier."""

import asyncio
import ctypes
import json
import logging
import os
import pwd
import socket
import struct
import sys
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from typing import Literal, cast

from pyfly.container import component

from koinon.integrations.content_sources.adoption_work import AdoptionWork, FolderAdoptionVerifier

_log = logging.getLogger(__name__)
_RESULTS = (b"settled\n", b"replace\n", b"metadata\n", b"unavailable\n")
Result = Literal["settled", "replace", "metadata", "unavailable"]


def _peer_uid(connection):
    if connection is not None and connection.family == socket.AF_UNIX:
        if sys.platform == "linux":
            data = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
            return struct.unpack("3i", data)[1]
        if sys.platform == "darwin":
            uid, gid = ctypes.c_uint(), ctypes.c_uint()
            if ctypes.CDLL(None).getpeereid(connection.fileno(), ctypes.byref(uid), ctypes.byref(gid)) == 0:
                return uid.value
    return None


def _strict_object(pairs):
    mapping = dict(pairs)
    if len(mapping) != len(pairs):
        raise ValueError("Duplicate verifier request field")
    return mapping


async def request_frame(path, expected_uid, work, *, timeout: float) -> bytes:
    try:
        async with asyncio.timeout(timeout):
            reader, writer = await asyncio.open_unix_connection(path, limit=64)
            try:
                if _peer_uid(writer.get_extra_info("socket")) != expected_uid:
                    return b"unavailable\n"
                writer.write(json.dumps(asdict(work), separators=(",", ":")).encode() + b"\n")
                await writer.drain()
                return await reader.readline()
            finally:
                writer.close()
                await writer.wait_closed()
    except (OSError, TimeoutError, ValueError):
        return b"unavailable\n"


class AdoptionClient(FolderAdoptionVerifier):
    def __init__(self, path: str, *, expected_uid: int):
        self.path, self.expected_uid = path, expected_uid

    async def verify_work(self, work: AdoptionWork) -> Result:
        response = await request_frame(self.path, self.expected_uid, work, timeout=150)
        if response in _RESULTS:
            return cast(Result, response.decode("ascii").strip())
        return "unavailable"


@component(name="content_sources.folder_verifier_client")
class ConfiguredAdoptionClient(FolderAdoptionVerifier):
    async def verify_work(self, work: AdoptionWork) -> Result:
        try:
            uid = pwd.getpwnam(os.environ.get("KOINON_FOLDER_VERIFIER_USER", "koinon-verifier")).pw_uid
        except KeyError:
            return "unavailable"
        path = os.environ.get("KOINON_FOLDER_VERIFIER_SOCKET", "/run/koinon-folder-verifier/verify.sock")
        return await AdoptionClient(path, expected_uid=uid).verify_work(work)


class BoundedVerificationSocket:
    def __init__(
        self,
        respond: Callable[[dict], Awaitable[bytes]],
        *,
        peer_uid: int,
        slots: asyncio.Semaphore,
        timeout: float,
    ):
        self.respond, self.peer_uid, self.timeout = respond, peer_uid, timeout
        self._slots = slots
        self._active: set[asyncio.Task] = set()

    async def drain(self):
        if self._active:
            _, pending = await asyncio.wait(self._active.copy(), timeout=5)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        task = asyncio.current_task()
        if task is not None:
            self._active.add(task)
        result = b"unavailable\n"
        try:
            if _peer_uid(writer.get_extra_info("socket")) == self.peer_uid and not self._slots.locked():
                async with self._slots:
                    async with asyncio.timeout(2):
                        frame = await reader.readuntil(b"\n")
                    if len(frame) <= 1024:
                        request = json.loads(frame, object_pairs_hook=_strict_object)
                        async with asyncio.timeout(self.timeout):
                            result = await self.respond(request)
        except (
            OSError,
            TimeoutError,
            ValueError,
            TypeError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
        ):
            pass
        except Exception as error:
            # Exceptions from databases and providers may contain identities or credentials.
            _log.warning("Folder verification unavailable (%s)", type(error).__name__)
        finally:
            try:
                if not writer.is_closing():
                    writer.write(result)
                    async with asyncio.timeout(1):
                        await writer.drain()
            except (OSError, TimeoutError):
                pass
            finally:
                writer.close()
                try:
                    await writer.wait_closed()
                except OSError:
                    pass
                finally:
                    if task is not None:
                        self._active.discard(task)


class AdoptionSocket(BoundedVerificationSocket):
    def __init__(
        self,
        service: FolderAdoptionVerifier,
        *,
        peer_uid: int,
        capacity: int = 2,
        slots: asyncio.Semaphore | None = None,
    ):
        async def respond(request):
            observed = (await service.verify_work(AdoptionWork(**request))).encode() + b"\n"
            return observed if observed in _RESULTS else b"unavailable\n"

        super().__init__(
            respond,
            peer_uid=peer_uid,
            slots=slots if slots is not None else asyncio.Semaphore(capacity),
            timeout=145,
        )
