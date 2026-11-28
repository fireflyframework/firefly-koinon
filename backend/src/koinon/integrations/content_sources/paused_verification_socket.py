# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Authenticated API-to-verifier transport for a single database-issued paused challenge."""

import asyncio
import os
import pwd
from pathlib import Path
from uuid import UUID

from koinon.integrations.content_sources.adoption_socket import BoundedVerificationSocket, request_frame
from koinon.integrations.content_sources.adoption_work import PausedVerificationWork

DEFAULT_PAUSED_SOCKET = "/run/koinon-paused-folder-verifier/verify.sock"


class PausedVerificationClient:
    def __init__(self, path: str, *, expected_uid: int):
        self.path, self.expected_uid = path, expected_uid

    async def verify(self, challenge_id: UUID, object_id: str) -> bool:
        if not isinstance(challenge_id, UUID):
            return False
        try:
            work = PausedVerificationWork(str(challenge_id), object_id)
        except ValueError:
            return False
        return await request_frame(self.path, self.expected_uid, work, timeout=119) == b"verified\n"


def configured_paused_verifier() -> PausedVerificationClient:
    uid = pwd.getpwnam(os.environ.get("KOINON_FOLDER_VERIFIER_USER", "koinon-verifier")).pw_uid
    path = os.environ.get("KOINON_PAUSED_FOLDER_VERIFIER_SOCKET", DEFAULT_PAUSED_SOCKET)
    if uid in {0, os.geteuid()} or not Path(path).is_absolute():
        raise ValueError("Paused verification needs a separate verifier identity and an absolute socket path")
    return PausedVerificationClient(path, expected_uid=uid)


class ConfiguredPausedVerifier:
    async def verify(self, challenge_id: UUID, object_id: str) -> bool:
        try:
            client = configured_paused_verifier()
        except (KeyError, OSError, ValueError):
            return False
        return await client.verify(challenge_id, object_id)


class PausedVerificationSocket(BoundedVerificationSocket):
    def __init__(self, service, *, peer_uid: int, slots: asyncio.Semaphore | None = None):
        async def respond(request):
            work = PausedVerificationWork(**request)
            return b"verified\n" if await service.verify(work) else b"unavailable\n"

        super().__init__(
            respond,
            peer_uid=peer_uid,
            slots=slots if slots is not None else asyncio.Semaphore(2),
            timeout=115,
        )
