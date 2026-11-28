# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Check the effective isolated folder executor profile before the supervisor grants a lease."""

import asyncio
import hashlib
import json
import sys
import time
from enum import IntEnum
from pathlib import Path

from pyfly.data.relational.datasource_registry import DataSourceRegistry

from koinon.integrations.content_sources.database_topology import (
    FolderDatabaseTimeout,
    FolderDatabaseUnavailable,
    check_with_timeout_recovery,
    database_challenge,
    database_check,
    native_login,
)


class ProbeStatus(IntEnum):
    VERIFIED = 0
    REJECTED = 10
    TIMED_OUT = 11
    UNAVAILABLE = 12


def profile_digest(environment: dict[str, str]) -> bytes:
    digest = hashlib.sha256(json.dumps(environment, sort_keys=True).encode())
    if path := environment.get("KOINON_CONFIG_FILE"):
        with Path(path).open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.digest()


class FolderClaimedProfileCheck:
    def __init__(self, datasources: DataSourceRegistry):
        self.primary = datasources.get("primary")
        self._validated: bytes | None = None
        self._expires = 0.0

    async def check(self, environment: dict[str, str]) -> None:
        try:
            revision = profile_digest(environment)
            if revision == self._validated and time.monotonic() < self._expires:
                return
            self._validated = None
            await check_with_timeout_recovery(lambda: self._check_once(environment))
            if profile_digest(environment) != revision:
                raise ValueError("The claimed file profile changed during verification.")
            self._validated, self._expires = revision, time.monotonic() + 60
        except OSError:
            raise ValueError("The claimed file profile is unavailable.") from None

    async def _check_once(self, environment: dict[str, str]) -> None:
        async with asyncio.timeout(20), self.primary.engine.begin() as primary:
            pid, key = await database_challenge(primary)
            if key is None:
                raise FolderDatabaseUnavailable()
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                "-B",
                "-m",
                "koinon.integrations.content_sources.child_database_topology",
                str(pid),
                str(key),
                env=environment,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                status = await process.wait()
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
            if status == ProbeStatus.REJECTED:
                raise ValueError(
                    "The claimed file profile must use restricted roles on the same PostgreSQL database."
                )
            if status == ProbeStatus.TIMED_OUT:
                raise FolderDatabaseTimeout()
            if status != ProbeStatus.VERIFIED:
                raise FolderDatabaseUnavailable()


async def probe(pid: int, key: int) -> bool:
    from importlib.util import find_spec

    from pyfly.core import Config

    from koinon.integrations.content_sources.database_topology import verify_folder_databases
    from koinon.integrations.content_sources.process_readiness import (
        SourceProcessIdentity,
        verify_source_process,
    )
    from koinon.integrations.content_sources.settings import ContentSourceSettings
    from koinon.operations.configuration import environment_configuration
    from koinon.operations.process import proof_identities

    config = Config(environment_configuration())
    if not config.bind(ContentSourceSettings).synchronization_enabled:
        return False
    if not config.get("koinon.knowledge.enabled", True):
        return False
    username = proof_identities(config)["claimed"]
    registry = DataSourceRegistry.for_config(config)
    try:
        # Claimed native settings fix these two ordinary datasource names for the isolated process.
        sources = [
            registry.get(name)
            for name, package in (("canon", "flycanon"), ("structured", "flyquery"))
            if find_spec(package) is not None
        ]
        async with registry.get("primary").engine.begin() as primary:
            await verify_source_process(primary, SourceProcessIdentity("claimed", username))
            if not sources or await native_login(primary, pid, key) != username:
                return False
            await verify_folder_databases(primary, sources)
            return True
    finally:
        await registry.close()


async def probe_status(pid: int, key: int) -> ProbeStatus:
    try:
        verified = await database_check(lambda: probe(pid, key))
        return ProbeStatus.VERIFIED if verified else ProbeStatus.REJECTED
    except FolderDatabaseTimeout:
        return ProbeStatus.TIMED_OUT
    except FolderDatabaseUnavailable:
        return ProbeStatus.UNAVAILABLE
    except ValueError:
        return ProbeStatus.REJECTED
    except Exception:
        return ProbeStatus.UNAVAILABLE


if __name__ == "__main__":
    raise SystemExit(asyncio.run(probe_status(int(sys.argv[1]), int(sys.argv[2]))))
