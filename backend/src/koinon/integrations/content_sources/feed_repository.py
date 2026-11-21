# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Feed storage within the worker's already-authorized primary write transaction."""

from __future__ import annotations

import re
from typing import cast
from uuid import uuid4

from pyfly.kernel import ConflictException, RateLimitException
from sqlalchemy import func, literal, or_, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from .feed_entities import ExpansionCheckpoint, RecoveryPage
from .feed_entities import SourceFeedExpansion as Expansion
from .feed_entities import SourceFeedPage as Page
from .feed_entities import SourceFeedResolution as Resolution
from .feed_entities import SourceFeedState as State
from .feed_entities import SourceFeedUsage as Usage
from .feed_intake import validate_capture
from .feed_ports import (
    EventKind,
    FeedMode,
    FeedPageReceipt,
    FeedResolution,
    FeedResolutionBatch,
    FeedScope,
    FeedSnapshot,
    PreparedFeedPage,
    PreparedScopeResult,
)
from .mapping_entities import SourceObject
from .sync_entities import SourceFolderBinding, SourceSyncRun

# Minimum and maximum cover the full active set with two index probes. PostgreSQL
# sorts nulls first in descending order, so a never-seen member also blocks recovery.
_STALE_MEMBERSHIP = text("""
    SELECT EXISTS (
        SELECT 1 FROM (
            (SELECT last_complete_scan_generation FROM public.koinon_content_objects
             WHERE tenant_id=:tenant AND mapping_id=:mapping AND state IN ('pending','imported','failed')
             ORDER BY last_complete_scan_generation LIMIT 1)
            UNION ALL
            (SELECT last_complete_scan_generation FROM public.koinon_content_objects
             WHERE tenant_id=:tenant AND mapping_id=:mapping AND state IN ('pending','imported','failed')
             ORDER BY last_complete_scan_generation DESC LIMIT 1)
        ) edges WHERE last_complete_scan_generation IS DISTINCT FROM :generation
    )
""")

_MAX_ENVELOPE = 1048576


def _stale():
    return ConflictException("The provider change checkpoint has changed.", code="SOURCE_FEED_STALE")


def _capacity():
    return RateLimitException("Provider change storage capacity is occupied.", code="SOURCE_FEED_CAPACITY")


def _key(table, scope):
    return table.tenant_id == scope.tenant_id, table.mapping_id == scope.mapping_id


def _snapshot(scope: FeedScope, state: State) -> FeedSnapshot:
    return FeedSnapshot(
        scope,
        state.epoch,
        state.cycle,
        state.revision,
        state.sequence,
        cast(FeedMode, state.mode),
        state.resume_ciphertext,
        state.committed_ciphertext,
        state.terminal_page_id is not None,
    )


def _receipt(page: Page) -> FeedPageReceipt:
    return FeedPageReceipt(page.id, page.revision, page.sequence, page.terminal)


def _resolution(row: Resolution) -> FeedResolution:
    return FeedResolution(
        row.page_id,
        row.ordinal,
        row.item_id,
        cast(EventKind, row.event_kind),
        (row.epoch, row.cycle, row.sequence, row.ordinal),
        row.object_id,
        row.affects_descendants,
        row.generation,
    )


