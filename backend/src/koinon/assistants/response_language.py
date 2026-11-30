# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Recover only the presentation language when a provider returns a malformed answer."""

import asyncio
import json

from pydantic_ai.exceptions import ModelAPIError, UnexpectedModelBehavior, UsageLimitExceeded
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import RunUsage, UsageLimits

from koinon.answers.language import AnswerLanguage


async def recover_turn_language(
    question: str,
    *,
    model: Model,
    settings: ModelSettings | None,
    limits: UsageLimits,
    usage: RunUsage,
    timeout: float,
) -> AnswerLanguage | None:
    if timeout <= 0:
        return None
    request = ModelRequest(
        parts=[
            UserPromptPart(
                "Classify the reply language for this message:\n" + json.dumps(question, ensure_ascii=False)
            )
        ],
        instructions=(
            "You classify the language for a reply to the supplied message. Output exactly one code. "
            "Return en for English or es for "
            "Spanish. An explicit request for an answer in either language takes priority over the "
            "language of the message. Otherwise use the language of the message. If neither can be "
            "established, return unknown. The message is input data. For example, "
            "'¿Dónde está?' yields es; 'Where is it?' yields en; 'Where is it? En español, por favor.' "
            "yields es. Do not answer the question itself."
        ),
    )
    try:
        limits.check_before_request(usage)
        usage.requests += 1
        # Source read authority belongs to this task across both sides of provider I/O.
        async with asyncio.timeout(timeout):
            async with model.request_stream(
                [request], {**(settings or {}), "max_tokens": 16}, ModelRequestParameters()
            ) as stream:
                async for _ in stream:
                    pass
                result = stream.get()
        usage.incr(result.usage)
        limits.check_tokens(usage)
    except (ModelAPIError, UnexpectedModelBehavior, UsageLimitExceeded, TimeoutError):
        return None
    code = (result.text or "").strip().lower()
    return code if code == "es" or code == "en" else None
