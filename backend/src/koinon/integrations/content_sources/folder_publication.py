# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Folder publication contract and the rules for applying observed provider folders."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from pyfly.kernel import ConflictException

if TYPE_CHECKING:
    from koinon.integrations.content_sources.mapping_v2_dtos import FolderFilePublication
    from koinon.integrations.content_sources.sync_runs import SourceRunLease
    from koinon.knowledge.bulk.ports import SourceIntakeAdmission


class FolderPublicationHistory(Protocol):
    async def file_publications(
        self, tenant: str, actor: str, mapping_id: str, work_ids: tuple[str, ...]
    ) -> dict[str, FolderFilePublication]:
        """Return only committed publications for the caller's authorized page."""
        ...


class FolderPublications(Protocol):
    async def publish(self, admission: SourceIntakeAdmission, execution: SourceRunLease) -> str: ...


def conflict():
    return ConflictException("Source hierarchy or local folder changed", code="SOURCE_FOLDER_CONFLICT")


def folder_hash(name, parent, workspace, project, kind):
    return hashlib.sha256(
        json.dumps(
            ["koinon.folder-fields.v1", name, parent, workspace, project, kind], ensure_ascii=False
        ).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class ObservedFolder:
    remote_name: str
    ancestry: tuple[str, ...]

    @property
    def name(self) -> str:
        return self.remote_name.strip()

    @property
    def parent_id(self) -> str:
        return self.ancestry[-1]

    @classmethod
    def from_event(
        cls, hierarchy: str, event: dict, origin_kind: str, attempt_id: str | None
    ) -> ObservedFolder:
        item = event.get("item")
        ancestry = event.get("ancestry")
        if not isinstance(item, dict) or not isinstance(ancestry, list) or not ancestry:
            raise conflict()
        name = item.get("name")
        if (
            hierarchy != "preserve"
            or item.get("kind") != "folder"
            or origin_kind != "folder"
            or attempt_id is not None
            or not isinstance(name, str)
            or not 1 <= len(name.strip()) <= 255
            or not all(isinstance(parent, str) and parent for parent in ancestry)
            or item.get("parents") != [ancestry[-1]]
        ):
            raise conflict()
        return cls(name, tuple(ancestry))
