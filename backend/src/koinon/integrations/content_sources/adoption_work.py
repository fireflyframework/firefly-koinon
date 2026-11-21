# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Work identifiers accepted by the folder verifier; all evidence is loaded by the receiver."""

from dataclasses import asdict, dataclass
from typing import Literal, Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class AdoptionWork:
    tenant_id: str
    run_id: str
    work_id: str
    observation_id: str
    worker_id: str
    job_attempt: int

    def __post_init__(self):
        for value, limit in (
            (self.tenant_id, 64),
            (self.run_id, 64),
            (self.work_id, 64),
            (self.observation_id, 64),
            (self.worker_id, 128),
        ):
            if (
                type(value) is not str
                or not 0 < len(value) <= limit
                or any(ord(c) < 33 or ord(c) > 126 for c in value)
            ):
                raise ValueError("Invalid folder verification identity")
        if type(self.job_attempt) is not int or not 1 <= self.job_attempt <= 2147483647:
            raise ValueError("Invalid folder verification job attempt")

    @classmethod
    def from_execution(cls, admission, execution):
        pin = admission.items[0]
        return cls(
            execution.tenant_id,
            execution.run_id,
            pin.work_id,
            pin.observation_id,
            execution.worker_id,
            execution.attempt,
        )


@dataclass(frozen=True, slots=True)
class PausedVerificationWork:
    challenge_id: str
    object_id: str

    def __post_init__(self):
        if (
            type(self.challenge_id) is not str
            or len(self.challenge_id) != 36
            or str(UUID(self.challenge_id)) != self.challenge_id
            or type(self.object_id) is not str
            or not 0 < len(self.object_id) <= 64
            or any(ord(c) < 33 or ord(c) > 126 for c in self.object_id)
        ):
            raise ValueError("Invalid paused folder verification identity")


@dataclass(frozen=True, slots=True)
class OperationVerificationWork:
    operation_id: str
    object_id: str
    lease: int

    def __post_init__(self):
        # Both request families use the same canonical UUID and bounded object identity.
        PausedVerificationWork(self.operation_id, self.object_id)
        if type(self.lease) is not int or not 1 <= self.lease < 2**63:
            raise ValueError("Invalid operation verification lease")


VerificationWork = AdoptionWork | PausedVerificationWork | OperationVerificationWork


class FolderAdoptionVerifier(Protocol):
    async def verify_work(
        self, work: AdoptionWork
    ) -> Literal["settled", "replace", "metadata", "unavailable"]: ...


async def consume_verified_effect(session, work: AdoptionWork, purpose: str, sha256: str, size: int):
    from sqlalchemy import text

    from koinon.integrations.content_sources.file_intake_port import changed

    consumed = await session.scalar(
        text("""
        SELECT public.koinon_consume_folder_verification(:tenant_id,:run_id,:work_id,:observation_id,
                :worker_id,:job_attempt,:purpose,:sha,:size)
    """),
        {**asdict(work), "purpose": purpose, "sha": sha256, "size": size},
    )
    if not consumed:
        raise changed()
