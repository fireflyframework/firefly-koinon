# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Private operation-bound retention port. Persistence and authorization belong to its caller."""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import UUID

from koinon_storage.cloud import validate_key


class RetentionUnavailable(OSError):
    """Storage did not establish a unique, held version of the expected original."""


class RetentionTransportUnavailable(RetentionUnavailable):
    """The provider could not answer. A previous write may have reached it."""


@dataclass(frozen=True)
class OriginalIdentity:
    operation_id: UUID
    key: str
    size: int
    sha256: str

    @property
    def size_bytes(self) -> int:
        return self.size

    def __post_init__(self):
        if not isinstance(self.operation_id, UUID):
            raise ValueError("Retained originals require a durable operation UUID")
        validate_key(self.key)
        if type(self.size) is not int or not 0 <= self.size <= 256 * 1024**2:
            raise ValueError("Original size exceeds the supported byte range")
        if not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise ValueError("Original identity requires a SHA-256 hex digest")


@dataclass(frozen=True)
class RetainedVersion:
    original: OriginalIdentity
    endpoint: str
    namespace: str
    key: str
    version_id: str


class RetainedOriginals(Protocol):
    async def require_empty(self, original: OriginalIdentity) -> None:
        """Check the exact prospective key before reserving a new write. Never authorizes a rewrite."""
        ...

    async def create(self, original: OriginalIdentity, body: bytes) -> RetainedVersion:
        """Create from verified original bytes only for a newly admitted operation."""
        ...

    async def recover(self, original: OriginalIdentity) -> RetainedVersion:
        """Resolve a previously uncertain write without writing or weakening retention."""
        ...

    async def verify(self, original: OriginalIdentity, reference: RetainedVersion) -> None:
        """Require current integrity and indefinite retention of the exact version, outside SQL."""
        ...

    async def read(self, original: OriginalIdentity, reference: RetainedVersion, *, max_bytes: int) -> bytes:
        """Return only the separately authorized exact original after verifying its actual bytes."""
        ...

    async def create_file(self, original: OriginalIdentity, path: Path) -> RetainedVersion:
        """Stream a verified owned input file under the operation's durable retention."""
        ...

    async def read_file(
        self, original: OriginalIdentity, reference: RetainedVersion, target: Path, *, max_bytes: int
    ) -> None:
        """Write into a new caller-admitted scratch file, removing partial output on failure."""
        ...
