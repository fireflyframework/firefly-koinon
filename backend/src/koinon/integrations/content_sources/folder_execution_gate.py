# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Match the installed worker to the exact processors selected by a folder policy."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace

from koinon.integrations.content_sources.folder_execution_readiness import (
    FolderExecutionReadiness,
    FolderExecutionRequirements,
    FolderExecutionStatus,
    folder_execution_unavailable,
    require_folder_execution,
)
from koinon.integrations.content_sources.mapping_dtos import MappingReviewInput
from koinon.integrations.content_sources.mapping_v2_dtos import AcceptedFolderMappingPolicy

FolderExecutionHold = Callable[[], Awaitable[None]]


def requirements[Mode: str](
    routing_revision: str, processor_revisions: Mapping[Mode, str]
) -> FolderExecutionRequirements:
    revisions = tuple(sorted(processor_revisions.items()))
    return FolderExecutionRequirements(routing_revision, revisions, tuple(mode for mode, _ in revisions))


def policy_requirements(selected: AcceptedFolderMappingPolicy, tenant: str) -> FolderExecutionRequirements:
    processing = selected.processing_policy
    return replace(
        requirements(processing.routing_revision, processing.processor_revisions),
        tenant_id=tenant,
        workspace_id=selected.destination.workspace_id,
    )


async def inspect_folder(
    readiness: FolderExecutionReadiness | None, required: FolderExecutionRequirements
) -> FolderExecutionStatus:
    if readiness is None or not required.modes:
        return FolderExecutionStatus(False, "installation_unavailable", None)
    return await readiness.inspect(required)


async def prepare_folder_execution(
    readiness: FolderExecutionReadiness | None,
    selected: MappingReviewInput | AcceptedFolderMappingPolicy,
    tenant: str,
) -> FolderExecutionHold:
    if readiness is None or not isinstance(selected, AcceptedFolderMappingPolicy):
        raise folder_execution_unavailable()
    required = policy_requirements(selected, tenant)
    observed = await inspect_folder(readiness, required)
    require_folder_execution(observed)
    if not observed.observation_id:
        raise folder_execution_unavailable()

    async def hold() -> None:
        require_folder_execution(await readiness.hold(required, observed.observation_id))

    return hold
