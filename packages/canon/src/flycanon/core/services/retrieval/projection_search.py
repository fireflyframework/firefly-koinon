# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""One authorized publication snapshot per hybrid document search."""

import asyncio
from collections.abc import Sequence
from contextlib import asynccontextmanager

from pyfly.agentic.vectorstores.scoped import scope_namespace
from pyfly.kernel import ServiceUnavailableException

from flycanon.core.services.embeddings import EmbeddingSetBinding
from flycanon.core.services.query import provenance
from flycanon.core.services.retrieval.projection_ports import (
    MAX_SELECTED_SOURCES,
    BoundSearchProjection,
    ConfirmedProjectionMismatch,
    ProjectionReader,
    SuspectProjectionPartition,
)


class SearchProjectionUnavailable(ServiceUnavailableException):
    def __init__(self):
        super().__init__(
            "The current document search projection is unavailable", code="search_projection_unavailable"
        )


async def _read(operation):
    try:
        return await operation
    except Exception as exc:
        raise SearchProjectionUnavailable() from exc


class ProjectionSnapshot:
    def __init__(self, tenant, workspace, profile, reader, lease, targets, source_pins):
        self.tenant = tenant
        self.workspace = workspace
        self.profile = profile
        self.reader = reader
        self.lease = lease
        self.targets = {target.source_id: target for target in targets}
        self.source_pins = source_pins
        self.dense_claims = {}

    async def validate(self):
        await provenance.authorize_document_pins(self.source_pins)
        if self.lease and not await _read(self.reader.valid(self.tenant, self.workspace, self.lease)):
            raise SearchProjectionUnavailable()

    async def search(self, query_embedding, *, top_k):
        selection = {t.generation_id: (t.manifest_digest, t.record_count) for t in self.targets.values()}
        namespace = scope_namespace(self.tenant, self.workspace)
        try:
            hits = await self.profile.transport.search_generations(
                query_embedding,
                namespace=namespace,
                incarnation=self.profile.collection_incarnation,
                generations=selection,
                top_k=top_k,
            )
        except SuspectProjectionPartition as error:
            await self._verify_suspect_generations(error.generations, namespace)
            raise SearchProjectionUnavailable() from error
        except Exception as error:
            raise SearchProjectionUnavailable() from error
        for hit in hits:
            if self.dense_claims.setdefault(hit.chunk_id, hit.generation_id) != hit.generation_id:
                raise SearchProjectionUnavailable()
        return hits

    async def _verify_suspect_generations(self, generation_ids, namespace):
        suspect = set(generation_ids)
        for target in self.targets.values():
            if target.generation_id not in suspect:
                continue
            await self.validate()
            records = await _read(self.reader.verification_records(target))
            if records is None:
                continue
            try:
                await self.profile.transport.verify_generation(
                    records,
                    namespace=namespace,
                    generation_id=target.generation_id,
                    manifest_sha256=target.manifest_digest,
                    incarnation=target.collection_incarnation,
                )
            except ConfirmedProjectionMismatch:
                await self.validate()
                await _read(self.reader.invalidate(target))
                # This lease no longer validates after a successful withdrawal.
                return
            except Exception as error:
                raise SearchProjectionUnavailable() from error

    def check_chunks(self, chunk_ids, pins):
        if tuple(chunk_ids) != tuple(pin.chunk_id for pin in pins):
            raise SearchProjectionUnavailable()
        for pin in pins:
            target = self.targets.get(pin.source_id)
            if (
                target is None
                or not pin.source_part_id
                or (pin.source_version_id, pin.extraction_id) != (target.version_id, target.extraction_id)
                or self.dense_claims.get(pin.chunk_id, target.generation_id) != target.generation_id
            ):
                raise SearchProjectionUnavailable()


def _check_publications(targets, pins, tenant, workspace, profile, binding):
    expected = {(pin.source_id, pin.source_version_id, pin.extraction_id) for pin in pins}
    actual = {(target.source_id, target.version_id, target.extraction_id) for target in targets}
    if binding is None or actual != expected or len(targets) != len(expected):
        raise SearchProjectionUnavailable()
    if len({target.generation_id for target in targets}) != len(targets):
        raise SearchProjectionUnavailable()
    identity = (
        tenant,
        workspace,
        profile.route_revision,
        profile.collection_incarnation,
        binding.set_id,
        binding.embedding_model,
        binding.dimensions,
    )
    for target in targets:
        if (
            target.tenant_id,
            target.workspace_id,
            target.route_revision,
            target.collection_incarnation,
            target.embedding_set_id,
            target.embedding_model,
            target.dimensions,
        ) != identity:
            raise SearchProjectionUnavailable()


@asynccontextmanager
async def projection_snapshot(
    profile: BoundSearchProjection,
    reader: ProjectionReader | None,
    tenant: str,
    workspace: str,
    requested: Sequence[str] | None,
    binding: EmbeddingSetBinding | None,
):
    if reader is None or (requested is not None and len(requested) > MAX_SELECTED_SOURCES):
        raise SearchProjectionUnavailable()
    scope = provenance.current()
    if scope is not None:
        if (scope.tenant_id, scope.workspace_id) != (tenant, workspace):
            raise SearchProjectionUnavailable()
        if scope.allowed_sources is not None:
            requested = tuple(
                scope.allowed_sources if requested is None else scope.allowed_sources.intersection(requested)
            )
    if requested is not None and len(requested) > MAX_SELECTED_SOURCES:
        raise SearchProjectionUnavailable()
    lease = None
    try:
        async with asyncio.timeout(45):
            sources = await _read(reader.published(tenant, workspace, requested))
            if len(sources) > MAX_SELECTED_SOURCES:
                raise SearchProjectionUnavailable()
            pins = tuple(
                provenance.DocumentCandidatePin("", s.source_id, s.version_id, s.extraction_id)
                for s in sources
            )
            admitted = await provenance.admit_document_candidates(pins)
            targets = []
            if admitted:
                lease, targets = await _read(
                    reader.pin(
                        tenant,
                        workspace,
                        [pin.source_id for pin in admitted],
                        profile.route_revision,
                        profile.collection_incarnation,
                    )
                )
                _check_publications(targets, admitted, tenant, workspace, profile, binding)
            snapshot = ProjectionSnapshot(tenant, workspace, profile, reader, lease, targets, admitted)
            await snapshot.validate()
            yield snapshot
            await snapshot.validate()
    except TimeoutError as exc:
        raise SearchProjectionUnavailable() from exc
    finally:
        if lease:
            async with asyncio.timeout(5):
                await _read(reader.release(tenant, workspace, lease))
