# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""An explicit worker observation for tests focused on downstream processing."""

from uuid import uuid4

from koinon.integrations.content_sources.folder_execution_readiness import FolderExecutionStatus


class ReviewedFolderWorker:
    def __init__(self, routing):
        self.routing_revision = routing.routing_revision
        self.revisions = {route.mode: route.processor_revision for route in routing.routes}
        self.observation_id = str(uuid4())
        self.running = True

    async def inspect(self, requirements):
        available = (
            self.running
            and requirements.routing_revision == self.routing_revision
            and all(
                self.revisions.get(mode) == revision for mode, revision in requirements.processor_revisions
            )
        )
        return FolderExecutionStatus(
            available, None if available else "worker_unavailable", self.observation_id
        )

    async def hold(self, requirements, observation_id):
        if observation_id != self.observation_id:
            return FolderExecutionStatus(False, "worker_unavailable", None)
        return await self.inspect(requirements)
