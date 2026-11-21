# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Check the effective isolated folder executor profile before the supervisor grants a lease."""

import asyncio
import hashlib
import json
import sys
import time
from pathlib import Path

from pyfly.data.relational.datasource_registry import DataSourceRegistry

from koinon.integrations.content_sources.database_topology import database_challenge, native_login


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
            async with asyncio.timeout(20), self.primary.engine.begin() as primary:
                pid, key = await database_challenge(primary)
                if key is None:
                    raise ValueError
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
                    if await process.wait() != 0:
                        raise ValueError
                finally:
                    if process.returncode is None:
                        process.kill()
                        await process.wait()
            if profile_digest(environment) != revision:
                raise ValueError
            self._validated, self._expires = revision, time.monotonic() + 60
        except Exception:
            raise ValueError(
                "The claimed file profile must use restricted roles on the same PostgreSQL database."
            ) from None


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


if __name__ == "__main__":
    raise SystemExit(0 if asyncio.run(probe(int(sys.argv[1]), int(sys.argv[2]))) else 1)
