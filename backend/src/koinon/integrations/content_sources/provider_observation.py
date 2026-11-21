# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Identity-only, mutually authenticated local observations for folder verification."""

import asyncio
import json
import os
import pwd
import re
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path

from koinon.integrations.content_sources.adoption_socket import _peer_uid, _strict_object
from koinon.integrations.content_sources.adoption_verification import AdoptionProvider, ObservedProviderFile
from koinon.integrations.content_sources.adoption_work import (
    AdoptionWork,
    OperationVerificationWork,
    PausedVerificationWork,
    VerificationWork,
)
from koinon.integrations.content_sources.dtos import bounded
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.folder_policy_upgrades import VerificationFailure

MAX_FILE_BYTES = 128 * 1024**2
DEFAULT_SOCKET = "/run/koinon-provider-observer/observe.sock"


class ObservationUnavailable(Exception):
    def __init__(self):
        super().__init__("Provider observation unavailable")


class OperationObservationFailure(ObservationUnavailable):
    def __init__(self, result: VerificationFailure):
        super().__init__()
        self.result: VerificationFailure = result


def _operation_failure(error: SourceError) -> VerificationFailure:
    if error.code in {"access_denied", "reconnect_required"}:
        return "denied"
    if error.code in {"version_changed", "authority_changed", "scope_mismatch"}:
        return "changed"
    if error.code in {"timeout", "transport_error", "throttled", "unavailable"}:
        return "retryable"
    return "unavailable"


def _parse_observation(frame: bytes, *, operation: bool = False) -> ObservedProviderFile:
    data = json.loads(frame, object_pairs_hook=_strict_object)
    if (
        operation
        and isinstance(data, dict)
        and data.keys() == {"result"}
        and data["result"] in ("denied", "changed", "retryable", "unavailable")
    ):
        raise OperationObservationFailure(data["result"])
    observed = ObservedProviderFile(**data)
    if (
        observed.provider not in {"google_drive", "onedrive", "sharepoint"}
        or type(observed.size) is not int
        or not 0 < observed.size <= MAX_FILE_BYTES
        or type(observed.connection_revision) is not int
        or not 0 <= observed.connection_revision <= 2**63 - 1
        or not re.fullmatch(r"[a-f0-9]{64}", observed.sha256)
    ):
        raise ObservationUnavailable()
    for value in (observed.subject, observed.drive_id, observed.item_id, observed.remote_version):
        bounded(value)
    if observed.external_tenant is not None:
        bounded(observed.external_tenant)
    return observed


class ProviderObservationClient:
    def __init__(self, path: str, *, expected_uid: int):
        self.path, self.expected_uid = path, expected_uid

    async def observe(self, work: VerificationWork) -> ObservedProviderFile:
        try:
            async with asyncio.timeout(29):
                reader, writer = await asyncio.open_unix_connection(self.path, limit=32768)
                try:
                    if _peer_uid(writer.get_extra_info("socket")) != self.expected_uid:
                        raise ObservationUnavailable()
                    writer.write(json.dumps(asdict(work), separators=(",", ":")).encode() + b"\n")
                    await writer.drain()
                    return _parse_observation(
                        await reader.readuntil(b"\n"), operation=isinstance(work, OperationVerificationWork)
                    )
                finally:
                    writer.close()
                    await writer.wait_closed()
        except OperationObservationFailure:
            raise
        except Exception:
            raise ObservationUnavailable() from None


def observer_identities() -> tuple[int, int, int]:
    host = pwd.getpwnam(os.environ.get("KOINON_PROVIDER_OBSERVATION_USER", "koinon-provider-observer")).pw_uid
    worker = pwd.getpwnam(os.environ.get("KOINON_FOLDER_VERIFIER_PEER_USER", "koinon-worker")).pw_uid
    verifier = pwd.getpwnam(os.environ.get("KOINON_FOLDER_VERIFIER_USER", "koinon-verifier")).pw_uid
    if len({host, worker, verifier}) != 3 or 0 in {host, worker, verifier}:
        raise ValueError(
            "The provider observer, folder verifier and source worker need separate system users"
        )
    return host, worker, verifier


def configured_observer() -> ProviderObservationClient:
    path = os.environ.get("KOINON_PROVIDER_OBSERVATION_SOCKET", DEFAULT_SOCKET)
    uid, _, verifier = observer_identities()
    if not Path(path).is_absolute() or verifier != os.geteuid():
        raise ValueError("The folder verifier requires a separate provider observer identity")
    return ProviderObservationClient(path, expected_uid=uid)


class ProviderObservationSocket:
    def __init__(self, provider: AdoptionProvider[VerificationWork], *, peer_uid: int):
        self.provider, self.peer_uid = provider, peer_uid
        self._slots = asyncio.Semaphore(2)

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        result = b"null\n"
        try:
            if _peer_uid(writer.get_extra_info("socket")) == self.peer_uid and not self._slots.locked():
                async with self._slots:
                    async with asyncio.timeout(1):
                        frame = await reader.readuntil(b"\n")
                    if len(frame) <= 1024:
                        identifiers = json.loads(frame, object_pairs_hook=_strict_object)
                        if "operation_id" in identifiers:
                            work = OperationVerificationWork(**identifiers)
                        elif "challenge_id" in identifiers:
                            work = PausedVerificationWork(**identifiers)
                        else:
                            work = AdoptionWork(**identifiers)
                        try:
                            async with asyncio.timeout(27):
                                observed = await self.provider.observe(work)
                            result = json.dumps(asdict(observed), separators=(",", ":")).encode() + b"\n"
                        except (OperationObservationFailure, SourceError) as error:
                            if isinstance(work, OperationVerificationWork):
                                reason = (
                                    error.result
                                    if isinstance(error, OperationObservationFailure)
                                    else _operation_failure(error)
                                )
                                result = json.dumps({"result": reason}).encode() + b"\n"
        except Exception:
            # Return the same response for unavailable providers, expired leases and disallowed peers.
            pass
        try:
            writer.write(result)
            async with asyncio.timeout(1):
                await writer.drain()
        except (OSError, TimeoutError):
            pass
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()