class FeedRepository:
    def __init__(self, session: AsyncSession, *, max_items: int = 100000, max_bytes: int = 17179869184):
        self.session = session
        self.max_items = max_items
        self.max_bytes = max_bytes
        if not 1 <= max_items <= 1000000 or max_bytes < 1:
            raise ValueError("Invalid provider feed capacity")

    async def _locked(self, scope: FeedScope) -> State:
        state = await self.session.scalar(
            select(State)
            .where(*_key(State, scope))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if state is None or (state.scope_sha256, state.policy_id) != (scope.scope_sha256, scope.policy_id):
            raise _stale()
        return state

    async def _usage(self, scope: FeedScope) -> Usage:
        await self.session.execute(insert(Usage).values(tenant_id=scope.tenant_id).on_conflict_do_nothing())
        usage = await self.session.scalar(
            select(Usage)
            .where(Usage.tenant_id == scope.tenant_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        assert usage is not None
        return usage

    async def snapshot(self, scope: FeedScope) -> FeedSnapshot:
        await self.session.execute(
            insert(State)
            .values(
                tenant_id=scope.tenant_id,
                mapping_id=scope.mapping_id,
                policy_id=scope.policy_id,
                scope_sha256=scope.scope_sha256,
                epoch=1,
                cycle=1,
                revision=1,
                sequence=0,
                mode="baseline",
            )
            .on_conflict_do_nothing()
        )
        state = await self._locked(scope)
        # Reserve before the first remote read. An increased governed limit charges the difference.
        reserve = self.max_items * 16384 + 8388608
        if state.reserved_bytes < reserve:
            usage = await self._usage(scope)
            additional = reserve - state.reserved_bytes
            if usage.reserved_bytes + additional > self.max_bytes:
                raise _capacity()
            state.reserved_bytes += additional
            usage.reserved_bytes += additional
            await self.session.flush()
        return _snapshot(scope, state)

    async def _expected(self, expected: FeedSnapshot) -> State:
        state = await self._locked(expected.scope)
        if _snapshot(expected.scope, state) != expected:
            raise _stale()
        return state

    async def generation_for(self, expected: FeedSnapshot, run_id: str) -> int:
        """Bind the epoch's first authorized run generation before an inventory walk."""
        state = await self._expected(expected)
        return await self._generation(expected.scope, state, run_id)

    async def _generation(self, scope: FeedScope, state: State, run_id: str) -> int:
        generation = await self.session.scalar(
            select(SourceSyncRun.scan_generation).where(
                *_key(SourceSyncRun, scope),
                SourceSyncRun.id == run_id,
                SourceSyncRun.policy_id == scope.policy_id,
            )
        )
        if generation is None or generation < 1:
            raise _stale()
        if state.baseline_generation is None:
            state.baseline_run_id = run_id
            state.baseline_generation = generation
            await self.session.flush()
        return state.baseline_generation

    @staticmethod
    def _validate(page: PreparedFeedPage):
        if not (0 <= page.raw_count == len(page.ordered_changes) <= 200):
            raise _stale()
        for ciphertext in (page.identity_events_ciphertext, page.resume_ciphertext):
            if not isinstance(ciphertext, bytes) or not 0 < len(ciphertext) <= _MAX_ENVELOPE:
                raise _stale()
        for digest in (page.input_digest, page.response_digest, page.result_digest):
            if not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise _stale()
        for index, change in enumerate(page.ordered_changes):
            if (
                change.ordinal != index
                or not 1 <= len(change.item_id) <= 1024
                or change.kind not in {"upsert", "removed", "deleted"}
            ):
                raise _stale()

    async def append(self, expected: FeedSnapshot, page: PreparedFeedPage, run_id: str) -> FeedPageReceipt:
        self._validate(page)
        scope = expected.scope
        validate_capture(scope, page.authority_capture)
        state = await self._locked(scope)
        sequence = expected.sequence + 1
        if (state.epoch, state.cycle) != (expected.epoch, expected.cycle):
            raise _stale()
        saved = await self.session.scalar(
            select(Page).where(
                *_key(Page, scope),
                Page.epoch == expected.epoch,
                Page.cycle == expected.cycle,
                Page.sequence == sequence,
            )
        )
        if saved is not None:
            if (
                saved.policy_id,
                saved.revision,
                saved.input_digest,
                saved.response_digest,
                saved.result_digest,
                saved.terminal,
                saved.raw_count,
            ) != (
                scope.policy_id,
                expected.revision + 1,
                page.input_digest,
                page.response_digest,
                page.result_digest,
                page.terminal,
                page.raw_count,
            ):
                raise _stale()
            return _receipt(saved)
        if _snapshot(scope, state) != expected or expected.terminal or not state.reserved_bytes:
            raise _stale()
        if (
            scope.source.account.provider == "google_drive" and state.mode not in {"catchup", "incremental"}
        ) or state.mode == "blocked":
            raise _stale()
        if expected.sequence:
            previous = await self.session.scalar(
                select(Page.result_digest).where(
                    *_key(Page, scope),
                    Page.epoch == expected.epoch,
                    Page.cycle == expected.cycle,
                    Page.sequence == expected.sequence,
                )
            )
            if previous != page.input_digest:
                raise _stale()
        if not (page.terminal and not page.raw_count and page.result_digest == page.input_digest):
            repeated = await self.session.scalar(
                select(Page.id)
                .where(
                    *_key(Page, scope),
                    Page.epoch == state.epoch,
                    Page.cycle == state.cycle,
                    Page.input_digest == page.result_digest,
                )
                .limit(1)
            )
            if repeated or page.input_digest == page.result_digest:
                raise _stale()
        if sequence > self.max_items + 1 or state.raw_count + page.raw_count > self.max_items:
            raise _capacity()
        await self._generation(scope, state, run_id)
        saved = Page(
            id=str(uuid4()),
            tenant_id=scope.tenant_id,
            mapping_id=scope.mapping_id,
            policy_id=scope.policy_id,
            run_id=run_id,
            epoch=state.epoch,
            cycle=state.cycle,
            sequence=sequence,
            revision=state.revision + 1,
            input_digest=page.input_digest,
            response_digest=page.response_digest,
            result_digest=page.result_digest,
            events_ciphertext=page.identity_events_ciphertext,
            raw_count=page.raw_count,
            terminal=page.terminal,
        )
        self.session.add(saved)
        await self.session.flush()
        delta = await self._admit(scope, saved, page)
        if delta:
            use = await self._usage(scope)
            if use.unresolved + delta > self.max_bytes // 16384:
                raise _capacity()
            use.unresolved += delta
            state.outstanding += delta
        state.revision = saved.revision
        state.sequence = sequence
        state.raw_count += page.raw_count
        state.resume_ciphertext = None if page.terminal else page.resume_ciphertext
        if page.terminal:
            state.terminal_page_id = saved.id
            state.committed_ciphertext = page.resume_ciphertext
        await self.session.flush()
        return _receipt(saved)

    async def _admit(self, scope: FeedScope, saved: Page, page: PreparedFeedPage) -> int:
        if not page.ordered_changes:
            return 0
        last = {event.item_id: event.ordinal for event in page.ordered_changes}
        prior = (
            await self.session.scalars(
                select(Resolution).where(
                    *_key(Resolution, scope),
                    Resolution.state == "pending",
                    Resolution.item_id.in_(last.keys()),
                )
            )
        ).all()
        read_blocked = {row.item_id for row in prior if row.blocks_read}
        read_blocked.update(
            event.item_id for event in page.ordered_changes if event.kind in ("deleted", "removed")
        )
        for row in prior:
            row.state = "superseded"
        await self.session.flush()
        objects = {
            obj.item_id: obj
            for obj in await self.session.scalars(
                select(SourceObject)
                .where(*_key(SourceObject, scope), SourceObject.item_id.in_(last.keys()))
                .order_by(SourceObject.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        }
        bound_folders = set(
            await self.session.scalars(
                select(SourceFolderBinding.remote_folder_id).where(
                    *_key(SourceFolderBinding, scope), SourceFolderBinding.remote_folder_id.in_(last.keys())
                )
            )
        )
        if scope.root_id in last:
            bound_folders.add(scope.root_id)
        for obj in objects.values():
            if obj.generation >= 2147483647:
                raise _stale()
            obj.generation += 1
        for event in page.ordered_changes:
            obj = objects.get(event.item_id)
            active = last[event.item_id] == event.ordinal
            folder = event.item_id in bound_folders or (
                obj is not None and obj.remote_kind in ("folder", None)
            )
            self.session.add(
                Resolution(
                    page_id=saved.id,
                    ordinal=event.ordinal,
                    tenant_id=scope.tenant_id,
                    mapping_id=scope.mapping_id,
                    epoch=saved.epoch,
                    cycle=saved.cycle,
                    sequence=saved.sequence,
                    item_id=event.item_id,
                    event_kind=event.kind,
                    state="pending" if active else "superseded",
                    object_id=obj.id if obj else None,
                    generation=obj.generation if obj else None,
                    blocks_publication=obj is not None or folder,
                    blocks_read=folder or (obj is not None and event.item_id in read_blocked),
                    affects_descendants=folder,
                )
            )
        return len(last) - len(prior)

    async def pending(self, scope: FeedScope, limit: int = 100) -> FeedResolutionBatch:
        if not 1 <= limit <= 100:
            raise ValueError("Resolution batch limit must be between 1 and 100")
        state = await self._locked(scope)
        if state.terminal_page_id is None:
            return FeedResolutionBatch((), None)
        rows = (
            await self.session.scalars(
                select(Resolution)
                .where(
                    *_key(Resolution, scope),
                    Resolution.epoch == state.epoch,
                    Resolution.cycle == state.cycle,
                    Resolution.state == "pending",
                    or_(Resolution.retry_at.is_(None), Resolution.retry_at <= func.now()),
                )
                .order_by(Resolution.sequence, Resolution.ordinal)
                .limit(limit + 1)
            )
        ).all()
        items = tuple(_resolution(row) for row in rows[:limit])
        return FeedResolutionBatch(
            items, f"{items[-1].receipt_id}:{items[-1].ordinal}" if len(rows) > limit else None
        )

    async def blocked(
        self, scope: FeedScope, object_id: str, ancestor_ids: tuple[str, ...], *, reading: bool
    ) -> bool:
        conditions = [Resolution.object_id == object_id]
        if ancestor_ids:
            conditions.append(Resolution.affects_descendants & Resolution.item_id.in_(ancestor_ids))
        statement = (
            select(literal(True))
            .select_from(Resolution)
            .where(
                *_key(Resolution, scope),
                Resolution.state.in_(("pending", "expansion_required")),
                Resolution.blocks_publication,
                or_(*conditions),
            )
        )
        if reading:
            statement = statement.where(Resolution.blocks_read)
        return await self.session.scalar(statement.limit(1)) is not None

    async def close_cycle(self, expected: FeedSnapshot) -> None:
        state = await self._expected(expected)
        if not expected.terminal or state.outstanding or not state.committed_ciphertext:
            raise _stale()
        usage = await self._usage(expected.scope)
        usage.reserved_bytes -= state.reserved_bytes
        state.reserved_bytes = 0
        state.cycle += 1
        state.sequence = state.raw_count = 0
        state.mode = "incremental"
        state.terminal_page_id = state.resume_ciphertext = None
        state.revision += 1
        await self.session.flush()

    async def seed_baseline(self, expected: FeedSnapshot, sealed_token: bytes) -> FeedSnapshot:
        state = await self._expected(expected)
        if (
            expected.scope.source.account.provider != "google_drive"
            or state.mode not in {"baseline", "recovery"}
            or state.sequence
            or state.resume_ciphertext is not None
            or not 0 < len(sealed_token) <= _MAX_ENVELOPE
        ):
            raise _stale()
        state.resume_ciphertext = sealed_token
        state.revision += 1
        await self.session.flush()
        return _snapshot(expected.scope, state)

    async def begin_catchup(self, expected: FeedSnapshot) -> FeedSnapshot:
        state = await self._expected(expected)
        if (
            expected.scope.source.account.provider != "google_drive"
            or state.mode not in {"baseline", "recovery"}
            or state.sequence
            or not state.resume_ciphertext
        ):
            raise _stale()
        state.mode = "catchup"
        state.revision += 1
        await self.session.flush()
        return _snapshot(expected.scope, state)

    async def recovery(self, expected: FeedSnapshot, *, replacement: FeedScope | None = None) -> FeedSnapshot:
        """Fence a stale epoch while retaining its outstanding invalidations and receipts."""
        state = await self._expected(expected)
        scope = replacement or expected.scope
        if (scope.tenant_id, scope.mapping_id) != (state.tenant_id, state.mapping_id):
            raise _stale()
        state.policy_id = scope.policy_id
        state.scope_sha256 = scope.scope_sha256
        state.epoch += 1
        state.cycle = 1
        state.sequence = state.raw_count = 0
        state.revision += 1
        state.mode = "recovery"
        state.baseline_run_id = state.baseline_generation = None
        state.terminal_page_id = state.resume_ciphertext = state.committed_ciphertext = None
        await self.session.flush()
        return _snapshot(scope, state)

    async def _pending_row(self, scope: FeedScope, state: State, expected: FeedResolution) -> Resolution:
        row = await self.session.get(
            Resolution, (expected.receipt_id, expected.ordinal), populate_existing=True
        )
        if (
            row is None
            or (row.tenant_id, row.mapping_id, row.epoch, row.cycle)
            != (scope.tenant_id, scope.mapping_id, state.epoch, state.cycle)
            or state.terminal_page_id is None
            or row.state != "pending"
            or _resolution(row) != expected
        ):
            raise _stale()
        return row

    async def _live_object(self, scope: FeedScope, item_id: str):
        return (
            await self.session.execute(
                select(SourceObject.id, SourceObject.generation)
                .where(*_key(SourceObject, scope), SourceObject.item_id == item_id)
                .with_for_update()
            )
        ).one_or_none()

    async def lock_resolution(self, scope: FeedScope, expected: FeedResolution) -> None:
        """Acquire the current object fence before admitting any resulting observation/work."""
        state = await self._locked(scope)
        row = await self._pending_row(scope, state, expected)
        current = await self._live_object(scope, expected.item_id)
        identity = tuple(current) if current is not None else (None, None)
        if identity != (row.object_id, row.generation):
            raise _stale()

    async def settle(
        self,
        scope: FeedScope,
        expected: FeedResolution,
        result: PreparedScopeResult,
        *,
        object_id: str | None = None,
        generation: int | None = None,
        work_id: str | None = None,
        observation_id: str | None = None,
    ) -> None:
        """Couple/admit native work before this call in the same fenced unit."""
        state = await self._locked(scope)
        validate_capture(scope, result.authority_capture)
        row = await self._pending_row(scope, state, expected)
        if (result.receipt_id, result.ordinal, result.item_id, result.expected_watermark) != (
            row.page_id,
            row.ordinal,
            row.item_id,
            expected.expected_watermark,
        ):
            raise _stale()
        current = await self._live_object(scope, expected.item_id)
        admitted = (object_id, generation) if object_id is not None else (row.object_id, row.generation)
        if (tuple(current) if current is not None else (None, None)) != admitted:
            raise _stale()
        if object_id is not None:
            if row.object_id is not None and object_id != row.object_id:
                raise _stale()
            row.object_id, row.generation = object_id, generation
        row.work_id, row.observation_id = work_id, observation_id
        row.outcome = result.outcome
        if result.expansion:
            row.state = "expansion_required"
            if row.object_id is not None:
                row.blocks_publication = row.affects_descendants = True
                row.blocks_read |= result.expansion == "invalidate_descendants"
            self.session.add(
                Expansion(
                    tenant_id=scope.tenant_id,
                    mapping_id=scope.mapping_id,
                    page_id=row.page_id,
                    ordinal=row.ordinal,
                    folder_id=row.item_id,
                    kind=result.expansion,
                )
            )
        else:
            if result.outcome == "expansion_required":
                raise _stale()
            row.state = result.outcome
            await self._settled(scope, state)
        await self.session.flush()

    async def _settled(self, scope: FeedScope, state: State):
        usage = await self._usage(scope)
        if not state.outstanding or not usage.unresolved:
            raise _stale()
        state.outstanding -= 1
        usage.unresolved -= 1

    async def pending_expansions(self, scope: FeedScope, limit: int = 100) -> tuple[ExpansionCheckpoint, ...]:
        if not 1 <= limit <= 100:
            raise ValueError("Expansion batch limit must be between 1 and 100")
        state = await self._locked(scope)
        if state.terminal_page_id is None:
            return ()
        rows = await self.session.scalars(
            select(Expansion)
            .join(
                Resolution,
                (Resolution.page_id == Expansion.page_id) & (Resolution.ordinal == Expansion.ordinal),
            )
            .where(
                *_key(Expansion, scope),
                ~Expansion.complete,
                Resolution.epoch == state.epoch,
                Resolution.cycle == state.cycle,
            )
            .order_by(Expansion.page_id, Expansion.ordinal)
            .limit(limit)
        )
        return tuple(
            ExpansionCheckpoint(
                row.page_id, row.ordinal, row.folder_id, row.kind, row.position, row.resume_ciphertext
            )
            for row in rows
        )

    async def advance_expansion(
        self, scope: FeedScope, receipt_id: str, ordinal: int, position: int, continuation: bytes | None
    ) -> None:
        state = await self._locked(scope)
        row = await self.session.get(Resolution, (receipt_id, ordinal), populate_existing=True)
        if row is None or (row.tenant_id, row.mapping_id, row.epoch, row.cycle, row.state) != (
            scope.tenant_id,
            scope.mapping_id,
            state.epoch,
            state.cycle,
            "expansion_required",
        ):
            raise _stale()
        expansion = await self.session.get(Expansion, (receipt_id, ordinal), populate_existing=True)
        if expansion is None or expansion.complete or expansion.position != position:
            raise _stale()
        if continuation is not None and not 0 < len(continuation) <= _MAX_ENVELOPE:
            raise _stale()
        expansion.position += 1
        expansion.resume_ciphertext = continuation
        expansion.complete = continuation is None
        if expansion.complete:
            if row.outcome is None:
                raise _stale()
            row.state = "included" if row.outcome == "expansion_required" else row.outcome
            await self._settled(scope, state)
        await self.session.flush()

    async def reconcile_previous_epoch(
        self,
        expected: FeedSnapshot,
        baseline_generation: int,
        limit: int = 100,
        *,
        after: tuple[int, int, int, int] | None = None,
    ) -> RecoveryPage:
        """Settle old obligations after a complete baseline and current object reconciliation."""
        state = await self._expected(expected)
        if (
            state.epoch < 2
            or state.mode not in {"recovery", "catchup"}
            or not expected.terminal
            or not 1 <= limit <= 100
        ):
            raise _stale()
        if await self.session.scalar(
            select(Resolution.page_id)
            .where(
                *_key(Resolution, expected.scope),
                Resolution.epoch == state.epoch,
                Resolution.state.in_(("pending", "expansion_required")),
            )
            .limit(1)
        ):
            raise _stale()
        if state.baseline_generation != baseline_generation or baseline_generation <= 0:
            raise _stale()
        ordering = (Resolution.epoch, Resolution.cycle, Resolution.sequence, Resolution.ordinal)
        query = select(Resolution).where(
            *_key(Resolution, expected.scope),
            Resolution.epoch < state.epoch,
            Resolution.state.in_(("pending", "expansion_required")),
        )
        if after is not None:
            query = query.where(tuple_(*ordering) > after)
        rows = (await self.session.scalars(query.order_by(*ordering).limit(limit + 1))).all()
        bounded = rows[:limit]
        object_ids = {row.object_id for row in bounded if row.object_id is not None}
        reconciled = set()
        if object_ids:
            reconciled = set(
                await self.session.scalars(
                    select(SourceObject.id).where(
                        *_key(SourceObject, expected.scope),
                        SourceObject.id.in_(object_ids),
                        or_(
                            SourceObject.last_complete_scan_generation == baseline_generation,
                            SourceObject.state.in_(("removed", "deleted", "excluded")),
                        ),
                    )
                )
            )
        # The selected root has no inventory row of its own. Its fence covers the entire mapping.
        roots = {
            row
            for row in bounded
            if row.object_id is None and row.affects_descendants and row.item_id == expected.scope.root_id
        }
        if roots and await self.session.scalar(
            _STALE_MEMBERSHIP,
            {
                "tenant": expected.scope.tenant_id,
                "mapping": expected.scope.mapping_id,
                "generation": baseline_generation,
            },
        ):
            roots.clear()
        obsolete = [
            row
            for row in bounded
            if (row.object_id is None and not row.affects_descendants)
            or row.object_id in reconciled
            or row in roots
        ]
        if obsolete:
            usage = await self._usage(expected.scope)
            for row in obsolete:
                if row.state == "expansion_required":
                    expansion = await self.session.get(Expansion, (row.page_id, row.ordinal))
                    if expansion is None:
                        raise _stale()
                    expansion.complete = True
                    expansion.resume_ciphertext = None
                row.state = "superseded"
            usage.unresolved -= len(obsolete)
            state.outstanding -= len(obsolete)
            await self.session.flush()
        next_position = _resolution(bounded[-1]).expected_watermark if len(rows) > limit else None
        return RecoveryPage(len(obsolete), next_position)
