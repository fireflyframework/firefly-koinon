# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Immutable, database-attested processing choices for admitted file generations."""

import hashlib
import json

from pyfly.kernel import ConflictException
from sqlalchemy import insert, select

from koinon.integrations.content_sources.sync_entities import SourceFileProcessingResolution


def changed():
    return ConflictException("Source processing identity changed", code="SOURCE_PROCESSING_CHANGED")


class SourceFileProcessingRepository:
    def __init__(self, session):
        self.session = session

    async def admit(self, origin, policy, choice):
        """Caller owns source locks; the trigger validates scope and computes the digest."""
        if choice.reason is not None or choice.mode is None or choice.format is None:
            raise changed()
        identity = [origin.tenant_id, origin.mapping_id, origin.id, origin.generation]
        values = dict(
            id=hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest(),
            tenant_id=origin.tenant_id,
            mapping_id=origin.mapping_id,
            object_id=origin.id,
            generation=origin.generation,
            policy_id=policy.id,
            policy_revision=policy.revision,
            remote_version=origin.remote_version,
            routing_revision=choice.routing_revision,
            processing_revision=choice.processor_revision,
            resolved_mode=choice.mode,
            resolved_format=choice.format,
            export_mime=choice.export_mime,
        )
        retained = await self.session.scalar(
            select(SourceFileProcessingResolution).where(
                SourceFileProcessingResolution.tenant_id == origin.tenant_id,
                SourceFileProcessingResolution.mapping_id == origin.mapping_id,
                SourceFileProcessingResolution.object_id == origin.id,
                SourceFileProcessingResolution.generation == origin.generation,
            )
        )
        if retained is not None:
            if any(getattr(retained, name) != value for name, value in values.items()):
                raise changed()
            return retained
        return (
            await self.session.scalars(
                insert(SourceFileProcessingResolution)
                .values(**values, resolution_sha256=None)
                .returning(SourceFileProcessingResolution)
            )
        ).one()

    async def require(self, work, policy, run, choice):
        retained = await self.session.get(SourceFileProcessingResolution, work.processing_resolution_id)
        if (
            retained is None
            or choice.reason is not None
            or (
                retained.tenant_id,
                retained.mapping_id,
                retained.object_id,
                retained.generation,
                retained.remote_version,
                retained.policy_id,
                retained.policy_revision,
                retained.routing_revision,
                retained.processing_revision,
                retained.resolved_mode,
                retained.resolved_format,
                retained.export_mime,
            )
            != (
                work.tenant_id,
                work.mapping_id,
                work.object_id,
                work.generation,
                work.remote_version,
                policy.id,
                policy.revision,
                choice.routing_revision,
                choice.processor_revision,
                choice.mode,
                choice.format,
                choice.export_mime,
            )
            or (
                run.policy_id != policy.id
                or run.processing_revision != policy.policy_json.get("processing_revision")
            )
        ):
            raise changed()
        return retained
