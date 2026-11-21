# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Catalog and publication information used to review a proposed folder mapping."""

from typing import NamedTuple, Protocol


class PreviewOrigin(NamedTuple):
    id: str
    published_local_revision: str | None
    published_native_version_id: str | None
    published_sha256: str | None


class PreviewSibling(NamedTuple):
    id: str
    parent_id: str | None
    name: str
    mutation_revision: int


class PreviewNamespace(NamedTuple):
    folders: dict[str, str]
    origins: dict[str, PreviewOrigin]
    sources: dict[str, str]
    siblings: tuple[PreviewSibling, ...]


class MappingPreviewRecords(Protocol):
    async def namespace(
        self,
        tenant: str,
        mapping_id: str | None,
        destination_parent: str,
        item_ids: set[str],
        folder_ids: set[str],
    ) -> PreviewNamespace: ...

    async def current_domain(
        self,
        tenant: str,
        mapping_id: str,
        destination: tuple[str, str],
        origin: PreviewOrigin,
    ) -> str: ...
