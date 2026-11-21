# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A private per-child socket carries fresh, admission-bound permission decisions."""

import asyncio
import hmac
import json
import os
import socket
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict
from hashlib import sha256

from koinon.knowledge.bulk.ports import BulkLease, SourceExecutionAuthority, SourceIntakeAdmission

SOURCE_AUTHORITY_FD = "KOINON_SOURCE_AUTHORITY_FD"
_NONCE_BYTES = 16
_REQUEST_BYTES = _NONCE_BYTES + sha256().digest_size
_TIMEOUT = 30


def decision_key(admission: SourceIntakeAdmission, lease: BulkLease) -> bytes:
    identity = ["source-authority-v1", lease.job_id, lease.item_id, lease.worker_id, lease.attempt]
    payload = json.dumps([identity, asdict(admission)], sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode()).digest()


class ClaimedSourceAuthority(SourceExecutionAuthority):
    def __init__(self):
        self._lock = asyncio.Lock()

    async def permitted(self, admission, lease) -> bool:
        descriptor = os.environ.get(SOURCE_AUTHORITY_FD)
        if descriptor is None:
            return False
        try:
            async with asyncio.timeout(_TIMEOUT), self._lock:
                with socket.fromfd(int(descriptor), socket.AF_UNIX, socket.SOCK_DGRAM) as child:
                    child.setblocking(False)
                    loop = asyncio.get_running_loop()
                    request = os.urandom(_NONCE_BYTES) + decision_key(admission, lease)
                    await loop.sock_sendall(child, request)
                    response = await loop.sock_recv(child, _REQUEST_BYTES + 2)
                    return hmac.compare_digest(response, request + b"1")
        except (OSError, ValueError, OverflowError, TimeoutError):
            return False


async def _serve(server: socket.socket, current: Callable[[], Awaitable[bytes | None]]) -> None:
    loop = asyncio.get_running_loop()
    while True:
        request = await loop.sock_recv(server, _REQUEST_BYTES + 1)
        if len(request) != _REQUEST_BYTES:
            return
        allowed = False
        try:
            async with asyncio.timeout(_TIMEOUT):
                expected = await current()
                allowed = expected is not None and hmac.compare_digest(request[_NONCE_BYTES:], expected)
        except Exception:
            # Provider and database errors deny. No provider details cross the process boundary.
            pass
        await loop.sock_sendall(server, request + (b"1" if allowed else b"0"))


@asynccontextmanager
async def source_authority_channel(current: Callable[[], Awaitable[bytes | None]]):
    server, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    with server, child:
        server.setblocking(False)
        descriptor = child.fileno()
        responder = asyncio.create_task(_serve(server, current))
        try:
            yield {SOURCE_AUTHORITY_FD: str(descriptor)}, (descriptor,)
        finally:
            responder.cancel()
            await asyncio.gather(responder, return_exceptions=True)
