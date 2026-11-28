# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""An initial history conflict is a JSON problem before either transport exposes content."""

import asyncio
from contextlib import asynccontextmanager
from contextvars import Context
from functools import partial

import pytest

from koinon.assistants import source_reads
from koinon.assistants.service import AssistantService
from tests.web.chat_seed import seed
from tests.web.http_fixtures import ISSUER, bearer
from tests.web.http_fixtures import client as client


@pytest.mark.parametrize("surface", ["messages", "events"])
@pytest.mark.parametrize(
    ("change", "at"), [("advance", 4), ("reset", 1), ("unknown", 1), ("reset", 4), ("unknown", 4)]
)
def test_busy_and_reset_http_responses_withhold_history(client, monkeypatch, surface, change, at):
    context = client.native_app.state.context
    service = context.get_bean(AssistantService)

    async def prepare():
        run_id = await seed(context, issuer=ISSUER, terminal=False)
        return await service.runs.find_by_id(run_id)

    run = client.portal.call(prepare)
    original = source_reads.history_read
    writes = 0

    async def advance():
        nonlocal writes
        writes += 1
        current = await service.runs.find_by_id(run.id)
        event = {"advance": "tool_activity", "reset": "message_reset", "unknown": "unknown_change"}[change]
        await service.record_event(current, event if writes == at else "tool_activity", {"stage": "starting"})

    @asynccontextmanager
    async def overlapping(*args, **kwargs):
        async with original(*args, **kwargs) as capture:
            yield capture
            if writes < 4:
                await asyncio.create_task(advance(), context=Context())

    monkeypatch.setattr(source_reads, "history_read", overlapping)
    endpoint = f"threads/{run.thread_id}/messages" if surface == "messages" else f"runs/{run.id}/events"
    response = client.get("/api/v1/tenants/north/chat/" + endpoint, headers=bearer())
    assert response.status_code == (409 if change == "advance" else 403), response.text
    assert response.json()["code"] == (
        "CONVERSATION_READ_BUSY" if change == "advance" else "CONVERSATION_READ_CHANGED"
    )
    assert writes == at
    assert "json" in response.headers["content-type"]
    assert (
        "items" not in response.json() and "Árbol" not in response.text and "Second line" not in response.text
    )


def test_open_event_stream_resumes_after_a_busy_poll_at_last_delivered_id(client, monkeypatch):
    context = client.native_app.state.context
    service = context.get_bean(AssistantService)
    run_id = client.portal.call(partial(seed, context, issuer=ISSUER, terminal=False))
    read = service.run_events
    cursors = []
    writes = 0
    original = source_reads.history_read

    async def append():
        nonlocal writes
        writes += 1
        current = await service.runs.find_by_id(run_id)
        await service.record_event(current, "tool_activity", {"stage": "starting"})

    @asynccontextmanager
    async def busy_second_poll(*args, **kwargs):
        async with original(*args, **kwargs) as capture:
            yield capture
            if len(cursors) == 2 and writes < 4:
                await asyncio.create_task(append(), context=Context())

    async def interrupted(subject, tenant, identifier, after):
        cursors.append(after)
        if len(cursors) == 3:
            run = await service.runs.find_by_id(identifier)
            run.status = "completed"
            await service.record_event(run, "completed", {"status": "completed"})
        return await read(subject, tenant, identifier, after)

    monkeypatch.setattr(source_reads, "history_read", busy_second_poll)
    monkeypatch.setattr(service, "run_events", interrupted)
    response = client.get(f"/api/v1/tenants/north/chat/runs/{run_id}/events", headers=bearer())
    assert response.status_code == 200 and cursors == ["0", "1", "1"]
    assert [line for line in response.text.splitlines() if line.startswith("id: ")] == [
        "id: 1",
        "id: 2",
        "id: 3",
        "id: 4",
        "id: 5",
        "id: 6",
    ]
    assert "event: completed" in response.text and "CONVERSATION_READ_BUSY" not in response.text
