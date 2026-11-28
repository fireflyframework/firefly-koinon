# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A reader overlapping a worker commit sees one fully authorized history version."""

import asyncio
from contextlib import asynccontextmanager
from contextvars import Context
from functools import partial
from unittest.mock import Mock

import pytest
from pyfly.kernel import ConflictException
from test_memory_authority_postgres import pg_assistants as pg_assistants
from test_service import configured

from koinon.answers.dtos import EvidenceAnswerPlan
from koinon.assistants import source_reads
from koinon.assistants.entities import ChatMessage
from koinon.assistants.queue import AssistantQueue
from koinon.catalog.errors import AccessDenied
from koinon.catalog.repositories import MembershipRepository
from koinon.knowledge.capture_dtos import CapturedEvidence

pytestmark = pytest.mark.integration
OWNER = "issuer|admin"


@pytest.fixture(params=["events", "messages"])
async def live_read(pg_assistants, request):
    service, context, _ = pg_assistants
    _, agent = await configured(service)
    thread = await service.create_thread(OWNER, "north", {})
    admitted = await service.submit(
        OWNER,
        "north",
        thread["id"],
        {"agent_id": agent["id"], "message": "A question", "client_request_id": "live-read"},
    )
    queue = context.get_bean(AssistantQueue)
    run = await queue.claim("live-worker")
    assert run.id == admitted["run_id"]

    if request.param == "events":
        read = partial(service.run_events, OWNER, "north", run.id, after=run.sequence)
    else:
        await service.message_repository.save(
            ChatMessage(id="later-message", thread_id=thread["id"], role="user", text="Later question")
        )
        head = await service.message_page(OWNER, "north", thread["id"], limit=1)
        assert head["items"][0]["id"] == "later-message" and head["next_cursor"]
        read = partial(
            service.message_page, OWNER, "north", thread["id"], limit=1, before=head["next_cursor"]
        )

    return request.param, read, run, queue, context


def overlap(monkeypatch, commit):
    """Commit on the writer connection after the response is built but before its final comparison."""
    original = source_reads.history_read

    @asynccontextmanager
    async def changing(*args, **kwargs):
        async with original(*args, **kwargs) as capture:
            yield capture
            await asyncio.create_task(commit(), context=Context())

    attempts = Mock(wraps=changing)
    monkeypatch.setattr(source_reads, "history_read", attempts)
    return attempts


@pytest.mark.parametrize("revoke", [False, True], ids=["authorized", "revoked"])
async def test_worker_completion_returns_fresh_page_at_original_cursor(live_read, monkeypatch, revoke):
    surface, read, run, queue, context = live_read
    await queue.begin_generation(run.id, "live-worker", model_id="model", model_class="local", api="chat")
    data = {"hits": []}
    card_id = await queue.evidence(
        run.id, "live-worker", "search", data, [], capture=CapturedEvidence(data, (), True)
    )
    completed = False

    async def finish():
        nonlocal completed
        if not completed:
            await queue.release_answer(
                run.id,
                "live-worker",
                EvidenceAnswerPlan(outcome="insufficient_evidence"),
                "en",
                refusal_code="ANSWER_SELECTION_INVALID",
            )
            await queue.finish(run.id, "live-worker")
            completed = True
            if revoke:
                await context.get_bean(MembershipRepository).delete_by_id("admin")

    overlap(monkeypatch, finish)
    if revoke:
        with pytest.raises(AccessDenied) as denied:
            await read()
        assert completed and denied.value.code == "ACCESS_DENIED"
        return
    result = await read()
    assert completed
    if surface == "events":
        ids = [int(event["id"]) for event in result]
        assert ids == sorted(set(ids)) and min(ids) > run.sequence
        assert result[-1]["type"] == "completed"
        assert any(event["type"] == "message_delta" for event in result)
        assert not any(event["type"] == "openui_delta" for event in result)
        policy = next(
            event["data"]["answer_policy"] for event in result if event["type"] == "message_metadata"
        )
        assert policy["code"] == "ANSWER_SELECTION_INVALID"
    else:
        [message] = result["items"]
        assert (message["id"], message["status"]) == (run.message_id, "completed")
        assert message["text"] and message["answer_policy"]["code"] == "ANSWER_SELECTION_INVALID"
        assert message["artifacts"] == []
    assert card_id not in str(result)


@pytest.mark.parametrize("revoke_at", [None, 3, 4])
async def test_busy_history_rechecks_authority_after_three_conflicts(live_read, monkeypatch, revoke_at):
    _, read, run, queue, context = live_read
    writes = 0

    async def advance():
        nonlocal writes
        writes += 1
        assert writes <= 4
        await queue.append(run.id, "live-worker", "message_delta", {"text": "."})
        if writes == revoke_at:
            await context.get_bean(MembershipRepository).delete_by_id("admin")

    attempts = overlap(monkeypatch, advance)
    with pytest.raises(AccessDenied if revoke_at else ConflictException) as denied:
        await read()
    assert denied.value.code == ("ACCESS_DENIED" if revoke_at else "CONVERSATION_READ_BUSY")
    assert writes == (3 if revoke_at == 3 else 4)
    assert attempts.call_count == 4


async def test_retry_rechecks_membership_before_releasing_history(live_read, monkeypatch):
    _, read, run, queue, context = live_read

    async def revoke():
        await queue.append(run.id, "live-worker", "message_delta", {"text": "."})
        await context.get_bean(MembershipRepository).delete_by_id("admin")

    attempts = overlap(monkeypatch, revoke)
    with pytest.raises(AccessDenied) as denied:
        await read()
    assert denied.value.code == "ACCESS_DENIED"
    assert attempts.call_count == 2


async def test_reset_between_attempts_denies_the_first_read(live_read, monkeypatch):
    _, read, run, queue, _ = live_read
    original = source_reads.history_read
    attempts = 0

    @asynccontextmanager
    async def change_generation(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            await queue.finish(run.id, "live-worker", code="CONTROLLED_FAILURE")
            await queue.assistants.retry(OWNER, "north", run.id)
            reclaimed = await queue.claim("next-worker")
            assert reclaimed.id == run.id and reclaimed.status == run.status == "running"
        async with original(*args, **kwargs) as capture:
            yield capture
            if attempts == 1:
                await asyncio.create_task(
                    queue.append(run.id, "live-worker", "message_delta", {"text": "."}), context=Context()
                )

    monkeypatch.setattr(source_reads, "history_read", change_generation)
    with pytest.raises(AccessDenied) as denied:
        await read()
    assert denied.value.code == "CONVERSATION_READ_CHANGED" and attempts == 2


@pytest.mark.parametrize("edited", ["prompt", "answer"])
async def test_tool_activity_cannot_hide_a_rewritten_message(live_read, monkeypatch, edited):
    _, read, run, queue, _ = live_read

    async def edit_message():
        await queue.append(run.id, "live-worker", "tool_activity", {"stage": "starting"})
        message_id = run.user_message_id if edited == "prompt" else run.message_id
        message = await queue.assistants.message_repository.find_by_id(message_id)
        message.text = "Edited body"
        await queue.assistants.message_repository.save(message)

    attempts = overlap(monkeypatch, edit_message)
    with pytest.raises(AccessDenied) as denied:
        await read()
    assert denied.value.code == "CONVERSATION_READ_CHANGED" and attempts.call_count == 1
