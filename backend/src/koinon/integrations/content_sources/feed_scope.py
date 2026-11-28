# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Prove current membership using metadata read within one bounded resolution slice."""

from koinon.integrations.content_sources.dtos import RemoteItem
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.feed_ports import FeedScope, ScopeOutcome
from koinon.integrations.content_sources.mapping_ancestry import FolderAncestry, FolderReader


class FeedScopeProof:
    def __init__(self, reader: FolderReader, scope: FeedScope):
        self.reader = reader
        self.scope = scope
        self._folders: dict[str, RemoteItem] = {}
        self._drive_root: RemoteItem | None = None

    async def root(self) -> RemoteItem:
        if self._drive_root is None:
            root = await self.reader.root()
            if root.scope != self.scope.source or root.kind != "folder" or root.parents:
                raise SourceError("access_denied")
            self._drive_root = root
        return self._drive_root

    async def get_item(self, item_id: str) -> RemoteItem:
        cached = self._folders.get(item_id)
        if cached is not None:
            return cached
        item = await self.reader.get_item(item_id)
        self._remember(item_id, item)
        return item

    def _remember(self, item_id: str, item: RemoteItem) -> None:
        if item.scope != self.scope.source or item.item_id != item_id:
            raise SourceError("scope_mismatch")
        if item.kind == "folder":
            if item_id not in self._folders and len(self._folders) >= 512:
                raise SourceError("size_exceeded")
            self._folders[item_id] = item

    async def membership(self, item: RemoteItem) -> tuple[ScopeOutcome, tuple[str, ...]]:
        """Returned included ancestry runs from the selected root down to the parent."""
        if item.scope != self.scope.source:
            raise SourceError("scope_mismatch")
        if item.kind == "shortcut":
            return "unavailable", ()
        if item.item_id in self.scope.excluded_ids:
            return "excluded", ()
        if item.item_id == self.scope.root_id:
            return "included", ()
        if len(item.parents) != 1:
            raise SourceError("access_denied")
        parent = item.parents[0]
        proof = await FolderAncestry(self, self.scope.source).capture((parent,))
        if proof.root_kind(parent) != "folder":
            raise SourceError("access_denied")
        path = (parent, *proof.ancestors(parent))
        if item.item_id in path:
            raise SourceError("invalid_response")
        if self.scope.root_id not in path or (not self.scope.recursive and parent != self.scope.root_id):
            return "unrelated", ()
        ancestry = tuple(reversed(path[: path.index(self.scope.root_id) + 1]))
        if set(self.scope.excluded_ids).intersection(ancestry):
            return "excluded", ()
        return "included", ancestry

    async def current(self, identifier: str) -> RemoteItem:
        # Fetch even a cached folder again when it is the changed leaf itself.
        item = await self.reader.get_item(identifier)
        self._remember(identifier, item)
        return item
