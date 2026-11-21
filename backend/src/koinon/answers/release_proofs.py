# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Trusted attestations of the original persisted answer verifier.

The private capability is scoped to the source-authorized queue transaction.
Database publisher credentials are a separate, mandatory trust boundary.
"""

import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from pydantic_core import to_jsonable_python
from pyfly.data.transaction import UnitOfWork, current_unit_of_work
from pyfly.kernel import ConflictException
from sqlalchemy import Text, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, AsyncSessionTransaction
from sqlalchemy.orm import load_only

from koinon.answers.contexts import active_result_rows, current_release_context
from koinon.answers.receipts import AnswerRelease, digest, verified_release
from koinon.answers.release_proof_dtos import ReleaseProjectionClaim, ReleaseProofCapture, ReleaseProofHeader
from koinon.answers.release_proof_repository import AnswerReleaseProofRepository
from koinon.assistants.entities import ChatEvent, ChatMessage, ChatRun, ToolResult
from koinon.assistants.lifecycle import identifier

if TYPE_CHECKING:
    from koinon.assistants.service import AssistantService


class PublicationRejected(ConflictException):
    def __init__(self):
        super().__init__("Answer publication could not be verified", code="ANSWER_PROOF_REJECTED")


class InvalidRetainedRelease(PublicationRejected):
    """The original persisted verifier rejects this exact retained release."""


class ProjectionUnavailable(PublicationRejected):
    """Integrity could not be classified within the bounded projection contract."""


@dataclass
class _CaptureBudget:
    remaining: int = 33554432
    exhausted: bool = False

    def reserve(self, size):
        if size > self.remaining:
            self.exhausted = True
            raise ProjectionUnavailable()
        self.remaining -= size


def _require_memory_repository(repository):
    # A partial installation fails at the existing availability boundary before any write.
    if any(
        not callable(getattr(repository, name, None))
        for name in (
            "prepare_memory_publication",
            "prepare_memory_capture",
            "publish_memory_capture",
        )
    ):
        raise ProjectionUnavailable()
    return repository


@dataclass(eq=False)
class _Publication:
    task: object
    unit: UnitOfWork
    assistants: "AssistantService"
    run_id: str
    worker_id: str
    release_id: str
    identity: tuple
    generation: tuple | None
    reset: int | None
    active: bool = True
    used: bool = False
    verification_reserved: bool = False
    attempt: int | None = None


_publication: ContextVar[_Publication | None] = ContextVar("answer_release_publication", default=None)


@dataclass(frozen=True, slots=True)
class _MemoryPublicationPreparation:
    assistants: "AssistantService"
    publisher: "AnswerReleaseProofPublisher"
    task: object
    run_id: str
    worker_id: str
    attempt: int


async def _prepare_memory_publication(value):
    """Acquire the sentinel and full canonical/source lock set before local write fences."""
    task = asyncio.current_task()
    unit = current_unit_of_work("primary")
    if (
        type(value) is not _MemoryPublicationPreparation
        or value.task is not task
        or task is None
        or task.cancelling()
        or unit is None
        or unit.completed
        or unit.read_only
    ):
        raise PublicationRejected()
    publisher = value.publisher
    if (
        publisher is None
        or publisher.repository._require_session() is not value.assistants.runs._require_session()
    ):
        raise PublicationRejected()
    await _require_memory_repository(publisher.repository).prepare_memory_publication(
        value.run_id,
        value.worker_id,
        value.attempt,
    )


def _require_publication(candidate, release_id):
    unit = current_unit_of_work("primary")
    task = asyncio.current_task()
    if (
        type(candidate) is not _Publication
        or candidate is not _publication.get()
        or not candidate.active
        or candidate.used
        or task is None
        or candidate.task is not asyncio.current_task()
        or task.cancelling()
        or candidate.unit is not unit
        or unit is None
        or unit.completed
        or unit.read_only
        or candidate.release_id != release_id
    ):
        raise PublicationRejected()
    return candidate


def current_publication():
    value = _publication.get()
    return _require_publication(value, value.release_id if value is not None else None)


@dataclass(frozen=True, slots=True, eq=False, weakref_slot=True)
class _MemoryVerificationPermit:
    release_id: str
    state_sha256: str
    session: AsyncSession
    transaction: AsyncSessionTransaction
    header: ReleaseProofHeader
    worker_id: str | None = None
    attempt: int | None = None
    maintenance: ReleaseProjectionClaim | None = None


@dataclass
class _MemoryPermitState:
    task: object
    issuer: object
    publication: bool
    seal: str
    consumed: bool = False
    original_verification: object | None = None
    original_environment: object | None = None


_memory_permits: WeakKeyDictionary = WeakKeyDictionary()


def _permit_seal(permit):
    return digest(
        {
            "release": permit.release_id,
            "state": permit.state_sha256,
            "header": permit.header.model_dump(mode="json"),
            "worker": permit.worker_id,
            "attempt": permit.attempt,
            "claim": permit.maintenance.model_dump(mode="json") if permit.maintenance else None,
            "session": id(permit.session),
            "transaction": id(permit.transaction),
        }
    )


def _check_memory_verification_permit(permit, session, *, consume=False):
    """Validate our live issuer, never a caller-supplied callback or context flag."""
    state = _memory_permits.get(permit) if type(permit) is _MemoryVerificationPermit else None
    task = asyncio.current_task()
    if (
        state is None
        or state.consumed
        or task is None
        or task.cancelling()
        or state.task is not task
        or permit.session is not session
        or session.get_transaction() is not permit.transaction
        or not permit.transaction.is_active
        or session.in_nested_transaction()
        or _permit_seal(permit) != state.seal
    ):
        raise PublicationRejected()
    issuer = state.issuer
    if state.publication:
        _require_publication(issuer, permit.release_id)
        if (
            issuer.unit.rollback_only
            or issuer.unit.poisoned
            or issuer.assistants.runs._require_session() is not session
            or issuer.run_id != permit.header.run_id
            or issuer.worker_id != permit.worker_id
        ):
            raise PublicationRejected()
    else:
        claim = permit.maintenance
        if (
            not issuer.active
            or issuer.task is not task
            or issuer.session is not session
            or issuer.transaction is not permit.transaction
            or issuer.repository._require_session() is not session
            or claim is None
            or claim.state == "complete"
            or claim.claim_until <= datetime.now(UTC)
            or claim.tenant_id is not None
            and claim.tenant_id != permit.header.tenant_id
        ):
            raise PublicationRejected()
    if consume:
        state.consumed = True
        if state.publication:
            issuer.used = True
    return permit


@asynccontextmanager
async def _memory_verification_scope(
    session, release, *, publication: _Publication | None = None, maintenance=None
):
    """Reserve one verification in the actual transaction; failure poisons the whole unit.

    Restricted preparation and writers separately check database roles, live workers/claims,
    native fingerprints and complete locks. This capability is not a database authorization.
    """
    from koinon.answers.release_backfill import MaintenanceUnit

    transaction = session.get_transaction() if isinstance(session, AsyncSession) else None
    if (
        type(release) is not ReleaseProofCapture
        or transaction is None
        or not transaction.is_active
        or session.in_nested_transaction()
        or (publication is None) == (maintenance is None)
    ):
        raise PublicationRejected()
    worker = attempt = claim = None
    if publication is not None:
        issuer = _require_publication(publication, release.header.release_result_id)
        if issuer.verification_reserved:
            raise PublicationRejected()
        worker = issuer.worker_id
        attempt = issuer.attempt
        if attempt is None or attempt < 1:
            raise PublicationRejected()
    else:
        if not isinstance(maintenance, tuple) or len(maintenance) != 2:
            raise PublicationRejected()
        issuer, claim = maintenance
        if type(issuer) is not MaintenanceUnit or type(claim) is not ReleaseProjectionClaim:
            raise PublicationRejected()
        if (
            issuer.verification_reserved
            or claim.state == "complete"
            or claim.claim_until <= datetime.now(UTC)
        ):
            raise PublicationRejected()
    issuer.verification_reserved = True
    permit = _MemoryVerificationPermit(
        release.header.release_result_id,
        release.state_sha256,
        session,
        transaction,
        release.header,
        worker,
        attempt,
        claim,
    )
    state = _MemoryPermitState(asyncio.current_task(), issuer, publication is not None, _permit_seal(permit))
    _memory_permits[permit] = state
    try:
        _check_memory_verification_permit(permit, session)
        yield permit
        task = asyncio.current_task()
        if not state.consumed or task is None or task.cancelling():
            raise PublicationRejected()
    except BaseException:
        if publication is not None:
            publication.active = False
            publication.unit.set_rollback_only("Answer integrity publication failed")
        else:
            issuer.active = False
            await session.rollback()
        raise
    finally:
        _memory_permits.pop(permit, None)


def _run_binding(row):
    # Event append changes sequence inside publication; every authority identity stays fixed.
    return tuple(
        (key, digest(to_jsonable_python(value))) for key, value in row._mapping.items() if key != "sequence"
    )


async def _selector(session, run_id):
    reset = await session.scalar(
        select(func.max(ChatEvent.sequence)).where(
            ChatEvent.run_id == run_id, ChatEvent.type == "message_reset"
        )
    )
    generations = (
        await session.execute(
            select(
                ToolResult.id,
                ToolResult.payload["generation"]["start_sequence"].as_integer().label("start_sequence"),
                ToolResult.created_at,
            )
            .where(ToolResult.run_id == run_id, ToolResult.kind == "generation")
            .limit(2001)
        )
    ).all()
    if len(generations) > 2000:
        raise PublicationRejected()
    eligible = [row for row in generations if reset is None or row.start_sequence >= reset]
    current = max(eligible, key=lambda row: (row.start_sequence, row.created_at)) if eligible else None
    return ((current.id, current.start_sequence, current.created_at) if current else None), reset


@asynccontextmanager
async def _publication_scope(assistants, row):
    from koinon.assistants.run_sources import _admission, admitted_run

    admission = _admission.get()
    if (
        admission is None
        or admission.purpose != "release_answer"
        or not admission.write
        or admission.assistants is not assistants
        or _publication.get() is not None
        or not admitted_run(row.subject, row.tenant_id, (row.id,))
    ):
        raise PublicationRejected()
    generation, reset = await _selector(assistants.runs._require_session(), row.id)
    unit = current_unit_of_work("primary")
    if unit is None:
        raise PublicationRejected()
    value = _Publication(
        asyncio.current_task(),
        unit,
        assistants,
        row.id,
        row.worker_id,
        identifier(),
        _run_binding(row),
        generation,
        reset,
        attempt=row.attempts,
    )
    token = _publication.set(value)
    try:
        _require_publication(value, value.release_id)
        yield value
    finally:
        value.active = False
        _publication.reset(token)


async def verify_persisted_release(session, capture, *, release_id=None, budget=None):
    """Run the original Python verifier over bounded, authoritative persisted values."""
    release_id = capture.header.release_result_id if capture is not None else release_id
    identity = (
        await session.execute(
            text(
                "SELECT u.id AS run_id,u.tenant_id,u.thread_id,u.message_id,u.user_message_id,"
                "octet_length(u.reader_source_selection::text) AS selection_bytes "
                "FROM public.koinon_chat_tool_results r JOIN public.koinon_chat_runs u ON u.id=r.run_id "
                "JOIN public.koinon_chat_threads t ON t.id=u.thread_id AND t.tenant_id=u.tenant_id "
                "WHERE r.id=:release AND r.kind='answer_release'"
            ),
            {"release": release_id},
        )
    ).first()
    if identity is None:
        raise InvalidRetainedRelease()
    for entity, maximum in ((ToolResult, 2000), (ChatEvent, 10000)):
        count = await session.scalar(
            select(func.count()).select_from(
                select(entity.id).where(entity.run_id == identity.run_id).limit(maximum + 1).subquery()
            )
        )
        if count > maximum:
            raise ProjectionUnavailable()
    size = await session.scalar(
        text(
            "SELECT coalesce((SELECT sum(octet_length(payload::text)) "
            "FROM public.koinon_chat_tool_results WHERE run_id=:run),0)+"
            "coalesce(octet_length(m.text),0)+coalesce(octet_length(m.citations::text),0)+"
            "coalesce(octet_length(m.artifacts::text),0)+coalesce(octet_length(m.answer_policy::text),0) "
            "FROM public.koinon_chat_messages m WHERE m.id=:message"
        ),
        {"run": identity.run_id, "message": identity.message_id},
    )
    if size is None:
        raise InvalidRetainedRelease()
    if size > 16777216 or (identity.selection_bytes or 0) > 131072:
        raise ProjectionUnavailable()
    if budget is not None:
        budget.reserve(size)
    from koinon.assistants.run_selection import stored_selection
    from koinon.integrations.content_sources.errors import SourceError

    selection = await session.scalar(
        select(ChatRun.reader_source_selection).where(ChatRun.id == identity.run_id)
    )
    try:
        stored_selection(selection)
    except SourceError:
        raise ProjectionUnavailable() from None
    message = await session.scalar(
        select(ChatMessage)
        .where(ChatMessage.id == identity.message_id)
        .options(
            load_only(
                ChatMessage.id,
                ChatMessage.thread_id,
                ChatMessage.role,
                ChatMessage.text,
                ChatMessage.citations,
                ChatMessage.artifacts,
                ChatMessage.answer_policy,
                raiseload=True,
            )
        )
        .execution_options(populate_existing=True)
    )
    rows = list(
        (
            await session.scalars(
                select(ToolResult)
                .where(ToolResult.run_id == identity.run_id)
                .order_by(ToolResult.id)
                .limit(2001)
                .execution_options(populate_existing=True)
            )
        ).all()
    )
    if (
        message is None
        or len(rows) > 2000
        or message.thread_id != identity.thread_id
        or message.role != "assistant"
    ):
        raise InvalidRetainedRelease()
    reset = await session.scalar(
        select(func.max(ChatEvent.sequence)).where(
            ChatEvent.run_id == identity.run_id, ChatEvent.type == "message_reset"
        )
    )
    try:
        active = active_result_rows(rows, reset=reset, run_id=identity.run_id, artifacts=message.artifacts)
        target = next((row for row in active if row.id == release_id and row.kind == "answer_release"), None)
        if target is None or not current_release_context(target.payload, reset or 0):
            raise InvalidRetainedRelease()
        receipt = verified_release(message, active)
        expected = AnswerRelease.model_validate(target.payload.get("release"))
        if (
            receipt is None
            or receipt != expected
            or receipt.tenant_id != identity.tenant_id
            or receipt.run_id != identity.run_id
            or receipt.message_id != identity.message_id
        ):
            raise InvalidRetainedRelease()
    except (ValueError, TypeError, KeyError, AttributeError):
        raise InvalidRetainedRelease() from None
    if (
        sum(
            row.kind == "answer_release" and row.payload.get("release") == target.payload.get("release")
            for row in active
        )
        != 1
    ):
        raise ProjectionUnavailable()
    if capture is not None:
        header = capture.header
        if (
            receipt.generation_id != header.generation_id
            or (reset or 0) != header.reset_sequence
            or digest(receipt.model_dump(mode="json")) != header.canonical_seal_sha256
            or (
                identity.run_id,
                identity.tenant_id,
                identity.thread_id,
                identity.message_id,
                identity.user_message_id,
            )
            != (header.run_id, header.tenant_id, header.thread_id, header.message_id, header.user_message_id)
        ):
            raise ProjectionUnavailable()
    return receipt


async def _load_original_memory(session, capture, release, budget, *, translation_bytes=0):
    """Hydrate only the selected manifest and exact pins after bounded identity preparation."""
    from koinon.assistants.memory.entities import ChatMemoryManifest

    manifest = capture.manifest
    pin_ids = tuple(sorted({pin.id for dependency in capture.dependencies for pin in dependency.result_pins}))
    if len(pin_ids) > 1024:
        raise ProjectionUnavailable()
    memory_size = (
        await session.scalar(
            select(func.coalesce(func.sum(func.octet_length(ToolResult.payload.cast(Text))), 0)).where(
                ToolResult.id.in_(pin_ids)
            )
        )
        if pin_ids
        else 0
    )
    manifest_size = (
        await session.scalar(
            select(func.octet_length(ChatMemoryManifest.manifest_json.cast(Text))).where(
                ChatMemoryManifest.id == manifest.id
            )
        )
        if manifest is not None
        else 0
    )
    answer_size = await session.scalar(
        text(
            "SELECT coalesce((SELECT sum(octet_length(payload::text)) FROM public.koinon_chat_tool_results "
            "WHERE run_id=:run),0)+coalesce(octet_length(text),0)+coalesce(octet_length(citations::text),0)+"
            "coalesce(octet_length(artifacts::text),0)+coalesce(octet_length(answer_policy::text),0) "
            "FROM public.koinon_chat_messages WHERE id=:message"
        ),
        {"run": release.header.run_id, "message": release.header.message_id},
    )
    if (
        manifest_size is None
        or answer_size is None
        or memory_size + manifest_size + answer_size + translation_bytes > 16777216
    ):
        raise ProjectionUnavailable()
    budget.reserve(memory_size + manifest_size + translation_bytes)
    manifest_row = (
        await session.scalar(
            select(ChatMemoryManifest)
            .where(ChatMemoryManifest.id == manifest.id)
            .execution_options(populate_existing=True)
        )
        if manifest is not None
        else None
    )
    rows = (
        tuple(
            (
                await session.scalars(
                    select(ToolResult)
                    .where(ToolResult.id.in_(pin_ids))
                    .order_by(ToolResult.id)
                    .limit(1025)
                    .execution_options(populate_existing=True)
                )
            ).all()
        )
        if pin_ids
        else ()
    )
    if len(rows) != len(pin_ids) or manifest is not None and manifest_row is None:
        raise ProjectionUnavailable()
    return manifest_row, rows


def _original_environment(permit):
    from koinon.answers.memory_origin_publication import MemoryOriginEnvironment

    state = _memory_permits.get(permit)
    if state is None:
        raise PublicationRejected()
    if not state.publication:
        return MemoryOriginEnvironment.from_maintenance()
    provider = state.issuer.assistants.memory
    memory = provider.get() if provider is not None else None
    return MemoryOriginEnvironment.from_memory(memory) if memory is not None else None


async def _verified_memory(repository, session, release, before, permit, budget):
    from koinon.assistants.memory.integrity import verify_memory_capture

    if before is None:
        raise ProjectionUnavailable()
    _check_memory_verification_permit(permit, session)
    from koinon.answers.memory_origin_publication import (
        attachment_verifications,
        origin_verification,
        protected_translation_bytes,
    )

    env = _original_environment(permit) if before.manifest and before.manifest.authority_sha256 else None
    origin_first = await repository.original_origin_observation(permit, env, bodies=True) if env else None
    first = (
        await repository.original_attachment_observations(permit, bodies=True) if before.dependencies else ()
    )
    manifest_row, rows = await _load_original_memory(
        session, before, release, budget, translation_bytes=protected_translation_bytes(first, origin_first)
    )
    second = (
        await repository.original_attachment_observations(permit, bodies=False) if before.dependencies else ()
    )
    after = await repository.prepare_memory_capture(
        permit.release_id,
        claim=permit.maintenance,
        worker_id=permit.worker_id,
        attempt=permit.attempt,
    )
    if after is None:
        raise ProjectionUnavailable()
    origin_second = (
        await repository.original_origin_observation(permit, env, bodies=False) if origin_first else None
    )
    verified = verify_memory_capture(
        permit,
        before,
        manifest_row,
        rows,
        after,
        attachments=attachment_verifications(before, first, second),
        origin=origin_verification(origin_first, origin_second),
    )
    from koinon.answers.recorded_source_publication import bind_source_originals

    bind_source_originals(verified, permit, rows)
    if verified.origin is not None or verified.attachments:
        state = _memory_permits[permit]
        state.original_verification = verified
        state.original_environment = env
    return verified


def _verified_original_environment(permit, verified):
    from koinon.assistants.memory.integrity import unavailable

    state = _memory_permits.get(permit)
    if state is None or state.original_verification is not verified:
        raise unavailable()
    return state.original_environment


class AnswerReleaseProofPublisher:
    def __init__(self, repository: AnswerReleaseProofRepository):
        self.repository = repository

    async def publish_verified_release(self, admission, release_id):
        value = _require_publication(admission, release_id)
        try:
            return await self._publish(value, release_id)
        except BaseException:
            value.active = False
            value.unit.set_rollback_only("Answer integrity publication failed")
            raise

    async def _publish(self, value, release_id):
        _require_memory_repository(self.repository)
        from koinon.assistants.run_sources import _identity

        session = self.repository._require_session()
        if session is not value.assistants.runs._require_session():
            raise PublicationRejected()
        await session.flush()
        row = (await _identity(value.assistants, value.run_id, value.worker_id))[0]
        if _run_binding(row) != value.identity:
            raise PublicationRejected()
        generation, reset = await _selector(session, value.run_id)
        if (generation, reset) != (value.generation, value.reset):
            raise PublicationRejected()
        capture = await self.repository.capture(release_id)
        if capture is None:
            raise PublicationRejected()
        before = await self.repository.prepare_memory_capture(
            release_id,
            worker_id=value.worker_id,
            attempt=row.attempts,
        )
        from koinon.assistants.memory.integrity import discard_verified_memory_capture

        async with _memory_verification_scope(session, capture, publication=value) as permit:
            budget = _CaptureBudget()
            await verify_persisted_release(session, capture, budget=budget)
            verified = await _verified_memory(self.repository, session, capture, before, permit, budget)
            try:
                identity = await self.repository.publish(
                    capture, worker_id=value.worker_id, attempt=row.attempts
                )
                await self.repository.publish_memory_capture(verified)
                return identity
            finally:
                discard_verified_memory_capture(verified)
