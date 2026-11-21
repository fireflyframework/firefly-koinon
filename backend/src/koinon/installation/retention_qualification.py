# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Qualify a worker's retained-original route with a single reserved synthetic object."""

from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID

from koinon_storage.retention import OriginalIdentity, RetainedVersion, RetentionUnavailable

from koinon.knowledge.bulk.retained_originals import RetentionResource

_PROBE_BYTES = b"Koinon retained source storage qualification v1\n"


@dataclass(frozen=True, slots=True)
class RetentionQualification:
    route_sha256: str
    reference: RetainedVersion
    created_now: bool


async def qualify_retention(
    resource: RetentionResource,
    operation_id: UUID,
    route_sha256: str,
    *,
    create: bool = False,
    reference: RetainedVersion | None = None,
) -> RetentionQualification:
    """Create once after a durable reservation, or check the same object after a restart.

    An absent reference on a retry means the original upload response may have been lost.
    Only a successful new upload proves current write access.
    """
    if create and reference is not None:
        raise ValueError("A retained qualification reference already exists")
    route, store = await resource.open()
    if route != route_sha256:
        raise RetentionUnavailable("The reserved retention route has changed")
    original = OriginalIdentity(
        operation_id, "installation/retention-check-v1", len(_PROBE_BYTES), sha256(_PROBE_BYTES).hexdigest()
    )
    if create:
        reference = await store.create(original, _PROBE_BYTES)
    elif reference is None:
        reference = await store.recover(original)
    # The port authenticates the exact version, checksum and hold while reading.
    content = await store.read(original, reference, max_bytes=original.size)
    if content != _PROBE_BYTES:
        raise RetentionUnavailable("The retained qualification object has changed")
    return RetentionQualification(route, reference, create)
