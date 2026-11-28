# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Authorized source-file observations at the primary transaction boundary."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple, Protocol

from pyfly.kernel import ConflictException

from koinon.integrations.content_sources.dtos import RemoteItem
from koinon.integrations.content_sources.export_formats import ProcessingMode

if TYPE_CHECKING:
    from koinon.integrations.content_sources.sync_runs import SourceRunLease
    from koinon.knowledge.bulk.ports import SourceIntakeAdmission


class FileCapture(NamedTuple):
    connection_id: str
    item: RemoteItem
    mode: ProcessingMode
    filename: str
    export_mime: str | None


class FileIntakeRecords(Protocol):
    async def capture(self, admission: SourceIntakeAdmission, execution: SourceRunLease) -> FileCapture: ...

    async def batch_item(
        self, admission: SourceIntakeAdmission, execution: SourceRunLease, batch_id: str
    ) -> tuple[str, int, str | None]: ...


def changed():
    return ConflictException("Source original or intake identity changed", code="SOURCE_INTAKE_CHANGED")
