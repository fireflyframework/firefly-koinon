# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Workers can start independent answers together on the migrated audit schema."""

import asyncio
import json
from collections import Counter
from unittest.mock import AsyncMock

import pytest
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pyfly.agentic.models import ModelFactory
from sqlalchemy import event, text
from test_memory_authority_postgres import pg_assistants as pg_assistants
from test_service import configured

from koinon.assistants.execution import AssistantExecutor
from koinon.assistants.probe import ProviderProbe
from koinon.assistants.queue import AssistantQueue
from koinon.assistants.worker import run_consumers
from koinon.catalog.entities import Membership
from koinon.catalog.repositories import MembershipRepository
from koinon.catalog.service import CatalogService
from koinon.operations.settings import OperationalSettings
from koinon.workers.admission import WorkAdmission, WorkAdmissionSettings

pytestmark = [
    pytest.mark.integration,
    pytest.mark.parametrize("pg_assistants", [{"migrated_primary": True}], indirect=True),
]


async def test_simultaneous_workers_complete_once_per_run(pg_assistants, monkeypatch):
    service, context, sessions = pg_assistants
    monkeypatch.setattr(
        ProviderProbe,
        "check",
        AsyncMock(
            return_value=[{"id": "connection", "status": "passed"}, {"id": "models", "status": "passed"}]
        ),
    )
    provider, agent = await configured(service)
    await service.validate_provider("issuer|admin", "north", provider["id"])
    queue = context.get_bean(AssistantQueue)
    executor = context.get_bean(AssistantExecutor)
    catalog = context.get_bean(CatalogService)
    actors = ("issuer|alice", "issuer|bob", "issuer|carol")
    barrier = asyncio.Barrier(len(actors))

    async def respond(messages, info):
        # All models must enter before any model is allowed to return an answer.
        await barrier.wait()
        plan = {"outcome": "insufficient_evidence", "language": "en", "quotes": [], "values": []}
        yield {0: DeltaToolCall(name=info.output_tools[0].name, json_args=json.dumps(plan))}

    monkeypatch.setattr(
        ModelFactory, "build_with_secret", lambda *args: FunctionModel(stream_function=respond)
    )
    assets = {}
    for actor in actors:
        await context.get_bean(MembershipRepository).save(
            Membership(id=actor, subject=actor, tenant_id="north", role="viewer")
        )
        parent_id = None
        for kind in ("workspace", "project", "collection", "source", "document"):
            entry = await catalog.create(
                "issuer|admin", "north", kind=kind, name=f"{actor} {kind}", parent_id=parent_id
            )
            parent_id = entry.id
        assets[actor] = entry
    execute = executor.execute

    async def run_wave(expected, *, hold_fence):
        stop = asyncio.Event()
        finished = set()

        async def execute_and_signal(run_id, worker_id):
            await execute(run_id, worker_id)
            finished.add(run_id)
            if finished == expected.keys():
                stop.set()

        monkeypatch.setattr(executor, "execute", execute_and_signal)
        admission = WorkAdmission(WorkAdmissionSettings(worker_capacity=len(actors)))
        async with asyncio.timeout(30), asyncio.TaskGroup() as group, sessions.begin() as blocker:
            if hold_fence:
                # A long maintenance lock forces a real claim to roll back. The consumer
                # must survive exhaustion, then claim the still-queued run exactly once.
                await blocker.execute(text("SELECT id FROM koinon_release_integrity_revision FOR UPDATE"))
                timed_out = asyncio.Event()
                engine = blocker.bind.sync_engine

                def on_error(ctx):
                    if getattr(ctx.original_exception, "sqlstate", None) == "55P03":
                        timed_out.set()

                event.listen(engine, "handle_error", on_error)
            group.create_task(
                run_consumers(
                    queue,
                    executor,
                    OperationalSettings(worker_concurrency=len(actors)),
                    stop=stop,
                    admission=admission,
                )
            )
            if hold_fence:
                try:
                    await timed_out.wait()
                finally:
                    event.remove(engine, "handle_error", on_error)

    for wave in range(2):
        expected = {}
        for actor in actors:
            thread = await service.create_thread(actor, "north", {"title": "Scoped question"})
            submitted = await service.submit(
                actor,
                "north",
                thread["id"],
                {
                    "agent_id": agent["id"],
                    "message": "What evidence is available?",
                    "scope": {"asset_ids": [assets[actor].id]},
                    "client_request_id": f"{actor}-{wave}",
                },
            )
            expected[submitted["run_id"]] = actor

        await run_wave(expected, hold_fence=wave == 0)
        for run_id, actor in expected.items():
            run = await service.runs.find_by_id(run_id)
            assert (run.status, run.attempts) == ("completed", 1)
            results = await service.results.find_all(run_id=run_id)
            counts = Counter(row.kind for row in results)
            assert (counts["generation"], counts["answer_release"]) == (1, 1)
            events = await service.run_events(actor, "north", run_id)
            kinds = Counter(event["type"] for event in events)
            assert (kinds["completed"], kinds["failed"], kinds["message_reset"]) == (1, 0, 0)


async def test_expired_lease_rolls_back_generation_blocked_on_audit(pg_assistants, monkeypatch):
    from pyfly.kernel import ConflictException

    import koinon.assistants.queue as queue_module

    service, context, sessions = pg_assistants
    _, agent = await configured(service)
    actor, worker = "issuer|admin", "worker"
    thread = await service.create_thread(actor, "north", {"title": "Lease race"})
    await service.submit(
        actor,
        "north",
        thread["id"],
        {
            "agent_id": agent["id"],
            "message": "What evidence is available?",
            "client_request_id": "lease-race",
        },
    )
    queue = context.get_bean(AssistantQueue)
    run = await queue.claim(worker)
    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks, sessions.begin() as blocker:
        await blocker.execute(text("SELECT id FROM koinon_release_integrity_revision FOR UPDATE"))
        blocker_pid = await blocker.scalar(text("SELECT pg_backend_pid()"))

        async def start():
            with pytest.raises(ConflictException) as error:
                await queue.begin_generation(run.id, worker, model_id="test", model_class="test", api="chat")
            assert error.value.code == "RUN_LEASE_LOST"

        tasks.create_task(start())
        while not await blocker.scalar(
            text("SELECT EXISTS(SELECT FROM pg_locks WHERE NOT granted AND :pid=ANY(pg_blocking_pids(pid)))"),
            {"pid": blocker_pid},
        ):
            pass
        # Advance the application clock after PostgreSQL confirms the INSERT is waiting.
        monkeypatch.setattr(queue_module, "timestamp", lambda: run.lease_until)
    results = await service.results.find_all(run_id=run.id)
    assert [row.id for row in results if row.kind == "generation"] == []
