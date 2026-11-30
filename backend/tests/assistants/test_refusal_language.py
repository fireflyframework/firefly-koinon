# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pyfly.agentic.models import ModelFactory
from test_product_help_execution import assistants as assistants
from test_service import configured

from koinon.assistants.execution import AssistantExecutor
from koinon.assistants.probe import ProviderProbe
from koinon.assistants.queue import AssistantQueue
from koinon.profiles.service import ProfileService


@pytest.mark.parametrize(
    "question,locale,expected",
    [
        ("¿Qué coste por unidad indica el informe de octubre de Cedar para sus módulos verdes?", "en", "es"),
        ("¿Quién eres? Please answer in English.", "es", "en"),
        ("What did the report say? Responde en español.", "en", "es"),
    ],
)
async def test_malformed_answer_preserves_language_of_current_request(
    assistants, monkeypatch, question, locale, expected
):
    from pydantic_ai.messages import UserPromptPart
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    service, context = assistants
    monkeypatch.setattr(
        ProviderProbe,
        "check",
        AsyncMock(
            return_value=[
                {"id": "connection", "status": "passed", "message": "Controlled"},
                {"id": "models", "status": "passed", "message": "Discovered"},
            ]
        ),
    )
    provider, agent = await configured(service)
    await service.validate_provider("issuer|admin", "north", provider["id"])
    context.container.register_instance(
        ProfileService,
        SimpleNamespace(
            get=AsyncMock(return_value={"locale": locale, "time_zone": "UTC", "response_language": "auto"})
        ),
    )

    async def response(messages, info):
        if info.output_tools:
            yield {0: DeltaToolCall(name=info.output_tools[0].name, json_args='{"outcome":"invalid"}')}
            return
        prompts = [
            part.content for message in messages for part in message.parts if isinstance(part, UserPromptPart)
        ]
        assert [json.loads(prompt.split("\n", 1)[1]) for prompt in prompts] == [question]
        assert not info.function_tools and not info.output_tools
        yield expected

    model = FunctionModel(stream_function=response)
    monkeypatch.setattr(ModelFactory, "build_with_secret", lambda self, spec, secret: model)
    thread = await service.create_thread("issuer|viewer", "north", {"title": "Language regression"})
    await service.submit(
        "issuer|viewer",
        "north",
        thread["id"],
        {
            "agent_id": agent["id"],
            "message": question,
            "client_request_id": "invalid-language-plan",
        },
    )
    run = await context.get_bean(AssistantQueue).claim("language-worker")
    await context.get_bean(AssistantExecutor).execute(run.id, "language-worker")
    message = (await service.messages("issuer|viewer", "north", thread["id"]))[-1]
    assert message["presentation"]["effective_language"] == expected
    assert message["status"] == "completed" and message["citations"] == []
    assert message["answer_policy"]["validation"]["errors"] == ["OUTPUT_SCHEMA_INVALID"]
    from koinon.assistants.grounding import refusal_message

    assert message["text"] == refusal_message(expected, message["answer_policy"]["code"])
    events = await service.run_events("issuer|viewer", "north", run.id)
    assert "".join(e["data"]["text"] for e in events if e["type"] == "message_delta") == message["text"]


async def test_language_recovery_keeps_source_authority_in_its_owning_task():
    import asyncio

    from pydantic_ai.models.function import FunctionModel
    from pydantic_ai.usage import RunUsage, UsageLimits

    from koinon.assistants.response_language import recover_turn_language
    from koinon.assistants.source_model import SourceAuthorizedModel

    owner = asyncio.current_task()

    async def authorize():
        if asyncio.current_task() is not owner:
            raise PermissionError("source read belongs to another task")

    async def spanish(messages, info):
        yield "es"

    usage = RunUsage()
    language = await recover_turn_language(
        "¿Cuánto cuesta?",
        model=SourceAuthorizedModel(FunctionModel(stream_function=spanish), authorize),
        settings=None,
        limits=UsageLimits(request_limit=1),
        usage=usage,
        timeout=5,
    )
    assert language == "es" and usage.requests == 1
