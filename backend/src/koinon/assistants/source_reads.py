# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Short, identity-pinned history reads under the requesting reader's authority."""

import asyncio
import base64
import json
from collections import Counter, defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from functools import wraps
from inspect import signature
from typing import TYPE_CHECKING

from pyfly.data.transaction import Propagation, current_unit_of_work, transactional
from pyfly.kernel import ConflictException
from sqlalchemy import String, and_, case, cast, func, literal, or_, select, true
from sqlalchemy.dialects.postgresql import JSONB

from koinon.answers.receipts import digest
from koinon.assistants.entities import ChatEvent, ChatMessage, ChatRun, ChatThread, ToolResult
from koinon.catalog.errors import AccessDenied
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.read_service import SourceReadOperation
from koinon.security.authority import primary_authority

if TYPE_CHECKING:
    from koinon.assistants.service import AssistantService


class ConversationReadBusy(ConflictException):
    """A live GET exhausted its attempts and freshly verified access to the advancing history."""

    def __init__(self):
        super().__init__("Conversation is updating. Retry this read.", code="CONVERSATION_READ_BUSY")


class _HistoryChanged(AccessDenied):
    """The captured identities changed after admission."""


def unavailable(error_type=AccessDenied):
    return error_type("Conversation changed or is unavailable; reload it", code="CONVERSATION_READ_CHANGED")


# New worker output may be reauthorized. Every other change requires an independent request.
_EMPTY_ARTIFACTS_SHA256 = digest([])
_LIVE_EVENT_TYPES = {
    "tool_activity",
    "message_delta",
    "message_metadata",
    "citation",
    "openui_delta",
    "proposal_updated",
    "completed",
    "failed",
    "cancelled",
}
_LIVE_RESULT_KINDS = {
    "generation",
    "search",
    "query",
    "schema",
    "lineage",
    "attachment",
    "observation",
    "proposal",
    "product_context",
    "answer_release",
}


@dataclass
class _LiveHistoryRetry:
    """Preserve admitted history across every comparison, including the gap between attempts."""

    previous: tuple | None = None

    def check(self, current):
        if self.previous is None:
            self.previous = current
            return
        thread, runs, messages, results, events = self.previous
        new_thread, new_runs, new_messages, new_results, new_events = current
        if thread != new_thread or len(runs) != len(new_runs) or len(messages) != len(new_messages):
            raise unavailable()

        previous_events = set(events)
        current_events = set(new_events)
        additions = current_events - previous_events
        if not previous_events.issubset(current_events):
            raise unavailable()
        added_counts = Counter(row.run_id for row in additions)
        event_types = defaultdict(set)
        for event in additions:
            event_types[event.run_id].add(event.type)
        advancing_messages = {}
        finished_runs = set()
        cursors = {}
        for prior, latest in zip(runs, new_runs, strict=True):
            # Only the sequence and forward worker status may change within an admitted run.
            if (
                prior.id != latest.id
                or prior[3:] != latest[3:]
                or latest.sequence - prior.sequence != added_counts[prior.id]
            ):
                raise unavailable()
            if prior.status != latest.status and (
                prior.status not in {"queued", "running"}
                or latest.status not in {"running", "completed", "failed", "cancelled"}
                or prior.sequence == latest.sequence
            ):
                raise unavailable()
            cursors[prior.id] = prior.sequence
            if prior.sequence < latest.sequence and prior.status in {"queued", "running"}:
                advancing_messages[prior.message_id] = latest
                if latest.status in {"completed", "failed"}:
                    finished_runs.add(prior.id)

        old_ids = {row.id for row in results}
        cleared_by_refusal = {
            (row.run_id, row.empty_refusal_message_id)
            for row in new_results
            if row.id not in old_ids and row.empty_refusal_message_id is not None
        }
        for prior, latest in zip(messages, new_messages, strict=True):
            if prior == latest:
                continue
            run = advancing_messages.get(prior.id)
            if run is None or prior[:2] != latest[:2] or prior.created_at != latest.created_at:
                raise unavailable()
            if prior.status != latest.status and latest.status != run.status:
                raise unavailable()
            # Match each changed message field to its worker event.
            mutations = ("message_delta", "openui_delta", "message_metadata", "citation", "message_metadata")
            for old, new, event in zip(prior[3:8], latest[3:8], mutations, strict=True):
                if old == new or event in event_types[run.id]:
                    continue
                # A sealed refusal discards every draft card, so there is no card delta to emit.
                if (
                    event == "openui_delta"
                    and new == bytes.fromhex(_EMPTY_ARTIFACTS_SHA256)
                    and (run.id, latest.id) in cleared_by_refusal
                    and {"message_metadata", "message_delta"} <= event_types[run.id]
                ):
                    continue
                raise unavailable()

        if any(row.type not in _LIVE_EVENT_TYPES or row.sequence <= cursors[row.run_id] for row in additions):
            raise unavailable()

        # A new generation may start after a prior reset, but replacing the active one drops its manifest.
        resets = {}
        for row in events:
            if row.type == "message_reset":
                resets[row.run_id] = max(resets.get(row.run_id, 0), row.sequence)
        active_generations = {}
        for row in new_results:
            if row.id not in old_ids and row.kind not in _LIVE_RESULT_KINDS:
                raise unavailable()
            if row.kind != "generation":
                continue
            if row.start_sequence is None:
                raise unavailable()
            if row.start_sequence >= resets.get(row.run_id, 0):
                active_generations.setdefault(row.run_id, set()).add(row.id)
        if any(len(ids) > 1 and ids - old_ids for ids in active_generations.values()):
            raise unavailable()

        current_results = {row.id: row for row in new_results}
        for prior in results:
            latest = current_results.get(prior.id)
            # finish() seals the existing generation by setting its status and finished_at.
            if prior != latest and not (
                latest is not None
                and prior.kind == "generation"
                and prior.run_id in finished_runs
                and prior[:3] == latest[:3]
                and prior[4:] == latest[4:]
            ):
                raise unavailable()

        self.previous = current


