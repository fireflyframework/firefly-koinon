# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Read a bounded provider page and prepare an encrypted, replayable SQL admission."""

from dataclasses import asdict
from typing import TYPE_CHECKING

from koinon.integrations.content_sources.dtos import ChangePage, Cursor, bounded
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.feed_ports import (
    FeedEvent,
    FeedScope,
    FeedSnapshot,
    PreparedFeedPage,
    semantic_digest,
)
from koinon.integrations.content_sources.ports import ContentSource
from koinon.integrations.content_sources.worker_ports import WorkerCheckpoints

if TYPE_CHECKING:
    from koinon.integrations.content_sources.sync_controls import SyncAuthorityCapture

PURPOSE = "sync-feed-v1"
MAX_EVENTS = 200
MAX_ENVELOPE = 1024 * 1024


def validate_capture(scope: FeedScope, capture: "SyncAuthorityCapture") -> None:
    if (scope.authority_sha256, scope.policy_id, scope.policy_sha256) != (
        capture.authority_sha256,
        capture.policy_id,
        capture.policy_sha256,
    ):
        raise SourceError("authority_changed")


def validate_cursor(scope: FeedScope, cursor: Cursor) -> None:
    if cursor.scope != scope.source or cursor.operation != "changes":
        raise SourceError("invalid_cursor")
    if len(cursor.token.encode()) > 16384:
        raise SourceError("size_exceeded")


class FeedIntake:
    def __init__(self, vault: WorkerCheckpoints):
        self.vault = vault

    @staticmethod
    def _binding(snapshot: FeedSnapshot, cycle: int, sequence: int) -> list:
        return [snapshot.scope.scope_sha256, snapshot.epoch, cycle, sequence]

    def _seal(self, scope: FeedScope, data: dict) -> bytes:
        try:
            cipher = self.vault.encrypt(scope.tenant_id, scope.owner, scope.connection_id, PURPOSE, data)
        except ValueError as exc:
            raise SourceError("size_exceeded") from exc
        if len(cipher) > MAX_ENVELOPE:
            raise SourceError("size_exceeded")
        return cipher

    def _seal_cursor(self, snapshot: FeedSnapshot, cursor: Cursor, cycle: int, sequence: int) -> bytes:
        validate_cursor(snapshot.scope, cursor)
        return self._seal(
            snapshot.scope,
            {
                "binding": self._binding(snapshot, cycle, sequence),
                "operation": "changes",
                "token": cursor.token,
            },
        )

    def _open_cursor(self, snapshot: FeedSnapshot, cipher: bytes) -> Cursor:
        scope = snapshot.scope
        if len(cipher) > MAX_ENVELOPE:
            raise SourceError("size_exceeded")
        data = self.vault.decrypt(scope.tenant_id, scope.owner, scope.connection_id, PURPOSE, cipher)
        if (
            data.get("binding") != self._binding(snapshot, snapshot.cycle, snapshot.sequence)
            or data.get("operation") != "changes"
        ):
            raise SourceError("invalid_cursor")
        try:
            cursor = Cursor(scope.source, "changes", data["token"])
        except (ValueError, KeyError) as exc:
            raise SourceError("invalid_cursor") from exc
        validate_cursor(scope, cursor)
        return cursor

    async def google_start(self, source: ContentSource, snapshot: FeedSnapshot) -> bytes:
        """Persist this token before starting or restarting a Google folder walk."""
        if (
            snapshot.scope.source.account.provider != "google_drive"
            or snapshot.mode not in {"baseline", "recovery"}
            or snapshot.sequence
            or snapshot.terminal
            or snapshot.resume_ciphertext is not None
        ):
            raise SourceError("invalid_cursor")
        return self._seal_cursor(snapshot, await source.start_cursor(), snapshot.cycle, 0)

    async def fetch(
        self, reader: ContentSource, snapshot: FeedSnapshot, capture: "SyncAuthorityCapture"
    ) -> PreparedFeedPage:
        validate_capture(snapshot.scope, capture)
        if snapshot.terminal or snapshot.mode == "blocked":
            raise SourceError("invalid_cursor")
        if snapshot.scope.source.account.provider == "google_drive" and snapshot.mode not in {
            "catchup",
            "incremental",
        }:
            raise SourceError("invalid_cursor")
        cipher = snapshot.resume_ciphertext
        if cipher is None and snapshot.mode == "incremental" and snapshot.sequence == 0:
            cipher = snapshot.committed_ciphertext
        cursor = self._open_cursor(snapshot, cipher) if cipher is not None else None
        if cursor is None and (
            snapshot.sequence
            or snapshot.scope.source.account.provider == "google_drive"
            or snapshot.mode not in {"baseline", "recovery"}
        ):
            raise SourceError("invalid_cursor")
        return self.prepare(snapshot, cursor, await reader.changes(cursor), capture)

    def prepare(
        self, snapshot: FeedSnapshot, cursor: Cursor | None, page: ChangePage, capture: "SyncAuthorityCapture"
    ) -> PreparedFeedPage:
        scope = snapshot.scope
        validate_capture(scope, capture)
        if cursor is not None:
            validate_cursor(scope, cursor)
        if len(page.changes) > MAX_EVENTS:
            raise SourceError("size_exceeded")
        next_cursor = page.next_cursor or page.checkpoint
        if next_cursor is None or (page.next_cursor is not None and page.checkpoint is not None):
            raise SourceError("invalid_response")
        validate_cursor(scope, next_cursor)
        terminal = page.checkpoint is not None
        if next_cursor == cursor and (not terminal or page.changes):
            raise SourceError("invalid_cursor")
        ordered = []
        for ordinal, change in enumerate(page.changes):
            try:
                bounded(change.item_id)
            except ValueError as exc:
                raise SourceError("invalid_response") from exc
            if change.kind == "upsert":
                if (
                    change.item is None
                    or change.item.scope != scope.source
                    or change.item.item_id != change.item_id
                ):
                    raise SourceError("scope_mismatch")
            elif change.item is not None or change.kind != (
                "removed" if scope.source.account.provider == "google_drive" else "deleted"
            ):
                raise SourceError("invalid_response")
            ordered.append(FeedEvent(ordinal, change.item_id, change.kind))
        input_digest = semantic_digest(cursor.token if cursor else None)
        result_digest = semantic_digest(next_cursor.token)
        response_digest = semantic_digest(
            [input_digest, result_digest, terminal, [asdict(change) for change in page.changes]]
        )
        events = self._seal(
            scope,
            {
                "binding": self._binding(snapshot, snapshot.cycle, snapshot.sequence),
                "operation": "events",
                "events": [[event.ordinal, event.item_id, event.kind] for event in ordered],
            },
        )
        resume = self._seal_cursor(
            snapshot, next_cursor, snapshot.cycle + int(terminal), 0 if terminal else snapshot.sequence + 1
        )
        return PreparedFeedPage(
            input_digest,
            response_digest,
            events,
            resume,
            terminal,
            len(ordered),
            tuple(ordered),
            result_digest,
            capture,
        )
