# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Fresh retained-file checks at the boundary of a paused folder policy upgrade."""

from dataclasses import asdict, dataclass
from typing import Literal, Protocol
from uuid import UUID


class PausedPolicyVerifier(Protocol):
    async def verify(self, challenge_id: UUID, object_id: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class PausedPolicyOperation:
    tenant: str
    owner: str
    mapping: str
    validation: UUID
    operation: UUID
    purpose: Literal["review", "apply"]
    session_hash: str
    request: str

    def parameters(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class DurablePolicyProof:
    operation_id: UUID
    scope: PausedPolicyOperation
