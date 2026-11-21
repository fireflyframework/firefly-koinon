# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""One invocation's exact stored dependencies and the final Canon read fence."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from time import monotonic

from flycanon.core.services.storage.object_store import ObjectStore
from koinon_storage.cloud import ObjectIntegrityError
from koinon_storage.files import StoredObjectReference

from koinon.answers.recorded_source_replay import OriginalPartTarget, hold_part_authority
from koinon.knowledge.source_integrity import unavailable

_reading: ContextVar[HistoricalPartStorage | None] = ContextVar(
    "koinon_requested_historical_part", default=None
)


class HistoricalPartStorage:
    def __init__(self, invocation):
        self.invocation = invocation
        self.target: OriginalPartTarget | None = None
        self.stamp: tuple[int, int] | None = None
        self.originals: str | None = None
        self.authority_epoch: tuple[int, ...] | None = None
        self.storage: tuple[ObjectStore, tuple[StoredObjectReference, ...]] | None = None
        self.deadline: float | None = None

    def observe(self, request, target, occurrences, stamp, authority_epoch):
        self.invocation.check()
        if self.invocation.memory_request != request:
            raise unavailable()
        originals = json.dumps(occurrences, sort_keys=True, separators=(",", ":"))
        if self.target is None:
            self.target, self.stamp, self.originals = target, stamp, originals
            self.authority_epoch = authority_epoch
        elif (target, stamp, originals, authority_epoch) != (
            self.target,
            self.stamp,
            self.originals,
            self.authority_epoch,
        ):
            raise unavailable()

    @contextmanager
    def requested_read(self):
        self.invocation.check()
        token = _reading.set(self if self.target else None)
        try:
            yield
        except ObjectIntegrityError as error:
            if self.target is None:
                raise
            raise unavailable() from error
        finally:
            _reading.reset(token)

    @classmethod
    def for_part(
        cls, *, actor, tenant_id, workspace_id, source_id, source_version_id, extraction_id, source_part_id
    ):
        fence = _reading.get()
        if fence is None:
            return None
        fence.invocation.check()
        source = fence.invocation.memory_request.requested_source
        if fence.target is None or (
            (actor, tenant_id, workspace_id, source_id)
            != (fence.invocation.actor, fence.invocation.tenant, fence.target.workspace, fence.target.source)
            or (source_version_id, extraction_id, source_part_id)
            != (source.source_version_id, source.extraction_id, source.source_part_id)
            or fence.storage is not None
        ):
            raise unavailable()
        return fence

    async def verify_storage(self):
        if self.target is None:
            return
        self.invocation.check()
        if self.storage is None:
            raise unavailable()
        store, references = self.storage
        self.deadline = monotonic() + 30
        until = datetime.now(UTC) + timedelta(minutes=2)
        try:
            for reference in references:
                await store.verify_recorded_version(reference, until=until)
        except Exception as error:
            raise unavailable() from error
        self.invocation.check()

    def check_deadline(self):
        if self.target is not None and (self.deadline is None or monotonic() >= self.deadline):
            raise unavailable()

    @asynccontextmanager
    async def native_fence(self):
        if self.target is None:
            yield
            return
        self.check_deadline()
        if self.stamp is None or self.authority_epoch is None:
            raise unavailable()
        async with hold_part_authority(
            self.invocation.memory_request, self.target, self.stamp, self.authority_epoch
        ):
            yield
