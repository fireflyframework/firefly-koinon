# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Collect the exact object versions actually hydrated by one authorized Canon part read."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from koinon_storage.cloud import ObjectIntegrityError

_capture: ContextVar[PartArtifactCapture | None] = ContextVar("canon_recorded_part_artifacts", default=None)


@dataclass
class PartArtifactCapture:
    lineage: object
    owner: object
    references: list

    def finish(self, part, kind):
        hashes = [part.raw_sha256, part.normalized_sha256]
        if kind == "page":
            hashes.append(part.input_sha256)
        elif kind != "chunk":
            raise ObjectIntegrityError("Unsupported recorded part kind")
        if [ref.sha256 for ref in self.references] != hashes or len(
            {ref.key for ref in self.references}
        ) != len(hashes):
            raise ObjectIntegrityError("Historical read did not verify its complete artifact set")
        return tuple(self.references)


@contextmanager
def collect_part_artifacts(lineage):
    capture = PartArtifactCapture(lineage, asyncio.current_task(), [])
    token = _capture.set(capture)
    try:
        yield capture
    finally:
        _capture.reset(token)


def observe_artifact(lineage, reference):
    captured = _capture.get()
    if captured is None:
        return
    if captured.owner is not asyncio.current_task() or captured.lineage is not lineage:
        raise ObjectIntegrityError("Artifact verification belongs to another recorded read")
    if reference is None or reference.version_kind != "s3_version" or len(captured.references) >= 3:
        raise ObjectIntegrityError("Historical reads require an exact bounded set of S3 versions")
    captured.references.append(reference)