@dataclass
class HistoryCapture:
    actor: str
    owner: str
    tenant: str
    thread_id: str
    identity: tuple
    operation: SourceReadOperation | None
    task: object = field(default_factory=asyncio.current_task)
    active: bool = True
    hydration_unit: object | None = None
    selection: dict = field(default_factory=dict)
    assistants: "AssistantService | None" = None
    retry: _LiveHistoryRetry | None = None
    authority_only: bool = False

    @property
    def run_ids(self):
        return tuple(row[0] for row in self.identity[1])

    def assert_current(self):
        if not self.active or asyncio.current_task() is not self.task:
            raise unavailable()


_capture: ContextVar[HistoryCapture | None] = ContextVar("assistant_history_capture", default=None)


async def identities(session, owner, tenant, thread_id, selection=None, *, live=False):
    """Database-side hashes compare protected values without returning their bodies."""
    selection = selection or {}
    postgres = session.bind.dialect.name == "postgresql"

    def fingerprint(column):
        return func.sha256(func.convert_to(cast(column, String), "UTF8")) if postgres else literal(None)

    thread = (
        await session.execute(
            select(ChatThread.id, ChatThread.revision, ChatThread.scope, fingerprint(ChatThread.title)).where(
                ChatThread.id == thread_id,
                ChatThread.subject == owner,
                ChatThread.tenant_id == tenant,
                ChatThread.deleted_at.is_(None),
            )
        )
    ).first()
    if thread is None:
        raise unavailable()
    run_filter = [ChatRun.thread_id == thread_id, ChatRun.tenant_id == tenant]
    if "run_ids" in selection:
        run_filter.append(ChatRun.id.in_(selection["run_ids"]))
    elif "message_ids" in selection:
        run_filter.append(
            or_(
                ChatRun.message_id.in_(selection["message_ids"]),
                ChatRun.user_message_id.in_(selection["message_ids"]),
            )
        )
    runs = tuple(
        (
            await session.execute(
                select(
                    ChatRun.id,
                    ChatRun.sequence,
                    ChatRun.status,
                    ChatRun.access_token_id,
                    ChatRun.scope,
                    ChatRun.message_id,
                    ChatRun.user_message_id,
                    ChatRun.created_at,
                    fingerprint(ChatRun.reader_source_selection),
                )
                .where(*run_filter)
                .order_by(ChatRun.id)
                .limit(201)
            )
        ).all()
    )
    if len(runs) > 200:
        raise SourceError("size_exceeded")
    run_ids = tuple(row[0] for row in runs)
    message_ids = set(selection.get("message_ids", ()))
    message_ids.update(
        identifier
        for row in runs
        for identifier in ((row[6],) if selection.get("user_prompt_only") else (row[5], row[6]))
    )
    messages = tuple(
        (
            await session.execute(
                select(
                    ChatMessage.id,
                    ChatMessage.role,
                    ChatMessage.status,
                    fingerprint(ChatMessage.text),
                    fingerprint(ChatMessage.artifacts),
                    fingerprint(ChatMessage.answer_policy),
                    fingerprint(ChatMessage.citations),
                    fingerprint(ChatMessage.presentation),
                    ChatMessage.created_at,
                )
                .where(ChatMessage.thread_id == thread_id, ChatMessage.id.in_(message_ids))
                .order_by(ChatMessage.id)
                .limit(401)
            )
        ).all()
    )
    if not run_ids:
        return tuple(thread), runs, messages, (), ()
    if selection.get("user_prompt_only"):
        return tuple(thread), runs, messages, (), ()
    # Keep the persisted evidence fingerprint format unchanged for ordinary fixed reads.
    completion_identity = ()
    if live and postgres:
        stable_generation = cast(ToolResult.payload, JSONB).delete_path(["generation", "finished_at"])
        stable_generation = stable_generation.delete_path(["generation", "status"])
        completion_identity = (case((ToolResult.kind == "generation", fingerprint(stable_generation))),)
    if live:
        completion_identity += (
            ToolResult.payload["generation"]["start_sequence"].as_integer().label("start_sequence"),
            case(
                (
                    and_(
                        ToolResult.kind == "answer_release",
                        ToolResult.payload["release"]["outcome"].as_string() == "refused",
                        ToolResult.payload["release"]["run_id"].as_string() == ToolResult.run_id,
                        ToolResult.payload["release"]["artifacts_sha256"].as_string()
                        == _EMPTY_ARTIFACTS_SHA256,
                    ),
                    ToolResult.payload["release"]["message_id"].as_string(),
                )
            ).label("empty_refusal_message_id"),
        )
    results = tuple(
        (
            await session.execute(
                select(
                    ToolResult.id,
                    ToolResult.run_id,
                    ToolResult.kind,
                    fingerprint(ToolResult.payload),
                    ToolResult.created_at,
                    *completion_identity,
                )
                .where(ToolResult.run_id.in_(run_ids))
                .order_by(ToolResult.id)
                .limit(2001)
            )
        ).all()
    )
    events = tuple(
        (
            await session.execute(
                select(
                    ChatEvent.id,
                    ChatEvent.run_id,
                    ChatEvent.sequence,
                    fingerprint(ChatEvent.data),
                    *((ChatEvent.type,) if live else ()),
                )
                .where(ChatEvent.run_id.in_(run_ids))
                .order_by(ChatEvent.id)
                .limit(10001)
            )
        ).all()
    )
    if len(messages) > 400 or len(results) > 2000 or len(events) > 10000:
        raise SourceError("size_exceeded")
    return tuple(thread), runs, messages, results, events


