# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Check the selected folder modes against the destination's effective ingestion roles."""

from dataclasses import replace

from pyfly.kernel import ServiceUnavailableException

from koinon.integrations.content_sources.folder_execution_readiness import (
    FolderExecutionRequirements,
    FolderExecutionStatus,
)
from koinon.knowledge.bulk.repositories import ingestion_embedding_role, resolve_ingestion_connection


async def workspace_processing_status(
    session, required: FolderExecutionRequirements, worker: FolderExecutionStatus, *, lock: bool
) -> FolderExecutionStatus:
    if not worker.available or required.workspace_id is None:
        return worker
    if required.tenant_id is None:
        return FolderExecutionStatus(False, "installation_unavailable", None)

    missing = []
    for mode in required.modes:
        try:
            await resolve_ingestion_connection(
                session, required.tenant_id, required.workspace_id, mode, lock=lock
            )
        except ServiceUnavailableException as error:
            if error.code != "BULK_CONNECTION_REQUIRED":
                raise
            missing.append(ingestion_embedding_role(mode))
    if missing:
        return replace(
            worker,
            available=False,
            reason="not_configured",
            observation_id=None,
            missing_roles=tuple(sorted(missing)),
        )
    return worker
