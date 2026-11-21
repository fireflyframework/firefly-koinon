# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Compare recorded context using the active primary session and deployment policy."""

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from sqlalchemy import text

from koinon.answers.memory_origin_publication import MemoryOriginEnvironment
from koinon.answers.release_proof_dtos import ReleaseProofIdentity, ReleaseProofRequest

if TYPE_CHECKING:
    from koinon.answers.release_proof_repository import AnswerReleaseProofRepository


@dataclass(frozen=True)
class RecordedReleaseContext:
    repository: "AnswerReleaseProofRepository"
    environment: Callable[[], MemoryOriginEnvironment | None]

    async def compare_context(
        self, requests: tuple[ReleaseProofRequest, ...]
    ) -> tuple[ReleaseProofIdentity, ...]:
        return await compare_recorded_context(self.repository, requests, self.environment())


async def compare_recorded_context(
    repository: "AnswerReleaseProofRepository",
    requests: tuple[ReleaseProofRequest, ...],
    environment: MemoryOriginEnvironment | None = None,
) -> tuple[ReleaseProofIdentity, ...]:
    if len(requests) > 200 or len({request.release_result_id for request in requests}) != len(requests):
        raise ValueError("proof comparison requires at most 200 distinct releases")
    if not requests:
        return ()
    payload = [request.model_dump(mode="json") for request in requests]
    if environment is not None:
        context = asdict(environment)
        for item in payload:
            item["memory_environment"] = context
    result = await repository._require_session().execute(
        text("SELECT value FROM public.koinon_compare_release_context(CAST(:requests AS jsonb)) value"),
        {"requests": json.dumps(payload)},
    )
    return tuple(ReleaseProofIdentity.model_validate(row[0]) for row in result)
