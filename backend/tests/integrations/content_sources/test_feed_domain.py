# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Durable discovery crosses actual adapter, vault, and mapping scope boundaries."""

import base64
import os
from dataclasses import replace

import pytest
from provider_http_fixture import PDF, Entry
from provider_http_fixture import provider_http as provider_http

from koinon.integrations.content_sources.credentials import SourceCredentialVault
from koinon.integrations.content_sources.dtos import Account, Change, ChangePage, Cursor, SourceScope
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.provider_ports import OperationToken
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.integrations.content_sources.sync_controls import SyncAuthorityCapture


def setup_feed(provider):
    from koinon.integrations.content_sources.feed_intake import FeedIntake
    from koinon.integrations.content_sources.feed_ports import FeedScope, FeedSnapshot

    vault = SourceCredentialVault(ContentSourceSettings(master_key=base64.b64encode(os.urandom(32)).decode()))
    source = SourceScope(Account(provider, "reader"), "drive")
    scope = FeedScope(
        "tenant",
        "reader",
        "mapping",
        "connection",
        source,
        "selected",
        "policy",
        "1" * 64,
        "2" * 64,
        True,
        ("excluded",),
    )
    snapshot = FeedSnapshot(scope, 1, 1, 0, 0, "baseline", None, None)
    capture = SyncAuthorityCapture(1, scope.authority_sha256, scope.policy_id, scope.policy_sha256)
    return FeedIntake(vault), snapshot, capture


async def test_graph_baseline_replays_without_storing_drive_metadata(provider_http):
    intake, snapshot, capture = setup_feed("sharepoint")
    source = snapshot.scope.source
    provider_http.put(Entry("other", "external-client-secret-name.pdf", "drive", PDF, b"outside"))
    async with provider_http.source(source, OperationToken(source.account, "access-one")) as reader:
        page = await intake.fetch(reader, snapshot, capture)
        replay = await intake.fetch(reader, snapshot, capture)
        assert page.terminal and [event.item_id for event in page.ordered_changes] == [
            "drive",
            "selected",
            "other",
        ]
        assert page.response_digest == replay.response_digest
        assert page.identity_events_ciphertext != replay.identity_events_ciphertext
        data = intake.vault.decrypt(
            "tenant", "reader", "connection", "sync-feed-v1", page.identity_events_ciphertext
        )
        assert data["events"] == [[0, "drive", "upsert"], [1, "selected", "upsert"], [2, "other", "upsert"]]
        assert "external-client" not in str(data)
        incremental = replace(
            snapshot, cycle=2, mode="incremental", committed_ciphertext=page.resume_ciphertext
        )
        empty = await intake.fetch(reader, incremental, capture)
        assert empty.terminal and empty.raw_count == 0
        with pytest.raises(SourceError, match="invalid_cursor"):
            await intake.fetch(reader, replace(incremental, epoch=2), capture)


async def test_google_token_precedes_walk_and_catches_repeated_events(provider_http):
    intake, snapshot, capture = setup_feed("google_drive")
    source = snapshot.scope.source
    async with provider_http.source(source, OperationToken(source.account, "access-one")) as reader:
        initial = await intake.google_start(reader, snapshot)
        seeded = replace(snapshot, resume_ciphertext=initial)
        before = len(provider_http.requests)
        with pytest.raises(SourceError, match="invalid_cursor"):
            await intake.fetch(reader, seeded, capture)
        with pytest.raises(SourceError, match="invalid_cursor"):
            await intake.google_start(reader, seeded)
        assert len(provider_http.requests) == before
        guide = Entry("guide", "First.pdf", "selected", PDF, b"first")
        provider_http.put(guide)
        provider_http.put(replace(guide, name="Second.pdf"))
        page = await intake.fetch(
            reader, replace(snapshot, mode="catchup", resume_ciphertext=initial), capture
        )
        assert [(e.ordinal, e.item_id) for e in page.ordered_changes] == [(0, "guide"), (1, "guide")]
        assert page.terminal


async def test_resolution_uses_current_ancestry_and_distinguishes_loss_from_deletion(provider_http):
    from koinon.integrations.content_sources.feed_ports import FeedResolution
    from koinon.integrations.content_sources.feed_resolution import FeedResolver

    _, snapshot, capture = setup_feed("sharepoint")
    scope = snapshot.scope
    provider_http.put(Entry("excluded", "Restricted", "selected"))
    provider_http.put(Entry("new", "New folder", "selected"))
    guide = Entry("guide", "Guide.pdf", "new", PDF, b"guide")
    provider_http.put(guide)
    async with provider_http.source(
        scope.source, OperationToken(scope.source.account, "access-one")
    ) as reader:
        resolve = FeedResolver(reader, scope)
        event = FeedResolution("receipt", 0, "guide", "upsert", (1, 1, 1, 0), None, False)
        included = await resolve.prepare(event, capture)
        assert included.outcome == "included" and included.ancestry == ("selected", "new")
        moved = await resolve.prepare(replace(event, item_id="new"), capture)
        assert moved.outcome == "expansion_required" and moved.current_item.item_id == "new"
        assert moved.expansion == "recover_graph_inventory"
        known_folder = replace(event, item_id="new", known_object_id="tracked-folder", known_folder=True)
        renamed = await resolve.prepare(known_folder, capture)
        assert renamed.expansion == "refresh_descendants"
        retired = await resolve.prepare(replace(known_folder, kind="deleted"), capture)
        assert retired.expansion == "invalidate_descendants" and retired.current_item is None
        provider_http.put(replace(guide, parent="excluded"))
        excluded = await FeedResolver(reader, scope).prepare(event, capture)
        assert excluded.outcome == "excluded" and excluded.current_item is None
        provider_http.put(replace(guide, parent="drive"))
        outside = await FeedResolver(reader, scope).prepare(event, capture)
        assert outside.outcome == "unrelated" and outside.ancestry == ()
        deleted = await resolve.prepare(replace(event, kind="deleted", known_object_id="object"), capture)
        assert deleted.outcome == "deleted" and deleted.evidence == "provider_tombstone"
        removed = await FeedResolver(
            reader, replace(scope, source=SourceScope(Account("google_drive", "reader"), "drive"))
        ).prepare(replace(event, kind="removed", known_object_id="object"), capture)
        assert removed.outcome == "unavailable" and removed.current_item is None
        root = await resolve.prepare(replace(event, item_id="drive"), capture)
        assert root.outcome == "unrelated" and root.current_item is None
        selected = await resolve.prepare(replace(known_folder, item_id="selected"), capture)
        assert selected.evidence == "root" and selected.expansion is None