async def compare(capture, session):
    capture.assert_current()
    current = await identities(
        session,
        capture.owner,
        capture.tenant,
        capture.thread_id,
        capture.selection,
        live=capture.retry is not None,
    )
    if current != capture.identity:
        if capture.retry is None:
            raise unavailable()
        capture.retry.check(current)
        # The final authorization pass returns no history. Harmless body and cursor updates may
        # continue while it checks the fixed results, generation, run status and source grants.
        if (
            capture.authority_only
            and capture.identity[3] == current[3]
            and all(
                prior.status == latest.status
                for prior, latest in zip(capture.identity[1], current[1], strict=True)
            )
        ):
            return
        raise unavailable(_HistoryChanged)


def protected_hydration(function):
    """Storage-only outside a read; fixed admission is enforced by consumption entrypoints."""

    @wraps(function)
    async def wrapped(repository, *args, **kwargs):
        capture = _capture.get()
        if capture is None:
            async with primary_authority():
                return await function(repository, *args, **kwargs)
        capture.assert_current()
        arguments = signature(function).bind(repository, *args, **kwargs).arguments
        arguments = {**arguments, **arguments.get("filters", {})}
        allowed = {
            ChatThread: {capture.thread_id},
            ChatRun: set(capture.run_ids),
            ChatMessage: {row[0] for row in capture.identity[2]},
            ToolResult: {row[0] for row in capture.identity[3]},
            ChatEvent: {row[0] for row in capture.identity[4]},
        }
        for key, values in (
            ("thread_id", {capture.thread_id}),
            ("run_id", set(capture.run_ids)),
            ("id", allowed.get(repository._entity_type, set())),
        ):
            if key in arguments and arguments[key] not in values:
                raise unavailable()
        if "run_ids" in arguments and not set(arguments["run_ids"]).issubset(capture.run_ids):
            raise unavailable()
        if "message_ids" in arguments and not set(arguments["message_ids"]).issubset(allowed[ChatMessage]):
            raise unavailable()
        if function.__name__ == "find_all" and not {"id", "thread_id", "run_id"} & arguments.keys():
            raise unavailable()
        existing_unit = current_unit_of_work("primary")
        if capture.hydration_unit is not None:
            if existing_unit is not capture.hydration_unit:
                raise unavailable()
            return await function(repository, *args, **kwargs)
        if existing_unit is not None and not existing_unit.completed:
            raise unavailable()
        operation = capture.operation
        if operation is not None:
            await operation.release()
        fence = operation.read_fence() if operation is not None else primary_authority()
        async with fence:
            capture.hydration_unit = current_unit_of_work("primary")
            try:
                await compare(capture, repository._require_session())
                result = await function(repository, *args, **kwargs)
                await compare(capture, repository._require_session())
                return result
            finally:
                capture.hydration_unit = None

    # Declare the boundary so the native repository does not open an automatic unit
    # before source authorization. SUPPORTS itself opens no connection.
    return transactional(propagation=Propagation.SUPPORTS, read_only=True)(wrapped)


