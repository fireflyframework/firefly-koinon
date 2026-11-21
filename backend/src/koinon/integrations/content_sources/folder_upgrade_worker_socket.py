# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Leased operation requests on the verifier's existing worker-private Unix socket."""

import asyncio
import os
import pwd
from collections.abc import Awaitable, Callable
from pathlib import Path

from koinon.integrations.content_sources.adoption_socket import AdoptionSocket, request_frame
from koinon.integrations.content_sources.adoption_work import (
    OperationVerificationWork as OperationVerificationWork,
)
from koinon.integrations.content_sources.folder_policy_upgrades import UpgradeClaim, VerificationResult

_REPLIES: dict[bytes, VerificationResult] = {
    b"verified\n": "verified",
    b"denied\n": "denied",
    b"changed\n": "changed",
    b"retryable\n": "retryable",
    b"unavailable\n": "unavailable",
}


class OperationVerifierClient:
    def __init__(self, path: str, *, expected_uid: int):
        self.path, self.expected_uid = path, expected_uid

    async def verify(self, claim: UpgradeClaim) -> VerificationResult:
        work = OperationVerificationWork(str(claim.operation_id), claim.object_id, claim.lease)
        response = await request_frame(self.path, self.expected_uid, work, timeout=115)
        return _REPLIES.get(response, "unavailable")


class ConfiguredOperationVerifier:
    async def verify(self, claim: UpgradeClaim) -> VerificationResult:
        try:
            uid = pwd.getpwnam(os.environ.get("KOINON_FOLDER_VERIFIER_USER", "koinon-verifier")).pw_uid
            path = os.environ.get("KOINON_FOLDER_VERIFIER_SOCKET", "/run/koinon-folder-verifier/verify.sock")
            if uid in (0, os.geteuid()) or not Path(path).is_absolute():
                return "unavailable"
            return await OperationVerifierClient(path, expected_uid=uid).verify(claim)
        except (KeyError, OSError, ValueError):
            return "unavailable"


class WorkerVerificationSocket(AdoptionSocket):
    """Both worker request types consume the same authenticated server slots."""

    def __init__(self, service, *, verify_operation, peer_uid: int, slots=None):
        super().__init__(service, peer_uid=peer_uid, slots=slots)
        verify_adoption: Callable[[dict], Awaitable[bytes]] = self.respond

        async def respond(request: dict) -> bytes:
            if "operation_id" not in request:
                return await verify_adoption(request)
            work = OperationVerificationWork(**request)
            async with asyncio.timeout(115):
                result = await verify_operation(work)
            return f"{result}\n".encode("ascii") if result in _REPLIES.values() else b"unavailable\n"

        self.respond = respond