def test_page_rejects_repeating_continuation_and_oversize_without_advancing():
    intake, snapshot, capture = setup_feed("sharepoint")
    cursor = Cursor(snapshot.scope.source, "changes", "opaque")
    with pytest.raises(SourceError, match="invalid_cursor"):
        intake.prepare(snapshot, cursor, ChangePage((), cursor, None), capture)
    with pytest.raises(SourceError, match="size_exceeded"):
        intake.prepare(snapshot, None, ChangePage((Change("deleted", "x"),) * 201, None, cursor), capture)


async def test_batched_resolution_rechecks_missing_files_and_limits_remote_load(provider_http):
    from koinon.integrations.content_sources.feed_ports import FeedResolution
    from koinon.integrations.content_sources.feed_resolution import FeedResolver

    _, snapshot, capture = setup_feed("sharepoint")
    scope = snapshot.scope
    async with provider_http.source(
        scope.source, OperationToken(scope.source.account, "access-one")
    ) as reader:
        resolver = FeedResolver(reader, scope)
        known = FeedResolution("receipt", 0, "missing", "upsert", (1, 1, 1, 0), "object", False)
        provider_http.put(Entry("valid", "Valid.pdf", "selected", PDF, b"valid"))
        present = replace(known, ordinal=1, item_id="valid", expected_watermark=(1, 1, 1, 1))
        results = await resolver.prepare_batch((known, present), capture, timeout_seconds=5)
        assert [(r.item_id, r.outcome) for r in results] == [
            ("missing", "unavailable"),
            ("valid", "included"),
        ]
        before = len(provider_http.requests)
        with pytest.raises(SourceError, match="size_exceeded"):
            await resolver.prepare_batch((known,) * 101, capture, timeout_seconds=5)
        assert len(provider_http.requests) == before


async def test_rotated_grant_reuses_checkpoint_and_policy_replacement_rejects_it(provider_http):
    intake, snapshot, capture = setup_feed("google_drive")
    scope = snapshot.scope
    async with provider_http.source(
        scope.source, OperationToken(scope.source.account, "access-one")
    ) as reader:
        start = await intake.google_start(reader, snapshot)
        current = replace(snapshot, mode="catchup", resume_ciphertext=start)
        rotated = replace(capture, connection_revision=capture.connection_revision + 1)
        empty = await intake.fetch(reader, current, rotated)
        assert empty.raw_count == 0 and empty.authority_capture == rotated
        replacement = replace(scope, policy_id="next-policy")
        with pytest.raises(SourceError, match="invalid_cursor"):
            await intake.fetch(
                reader, replace(current, scope=replacement), replace(capture, policy_id="next-policy")
            )
        with pytest.raises(SourceError, match="authority_changed"):
            await intake.fetch(reader, current, replace(capture, authority_sha256="3" * 64))


async def test_continuation_restores_the_exact_page_and_accepts_later_edit(provider_http):
    intake, first, capture = setup_feed("onedrive")
    scoped = first.scope.source
    document = Entry("guide", "Guide.pdf", "selected", PDF, b"original")
    provider_http.put(document)
    provider_http.page_limit = 2
    async with provider_http.source(scoped, OperationToken(scoped.account, "access-one")) as reader:
        page = await intake.fetch(reader, first, capture)
        assert not page.terminal and [e.item_id for e in page.ordered_changes] == ["drive", "selected"]
    provider_http.put(replace(document, name="Revised.pdf"))
    current = replace(first, sequence=1, revision=1, resume_ciphertext=page.resume_ciphertext)
    async with provider_http.source(scoped, OperationToken(scoped.account, "access-one")) as restarted:
        with pytest.raises(SourceError, match="invalid_cursor"):
            await intake.fetch(restarted, replace(current, sequence=2), capture)
        terminal = await intake.fetch(restarted, current, capture)
        assert terminal.terminal and [e.item_id for e in terminal.ordered_changes] == ["guide"]
        later = replace(first, cycle=2, mode="incremental", committed_ciphertext=terminal.resume_ciphertext)
        edited = await intake.fetch(restarted, later, capture)
        assert edited.input_digest == terminal.result_digest and [
            e.item_id for e in edited.ordered_changes
        ] == ["guide"]
        assert edited.response_digest != terminal.response_digest