@asynccontextmanager
async def history_read(
    assistants,
    actor,
    tenant,
    *,
    thread_id=None,
    run_id=None,
    owner=None,
    local_only=False,
    operation=None,
    selection=None,
    retry=None,
    busy_page_limit=None,
) -> AsyncIterator[HistoryCapture]:
    owner = owner or actor
    current = _capture.get()
    if current is not None:
        current.assert_current()
        if (current.actor, current.owner, current.tenant) != (actor, owner, tenant):
            raise unavailable()
        if thread_id is not None and current.thread_id != thread_id:
            raise unavailable()
        if run_id is not None and run_id not in current.run_ids:
            raise unavailable()
        yield current
        return
    async with primary_authority(fresh=True):
        session = assistants.threads._require_session()
        if run_id is not None:
            thread_id = await session.scalar(
                select(ChatRun.thread_id).where(ChatRun.id == run_id, ChatRun.tenant_id == tenant)
            )
        if run_id is not None:
            selection = {"run_ids": (run_id,)}
        if not isinstance(thread_id, str):
            raise unavailable()
        identity = await identities(session, owner, tenant, thread_id, selection, live=retry is not None)
        if retry is not None:
            retry.check(identity)
    reader = assistants.source_reader.get() if assistants.source_reader is not None else None
    run_ids = tuple(row[0] for row in identity[1])
    if reader is None and run_ids and not (selection or {}).get("user_prompt_only"):
        from koinon.assistants.history.classification import local_conversation
        from koinon.integrations.content_sources.sync_entities import SourceImportedAsset

        async with primary_authority(fresh=True):
            session = assistants.threads._require_session()
            imported = await session.scalar(
                select(SourceImportedAsset.asset_id).where(SourceImportedAsset.tenant_id == tenant).limit(1)
            )
            if imported is not None and not await session.scalar(
                select(local_conversation(tenant, session))
                .select_from(ChatThread)
                .where(ChatThread.id == thread_id)
            ):
                raise SourceError("unavailable")
    if reader is not None and not (selection or {}).get("user_prompt_only"):
        if local_only:
            operation = await reader.begin(actor, tenant, [])
        for start in range(0, len(run_ids), 100):
            operation = await reader.runs(
                actor, tenant, run_ids[start : start + 100], operation=operation, owner=owner
            )
    capture = HistoryCapture(
        actor,
        owner,
        tenant,
        thread_id,
        identity,
        operation,
        selection=selection or {},
        assistants=assistants,
        retry=retry,
        authority_only=busy_page_limit is not None,
    )
    async with primary_authority(fresh=True):
        await compare(capture, assistants.threads._require_session())
    token = _capture.set(capture)
    try:
        yield capture
        if capture.authority_only:
            await _verify_busy_authority(assistants, capture, run_id, busy_page_limit)
        if operation is not None:
            await operation.release()
        async with primary_authority(fresh=True):
            await compare(capture, assistants.threads._require_session())
    finally:
        capture.active = False
        _capture.reset(token)


