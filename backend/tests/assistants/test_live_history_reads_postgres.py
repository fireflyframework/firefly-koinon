# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A reader overlapping a worker commit sees one fully authorized history version."""

import asyncio
from contextlib import asynccontextmanager
from contextvars import Context
from functools import partial
from unittest.mock import Mock

import pytest
from test_memory_authority_postgres import pg_assistants as pg_assistants
from test_service import configured

from koinon.answers.dtos import EvidenceAnswerPlan
from koinon.assistants import source_reads
from koinon.assistants.entities import ChatMessage
from koinon.assistants.queue import AssistantQueue
from koinon.catalog.errors import AccessDenied
from koinon.catalog.repositories import MembershipRepository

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


async def test_worker_completion_returns_fresh_page_at_original_cursor(live_read, monkeypatch):
    surface, read, run, queue, _ = live_read
    completed = False

    async def finish():
        nonlocal completed
        if not completed:
            await queue.release_answer(
                run.id,
                "live-worker",
                EvidenceAnswerPlan(outcome="insufficient_evidence"),
                "en",
                refusal_code="KNOWLEDGE_ONLY",
            )
            await queue.finish(run.id, "live-worker")
            completed = True

    overlap(monkeypatch, finish)
    result = await read()
    assert completed
    if surface == "events":
        ids = [int(event["id"]) for event in result]
        assert ids == sorted(set(ids)) and min(ids) > run.sequence
        assert result[-1]["type"] == "completed"
        assert any(event["type"] == "message_delta" for event in result)
    else:
        [message] = result["items"]
        assert (message["id"], message["status"]) == (run.message_id, "completed")
        assert message["text"]


async def test_changing_history_stops_after_three_attempts(live_read, monkeypatch):
    _, read, run, queue, _ = live_read
    writes = 0

    async def advance():
        nonlocal writes
        writes += 1
        assert writes <= 3, "read kept retrying while the worker advanced"
        await queue.append(run.id, "live-worker", "message_delta", {"text": "."})

    overlap(monkeypatch, advance)
    with pytest.raises(AccessDenied) as denied:
        await read()
    assert denied.value.code == "CONVERSATION_READ_CHANGED" and writes == 3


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
