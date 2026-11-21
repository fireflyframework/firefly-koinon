# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Compose the bulk staging service for container and standalone callers."""

from pyfly.container import component

from koinon.knowledge.bulk.settings import BulkSettings
from koinon.knowledge.bulk.staging_resource import BulkStaging, LocalWriterPermit, StagingResource
from koinon.storage.bulk_staging import ManagedStagingResource
from koinon.storage.scratch import ScratchAdmission

__all__ = ["BulkStorage", "LocalWriterPermit"]


@component(name="knowledge.bulk.storage")
class BulkStorage(BulkStaging):
    def __init__(
        self, settings: BulkSettings, scratch: ScratchAdmission, resource: StagingResource | None = None
    ):
        super().__init__(
            settings, scratch, resource if resource is not None else ManagedStagingResource(settings)
        )