async def _verify_busy_authority(assistants, capture, run_id, page_limit):
    """Check the same reader, visible message attachments, results, and memory without building output."""
    from koinon.assistants.memory.projections import MemoryOutputCapture

    subject, tenant = capture.actor, capture.tenant
    if run_id is not None:
        await assistants.owned_run(subject, tenant, run_id)
        return

    await assistants.thread_identity(subject, tenant, capture.thread_id)
    message_ids = capture.selection["message_ids"][:page_limit]
    visible_runs = [row for row in capture.identity[1] if row.message_id in message_ids]
    for row in visible_runs:
        await assistants.authorize_results(subject, tenant, row.id, require_memory=False)
    attachments = assistants._attachment_access()
    if attachments is not None:
        for identifier in message_ids:
            await attachments.summaries_for_message(subject, tenant, capture.thread_id, identifier)
    memory = assistants.memory.get() if assistants.memory is not None else None
    if memory is not None:
        await memory.authorize_many(
            subject,
            tenant,
            tuple(row.id for row in visible_runs),
            captures=tuple(MemoryOutputCapture(row.id, "sequence", row.sequence) for row in visible_runs),
        )


def source_history(*, by="thread", transfer=False, retry_changes=False):
    def decorate(function):
        @wraps(function)
        async def wrapped(self, subject, tenant_id, identifier, *args, **kwargs):
            assistants = getattr(self, "assistants", self)
            reader = kwargs.get("reader_subject") if transfer else None
            # A nested read belongs to its caller's capture and cannot replace it.
            retries = 2 if retry_changes and _capture.get() is None else 0
            retry = _LiveHistoryRetry() if retries else None
            selection = None
            if by == "thread":
                selection = await select_history(assistants, identifier, function.__name__, args, kwargs)
            verify_busy = False
            while True:
                try:
                    async with history_read(
                        assistants,
                        reader or subject,
                        tenant_id,
                        owner=subject,
                        selection=selection,
                        retry=retry,
                        busy_page_limit=kwargs.get("limit", 50) if verify_busy else None,
                        **{f"{by}_id": identifier},
                    ) as capture:
                        if not verify_busy:
                            return await function(self, subject, tenant_id, identifier, *args, **kwargs)
                        await assistants.thread_identity(subject, tenant_id, capture.thread_id)
                    raise ConversationReadBusy()
                except _HistoryChanged:
                    if retry is None or verify_busy:
                        raise
                    # After three unstable reads, check current authority without rendering another response.
                    if retries == 0:
                        verify_busy = True
                    else:
                        retries -= 1

        # Public history reads suspend an ambient replica or write transaction before
        # candidate admission; every subsequent hydration owns a primary read unit.
        return transactional(propagation=Propagation.NOT_SUPPORTED, read_only=True, read_from_primary=True)(
            wrapped
        )

    return decorate


