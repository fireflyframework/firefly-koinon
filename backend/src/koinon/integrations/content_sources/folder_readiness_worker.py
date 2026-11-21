# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Publish the capabilities of the actual source worker using its own resource bindings."""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import uuid4

from pyfly.container import Provider, service
from pyfly.context.conditions import conditional_on_property
from pyfly.context.lifecycle import post_construct, pre_destroy
from pyfly.data.transaction import current_unit_of_work, infrastructure_unit
from pyfly.scheduling import scheduled
from sqlalchemy import text

from koinon.installation.retention_qualification import qualify_retention
from koinon.integrations.content_sources.database_topology import database_challenge, native_login
from koinon.integrations.content_sources.folder_readiness_repository import (
    bind_probe,
    record_observation,
    reserve_probe,
)
from koinon.integrations.content_sources.mapping_v2_dtos import current_folder_processing
from koinon.integrations.content_sources.process_readiness import SourceProcessIdentity, verify_source_process
from koinon.integrations.content_sources.processing_presentation import SourceProcessing
from koinon.integrations.content_sources.read_repository import SourceReadRepository
from koinon.knowledge.adapters import NativeDomains
from koinon.knowledge.bulk.retained_originals import RetentionResource
from koinon.knowledge.bulk.structured_repository import StructuredBulkRepository
from koinon.security.authority import primary_authority

logger = logging.getLogger(__name__)


@service(name="content_sources.folder_worker_readiness")
@conditional_on_property("koinon.process.role", having_value="worker")
class FolderReadinessObserver:
    def __init__(
        self,
        records: SourceReadRepository,
        identity: SourceProcessIdentity,
        processing: SourceProcessing,
        storage: RetentionResource,
        domains: Provider[NativeDomains | None],
        structured: Provider[StructuredBulkRepository | None],
    ):
        self.records, self.identity, self.processing = records, identity, processing
        self.storage, self.domains, self.structured = storage, domains, structured
        self.instance_id = uuid4()
        self._busy = asyncio.Lock()
        self._closing = False

    @asynccontextmanager
    async def _write(self):
        async with primary_authority(read_only=False, fresh=True):
            yield self.records._require_session()

    async def _document_publication(self) -> tuple[bool, dict | None]:
        from flycanon.core.services.retrieval.index_service import IndexService

        try:
            async with asyncio.timeout(4):
                domains = self.domains.get()
                if domains is None:
                    return False, None
                index = domains._resolve(IndexService)
                if not await index.check_source_publication():
                    return False, None
                projection = index.search_projection
                if projection is None:
                    return True, None
                return True, {
                    "route_revision": projection.route_revision,
                    "collection_incarnation": projection.collection_incarnation,
                }
        except Exception:
            logger.warning("folder_document_publication_unavailable")
            return False, None

    async def _native_logins(self, primary, epochs):
        from flycanon.core.services.sources.lineage.service import DocumentLineage

        pid, key = await database_challenge(primary)
        if key is None:
            return {}
        logins = {}
        for mode in epochs:
            try:
                if mode == "document":
                    domains = self.domains.get()
                    if domains is None:
                        continue
                    connection = domains._resolve(DocumentLineage).repository.raw_write()
                elif mode == "dataset":
                    operations = self.structured.get()
                    if operations is None:
                        continue
                    connection = infrastructure_unit(operations.native(), read_only=True)
                else:
                    continue
                async with connection as native:
                    login = await native_login(native, pid, key, mode)
                if login:
                    logins[mode] = login
            except Exception:
                logger.warning("folder_native_readiness_unavailable", extra={"native_mode": mode})
        return logins

    async def _observe(self):
        reason = "installation_unavailable"
        try:
            async with asyncio.timeout(25):
                async with self._write() as primary:
                    if self.identity.role != "worker":
                        raise ValueError("Folder qualification requires a worker")
                    await verify_source_process(primary, self.identity)
                reason = "processing_changed"
                capabilities = current_folder_processing(self.processing)
                processors = {route.mode: route.processor_revision for route in capabilities.routes}
                reason = "retention_unavailable"
                route, _ = await self.storage.open()
                async with self._write() as primary:
                    probe = await reserve_probe(primary, route)
                result = await qualify_retention(
                    self.storage,
                    probe.operation_id,
                    route,
                    create=probe.create,
                    reference=probe.reference,
                )
                async with self._write() as primary:
                    await bind_probe(
                        primary, route, probe.operation_id, result.reference, created_now=result.created_now
                    )
                reason = "native_publication_unavailable"
                available = set(processors)
                worker_projection = None
                if "document" in available:
                    qualified, worker_projection = await self._document_publication()
                    if not qualified:
                        available.remove("document")
                async with self._write() as primary:
                    epochs = await primary.scalar(text("SELECT public.koinon_folder_publication_epochs()"))
                    modes = {key: value for key, value in epochs.items() if key in available}
                    logins = await self._native_logins(primary, modes)
                    usable = {mode: modes[mode] for mode in logins}
                    await record_observation(
                        primary,
                        self.instance_id,
                        reason=None if usable else reason,
                        route=route,
                        routing=capabilities.routing_revision,
                        processors=processors,
                        epochs=usable,
                        logins=logins,
                        worker_projection=worker_projection,
                    )
                return
        except Exception:
            # A missing dependency or timeout immediately retires this process's last positive result.
            logger.warning("folder_worker_qualification_failed", extra={"readiness_reason": reason})
        try:
            async with asyncio.timeout(5), self._write() as primary:
                await record_observation(primary, self.instance_id, reason=reason)
        except Exception:
            logger.warning("folder_worker_qualification_could_not_be_recorded")

    @post_construct
    async def start(self):
        await self.observe()

    @scheduled(fixed_delay=timedelta(seconds=30))
    async def observe(self):
        outer = current_unit_of_work("primary")
        if outer is not None and not outer.completed:
            raise ValueError("Worker qualification requires an independent primary transaction")
        if self._closing or self._busy.locked():
            return
        async with self._busy:
            if not self._closing:
                await self._observe()

    @pre_destroy
    async def close(self):
        self._closing = True
        async with self._busy:
            try:
                async with asyncio.timeout(5), self._write() as primary:
                    await primary.execute(
                        text("DELETE FROM public.koinon_folder_worker_readiness WHERE instance_id=:instance"),
                        {"instance": self.instance_id},
                    )
            except Exception:
                logger.warning("folder_worker_qualification_expires_after_shutdown")
