# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Immutable source and publication evidence required for a dataset preview."""

from dataclasses import dataclass
from typing import Protocol

from koinon.integrations.content_sources.dtos import SourceScope
from koinon.integrations.content_sources.file_processing import RoutingCapabilities
from koinon.integrations.content_sources.mapping_dtos import MappingReviewInput
from koinon.integrations.content_sources.mapping_v2_dtos import (
    AcceptedFolderMappingPolicy,
)
from koinon.integrations.content_sources.sync_dtos import (
    SourcePreviousMember,
    SourceReplacementPreviewInput,
)


@dataclass(frozen=True, slots=True)
class ReplacementPreviewCapture:
    identity: tuple
    connection: str
    scope: SourceScope
    item_id: str
    selected: MappingReviewInput | AcceptedFolderMappingPolicy
    root_ancestry: tuple[str, ...]
    authority_sha256: str
    baseline_sha256: str
    previous_members: tuple[SourcePreviousMember, ...]
    capabilities: RoutingCapabilities | None = None


class ReplacementPreviewRecords(Protocol):
    async def capture(
        self, actor: str, tenant: str, mapping_id: str, object_id: str, request: SourceReplacementPreviewInput
    ) -> ReplacementPreviewCapture: ...