async def release_history():
    """Recheck authority immediately before sending captured excerpts to a model."""
    capture = _capture.get()
    if capture is None:
        raise unavailable()
    capture.assert_current()
    if capture.operation is not None:
        await capture.operation.release()
    if capture.assistants is None:
        raise unavailable()
    async with primary_authority(fresh=True):
        await compare(capture, capture.assistants.threads._require_session())


@asynccontextmanager
async def _title_model_boundary():
    """Keep a title's public read grant in its owning task while the model runs."""
    capture = _capture.get()
    if capture is None:
        raise unavailable()
    capture.assert_current()
    if capture.selection.get("user_prompt_only") is not True:
        raise unavailable()
    if capture.hydration_unit is not None or any(
        unit is not None and not unit.completed
        for unit in (current_unit_of_work(name) for name in ("primary", "canon", "structured"))
    ):
        raise unavailable()
    await release_history()
    token = _capture.set(None)
    try:
        yield
    finally:
        _capture.reset(token)
    await release_history()


def current_history_reader(owner):
    capture = _capture.get()
    if capture is None:
        return owner
    capture.assert_current()
    return capture.actor


async def select_history(assistants, thread_id, method, args, kwargs):
    """Choose bounded identities, never bodies, for the requested history operation."""
    from pyfly.kernel import InvalidRequestException

    if method in {"snapshot", "authorize_output"}:
        ids = tuple(args[0] if args else kwargs.get("message_ids", ()))
        if not 1 <= len(ids) <= 200 or len(set(ids)) != len(ids):
            raise InvalidRequestException("Choose distinct conversation messages", code="INVALID_SELECTION")
        return {"message_ids": ids}
    async with primary_authority(fresh=True):
        session = assistants.threads._require_session()
        if method == "propose":
            ids = tuple(
                await session.scalars(
                    select(ChatRun.id)
                    .where(ChatRun.thread_id == thread_id, ChatRun.status.in_(("completed", "running")))
                    .order_by(ChatRun.created_at.desc(), ChatRun.id.desc())
                    .limit(2)
                )
            )
            return {"run_ids": ids, "user_prompt_only": True}
        if method == "message_page":
            limit = kwargs.get("limit", 50)
            if type(limit) is not int or not 1 <= limit <= 100:
                raise InvalidRequestException("Choose a message limit from 1 to 100", code="INVALID_PAGE")
            statement = select(ChatMessage.id).where(ChatMessage.thread_id == thread_id)
            before = kwargs.get("before")
            if before:
                try:
                    if len(before) > 512:
                        raise ValueError()
                    stamp, identifier = json.loads(
                        base64.urlsafe_b64decode(before + "=" * (-len(before) % 4))
                    )
                    moment = datetime.fromisoformat(stamp)
                    if moment.tzinfo is None or not isinstance(identifier, str):
                        raise ValueError()
                except (ValueError, TypeError, KeyError) as error:
                    raise InvalidRequestException("Invalid message cursor", code="INVALID_CURSOR") from error
                statement = statement.where(
                    or_(
                        ChatMessage.created_at < moment,
                        and_(ChatMessage.created_at == moment, ChatMessage.id < identifier),
                    )
                )
            ids = tuple(
                await session.scalars(
                    statement.order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc()).limit(limit + 1)
                )
            )
            return {"message_ids": ids}
        # Metadata alone carries no implicit grant to any run or message body.
        return {"run_ids": ()}


def captured_ids(entity):
    capture = _capture.get()
    if capture is None:
        return None
    capture.assert_current()
    index = {ChatRun: 1, ChatMessage: 2, ToolResult: 3, ChatEvent: 4}[entity]
    return tuple(row[0] for row in capture.identity[index])


def captured_predicate(entity):
    identifiers = captured_ids(entity)
    return true() if identifiers is None else entity.id.in_(identifiers)


def has_history_capture():
    capture = _capture.get()
    if capture is None:
        return False
    capture.assert_current()
    return True
