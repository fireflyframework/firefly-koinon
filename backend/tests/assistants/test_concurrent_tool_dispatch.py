# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Independent generations overlap while sibling searches publish evidence in order."""

import asyncio
import json
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pyfly.agentic.models import ModelFactory
from test_memory_authority_postgres import pg_assistants as pg_assistants
from test_service import configured

from koinon.assistants.execution import AssistantExecutor
from koinon.assistants.probe import ProviderProbe
from koinon.assistants.queue import AssistantQueue
from koinon.catalog.entities import Membership
from koinon.catalog.repositories import MembershipRepository
from koinon.catalog.service import CatalogService
from koinon.evidence.dtos import SourceReference
from koinon.knowledge.capture_dtos import CapturedEvidence
from koinon.knowledge.evidence_capture import NativeKnowledgeEvidence
from koinon.organization_knowledge.runtime import current_snapshot

pytestmark = [
    pytest.mark.integration,
    pytest.mark.parametrize("pg_assistants", [{"migrated_primary": True}], indirect=True),
]


async def test_generations_overlap_and_each_dispatches_sibling_searches_in_order(pg_assistants, monkeypatch):
    service, context, _ = pg_assistants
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
    catalog = context.get_bean(CatalogService)
    actors = ("alice", "bob")
    documents, runs = {}, {}
    for actor in actors:
        await context.get_bean(MembershipRepository).save(
            Membership(id=actor, subject=actor, tenant_id="north", role="viewer")
        )
        parent = None
        for kind in ("workspace", "project", "collection", "source", "document"):
            entry = await catalog.create(
                "issuer|admin", "north", kind=kind, name=f"{actor} {kind}", parent_id=parent
            )
            parent = entry.id
        documents[actor] = entry
        thread = await service.create_thread(actor, "north", {"title": "Document quotations"})
        submitted = await service.submit(
            actor,
            "north",
            thread["id"],
            {
                "agent_id": agent["id"],
                "message": "Quote both passages.",
                "scope": {"asset_ids": [entry.id]},
                "client_request_id": actor,
            },
        )
        runs[actor] = await queue.claim(actor)
        assert runs[actor].id == submitted["run_id"]

    first_search_entered = asyncio.Event()
    finish_first_search = asyncio.Event()
    questions = ("first", "second")

    async def search(subject, tenant, *, question, asset_ids, **kwargs):
        document = documents[subject]
        assert tenant == "north"
        assert asset_ids == [document.id]
        if subject == actors[0] and question == "first":
            first_search_entered.set()
            await finish_first_search.wait()
        assert current_snapshot(subject, tenant) is not None
        quote = f"The {subject} {question} passage."
        reference = SourceReference(
            id=f"{subject}-{question}",
            asset_id=document.id,
            source_id=document.parent_id,
            title=document.name,
            kind="document",
            chunk_id=question,
            quote=quote,
            used_revision="chunk-sha256:" + sha256(quote.encode()).hexdigest(),
        )
        data = {"hits": [{"asset_id": document.id, "id": question, "title": document.name, "text": quote}]}
        return CapturedEvidence(data, (reference,), True)

    async def streamed(messages, info):
        returns = [
            part
            for message in messages
            for part in message.parts
            if isinstance(part, ToolReturnPart) and part.tool_name == "search_knowledge"
        ]
        if not returns:
            yield {
                index: DeltaToolCall(name="search_knowledge", json_args=json.dumps({"question": question}))
                for index, question in enumerate(questions)
            }
            return
        facts = [part.content["answer_facts"][0] for part in returns]
        plan = {
            "outcome": "answer",
            "language": "en",
            "quotes": [{"fact_id": fact["id"], "quote": fact["text"]} for fact in facts],
            "values": [],
        }
        yield {0: DeltaToolCall(name=info.output_tools[0].name, json_args=json.dumps(plan))}

    context.container.register_instance(NativeKnowledgeEvidence, SimpleNamespace(search=search))
    monkeypatch.setattr(
        ModelFactory, "build_with_secret", lambda *args: FunctionModel(stream_function=streamed)
    )
    executor = context.get_bean(AssistantExecutor)
    first, second = actors
    # Stagger the database writes. A process-wide dispatch lock would prevent the second
    # generation from finishing while the first is waiting inside its native tool.
    async with asyncio.timeout(30), asyncio.TaskGroup() as group:
        group.create_task(executor.generate(runs[first].id, first))
        await first_search_entered.wait()
        await executor.generate(runs[second].id, second)
        finish_first_search.set()

    for actor, run in runs.items():
        events = await service.run_events(actor, "north", run.id)
        activity = [event["data"]["tool_activity"] for event in events if "tool_activity" in event["data"]]
        assert [row["status"] for row in activity] == ["queued", "running", "completed"] * len(questions)
        results = await service.results.find_all(run_id=run.id)
        evidence = {row.id: row.payload["data"]["hits"][0] for row in results if row.kind == "search"}
        completed = [row["result_id"] for row in activity if row["status"] == "completed"]
        assert [(evidence[key]["asset_id"], evidence[key]["id"]) for key in completed] == [
            (documents[actor].id, question) for question in questions
        ]
        message = await service.message_repository.find_by_id(run.message_id)
        assert message.answer_policy["outcome"] == "grounded"
        for author in actors:
            for question in questions:
                assert (f"The {author} {question} passage." in message.text) == (author == actor)
