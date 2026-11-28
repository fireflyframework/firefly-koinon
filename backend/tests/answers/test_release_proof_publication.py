# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Preserve original release selection while adding trusted attestations."""

from contextlib import suppress
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from koinon.answers.contexts import context_hash
from koinon.assistants.entities import ToolResult
from koinon.assistants.service import AssistantService


@pytest.mark.parametrize(
    "reset,expected",
    [
        (None, {"old", "new", "old-pin", "new-pin", "artifact", "refusal"}),
        (0, {"new", "new-pin", "artifact", "refusal"}),
        (5, {"new", "new-pin", "artifact", "refusal"}),
        (20, {"artifact", "refusal"}),
    ],
)
async def test_original_selection_preserves_reset_and_current_generation_semantics(reset, expected):
    now = datetime.now(UTC)
    rows = [
        ToolResult(
            id="old",
            run_id="run",
            kind="generation",
            payload={"generation": {"start_sequence": 1}},
            created_at=now,
        ),
        ToolResult(
            id="new",
            run_id="run",
            kind="generation",
            payload={"generation": {"start_sequence": 10}},
            created_at=now + timedelta(seconds=1),
        ),
        ToolResult(id="old-pin", run_id="run", kind="search", payload={"generation_id": "old"}),
        ToolResult(id="new-pin", run_id="run", kind="search", payload={"generation_id": "new"}),
        ToolResult(id="artifact", run_id="run", kind="search", payload={}),
        ToolResult(
            id="refusal",
            run_id="run",
            kind="answer_release",
            payload={
                "release": {"publication_sequence": 30},
                "generation_id": None,
                "reset_sequence": reset or 0,
                "seal_sha256": "a" * 64,
                "context_sha256": context_hash("a" * 64, reset or 0),
            },
        ),
    ]

    class Events:
        async def latest_reset(self, _run_id):
            return reset

    class Messages:
        async def find_by_id(self, _message_id):
            return SimpleNamespace(artifacts=[{"id": "artifact", "run_id": "run"}])

    service = SimpleNamespace(events=Events(), message_repository=Messages())
    selected = await AssistantService.active_results(
        service, SimpleNamespace(id="run", message_id="message"), rows
    )
    assert {row.id for row in selected} == expected


@pytest.mark.asyncio
async def test_cancelled_publication_cannot_issue_trusted_evidence(monkeypatch):
    import asyncio

    import koinon.answers.release_proofs as proofs

    unit = SimpleNamespace(completed=False, read_only=False)
    monkeypatch.setattr(proofs, "current_unit_of_work", lambda _name: unit)

    async def cancelled_publisher():
        task = asyncio.current_task()
        value = proofs._Publication(task, unit, None, "run", "worker", "release", (), None, None)
        token = proofs._publication.set(value)
        try:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await asyncio.Future()
            with pytest.raises(proofs.PublicationRejected):
                proofs.current_publication()
        finally:
            value.active = False
            proofs._publication.reset(token)

    await asyncio.create_task(cancelled_publisher())


def memory_release_capture():
    from koinon.answers.release_proof_dtos import ReleaseProofCapture, ReleaseProofHeader

    return ReleaseProofCapture(
        header=ReleaseProofHeader(
            release_result_id="release",
            tenant_id="tenant",
            thread_id="thread",
            owner_subject="owner",
            run_id="run",
            message_id="message",
            user_message_id="question",
            generation_id=None,
            generation_start_sequence=None,
            generation_created_at=None,
            reset_sequence=0,
            publication_sequence=1,
            policy_version="knowledge-only-v1",
            outcome="refused",
            canonical_seal_sha256="a" * 64,
            release_native_sha256="b" * 64,
            message_native_sha256="c" * 64,
            selection_native_sha256="d" * 64,
            active_selector_sha256="e" * 64,
            pin_count=0,
            source_count=0,
            provenance_complete=True,
        ),
        pins=(),
        sources=(),
        state_sha256="f" * 64,
    )


def memory_claim():
    from koinon.answers.release_proof_dtos import ReleaseProjectionClaim

    return ReleaseProjectionClaim(
        job_id="job",
        claim_token="token",
        revision=1,
        claim_until=datetime.now(UTC) + timedelta(minutes=1),
        tenant_id="tenant",
    )


async def test_memory_permit_is_task_bound_single_use_and_disposed():
    import asyncio
    from dataclasses import replace

    from sqlalchemy.ext.asyncio import AsyncSession

    from koinon.answers.release_backfill import MaintenanceUnit
    from koinon.answers.release_proofs import (
        PublicationRejected,
        _check_memory_verification_permit,
        _memory_verification_scope,
    )

    async with AsyncSession() as session, session.begin():
        unit = MaintenanceUnit(session)
        async with _memory_verification_scope(
            session, memory_release_capture(), maintenance=(unit, memory_claim())
        ) as permit:
            assert _check_memory_verification_permit(permit, session) is permit
            with pytest.raises(PublicationRejected):
                _check_memory_verification_permit(replace(permit), session)

            async def borrowed():
                with pytest.raises(PublicationRejected):
                    _check_memory_verification_permit(permit, session)

            await asyncio.create_task(borrowed())
            _check_memory_verification_permit(permit, session, consume=True)
            with pytest.raises(PublicationRejected):
                _check_memory_verification_permit(permit, session)
        with pytest.raises(PublicationRejected):
            _check_memory_verification_permit(permit, session)


async def test_memory_permit_rejects_expired_claim_and_rolled_back_transaction():
    from sqlalchemy.ext.asyncio import AsyncSession

    from koinon.answers.release_backfill import MaintenanceUnit
    from koinon.answers.release_proofs import (
        PublicationRejected,
        _check_memory_verification_permit,
        _memory_verification_scope,
    )

    async with AsyncSession() as session, session.begin():
        unit = MaintenanceUnit(session)
        expired = memory_claim().model_copy(update={"claim_until": datetime.now(UTC) - timedelta(seconds=1)})
        with pytest.raises(PublicationRejected):
            async with _memory_verification_scope(
                session, memory_release_capture(), maintenance=(unit, expired)
            ):
                pytest.fail("expired claim admitted")
        with pytest.raises(PublicationRejected):
            async with _memory_verification_scope(
                session, memory_release_capture(), maintenance=(unit, memory_claim())
            ) as permit:
                await session.rollback()
                _check_memory_verification_permit(permit, session)


async def test_memory_permit_failure_after_consumption_rolls_back_entire_unit():
    from sqlalchemy.ext.asyncio import AsyncSession

    from koinon.answers.release_backfill import MaintenanceUnit
    from koinon.answers.release_proofs import _check_memory_verification_permit, _memory_verification_scope

    async with AsyncSession() as session, session.begin():
        unit = MaintenanceUnit(session)
        with pytest.raises(RuntimeError, match="writer failed"):
            async with _memory_verification_scope(
                session, memory_release_capture(), maintenance=(unit, memory_claim())
            ) as permit:
                _check_memory_verification_permit(permit, session, consume=True)
                raise RuntimeError("writer failed")
        assert session.get_transaction() is None
