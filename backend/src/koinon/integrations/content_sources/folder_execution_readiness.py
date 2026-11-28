# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Availability of an installed worker for a selected folder processing policy."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class FolderExecutionRequirements:
    routing_revision: str
    processor_revisions: tuple[tuple[str, str], ...]
    modes: tuple[str, ...]
    tenant_id: str | None = None
    workspace_id: str | None = None


@dataclass(frozen=True, slots=True)
class FolderExecutionStatus:
    available: bool
    reason: str | None
    observation_id: str | None
    missing_roles: tuple[str, ...] = ()


class FolderExecutionReadiness(Protocol):
    async def inspect(self, requirements: FolderExecutionRequirements) -> FolderExecutionStatus: ...

    async def hold(
        self, requirements: FolderExecutionRequirements, observation_id: str | None
    ) -> FolderExecutionStatus: ...


def folder_execution_unavailable():
    from pyfly.kernel import ServiceUnavailableException

    return ServiceUnavailableException(
        "Folder processing is unavailable in this installation.", code="SOURCE_PROCESSING_UNAVAILABLE"
    )


def require_folder_execution(status: FolderExecutionStatus) -> None:
    if status.available:
        return
    if status.missing_roles:
        from pyfly.kernel import ServiceUnavailableException

        roles = ", ".join(status.missing_roles)
        raise ServiceUnavailableException(
            f"Configure a validated ingestion model for {roles} in the destination workspace "
            "or its inherited tenant assignments.",
            code="SOURCE_PROCESSING_UNAVAILABLE",
        )
    raise folder_execution_unavailable()
