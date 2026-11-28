# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Prepare immutable document output and verify its search generation outside native transactions."""

import asyncio
import random
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from uuid import NAMESPACE_URL, uuid4, uuid5

from pyfly.agentic.vectorstores.scoped import scope_namespace
from pyfly.kernel import ConflictException, ServiceUnavailableException

from flycanon.core.projection_manifest import canonical_vector_metadata, projection_manifest_sha256
from flycanon.core.services.embeddings.embedding_sets import EmbeddingSetBinding, split_embedding_model
from flycanon.core.services.retrieval.corpus_factory import BoundSearchProjection
from flycanon.core.services.sources.lineage.dtos import Admission, DocumentScope, SourcePublicationBinding
from flycanon.core.services.sources.lineage.ports import LineagePersistence, LineageQuery, LineageRecord
from flycanon.core.services.sources.lineage.projection_journal import PreparedProjection, ProjectionTarget
from flycanon.interfaces.dtos.ingestion import IngestionResult
from flycanon.models.entities.knowledge_chunk import KnowledgeChunkRow
from flycanon.models.entities.source import SourceRow


async def retain_artifact(lineage, scope, admission, content, role, media_type, ordinal):
    """Reuse identical derived bytes if a worker failed before committing the prepared payload."""
    digest = sha256(content).hexdigest()
    identifier = str(
        uuid5(NAMESPACE_URL, f"koinon:projection:{admission.version_id}:{role}:{ordinal}:{digest}")
    )
    key = f"koinon/{scope.tenant_id}/{scope.workspace_id}/document-lineage/{admission.source_id}/{identifier}"
    record = {
        "id": identifier,
        "tenant_id": scope.tenant_id,
        "workspace_id": scope.workspace_id,
        "source_id": admission.source_id,
        "role": role,
        "sha256": digest,
        "bytes": len(content),
        "media_type": media_type,
        "object_key": key,
    }
    # Each new candidate needs its own writer-returned version, even after an uncommitted attempt.
    if lineage.store.records_artifact_versions or not await lineage.store.exists(key):
        await lineage._write_artifact(record, content, media_type)
    await lineage._verified(record, len(content), read_content=False)
    return record


async def verify_retained(lineage, scope, admission, candidate):
    await lineage.verify_original(scope, admission.source_id, admission.version_id, max_bytes=admission.bytes)
    for record in candidate.payload["artifacts"]:
        await lineage._verified(record, record["bytes"], read_content=False)


def unavailable():
    return ServiceUnavailableException(
        "The current document search projection is unavailable", code="DOCUMENT_SEARCH_PROJECTION_UNAVAILABLE"
    )


_SOURCE_FIELDS = (
    "id",
    "tenant_id",
    "workspace_id",
    "kind",
    "status",
    "filename",
    "uri",
    "content_type",
    "content_sha256",
    "content_bytes",
    "n_chunks",
    "metadata_json",
    "object_store_key",
)
_CHUNK_FIELDS = (
    "id",
    "index_in_source",
    "total_chunks",
    "char_start",
    "char_end",
    "page",
    "section_path",
    "metadata_json",
)


@dataclass(slots=True)
class NativeExtraction:
    result: IngestionResult
    artifacts: list[LineageRecord]
    edges: Sequence
    parts: list[LineageRecord]
    implementation: dict
    extraction_id: str
    normalized_id: str
    embeddings: Sequence[Sequence[float]]
    embedding_model: str


def retain_output(output: NativeExtraction):
    source = output.result.source
    records = [
        {
            "id": chunk.id,
            "text": chunk.content,
            "embedding": list(vector),
            "metadata": canonical_vector_metadata(
                source.id,
                chunk.section_path,
                chunk.page,
                tenant_id=source.tenant_id,
                workspace_id=source.workspace_id,
            ),
        }
        for chunk, vector in zip(output.result.chunks, output.embeddings, strict=True)
    ]
    return {
        "source": {name: getattr(source, name) for name in _SOURCE_FIELDS},
        "ingested_at": source.ingested_at.isoformat() if source.ingested_at else None,
        "chunks": [{name: getattr(chunk, name) for name in _CHUNK_FIELDS} for chunk in output.result.chunks],
        "artifacts": output.artifacts,
        "edges": output.edges,
        "parts": output.parts,
        "implementation": output.implementation,
        "normalized_id": output.normalized_id,
        "records": records,
    }


def restore_output(candidate):
    target, payload = candidate.target, candidate.payload
    source = SourceRow(**payload["source"])
    if payload["ingested_at"] is not None:
        source.ingested_at = datetime.fromisoformat(payload["ingested_at"])
    chunks = []
    for chunk, record in zip(payload["chunks"], payload["records"], strict=True):
        if chunk["id"] != record["id"]:
            raise unavailable()
        chunks.append(
            KnowledgeChunkRow(
                **chunk,
                tenant_id=target.tenant_id,
                workspace_id=target.workspace_id,
                source_id=target.source_id,
                content=record["text"],
                embedding_model=target.embedding_model,
            )
        )
    if (source.tenant_id, source.workspace_id, source.id) != (
        target.tenant_id,
        target.workspace_id,
        target.source_id,
    ):
        raise unavailable()
    return NativeExtraction(
        IngestionResult(source, chunks),
        payload["artifacts"],
        payload["edges"],
        payload["parts"],
        payload["implementation"],
        target.extraction_id,
        payload["normalized_id"],
        [record["embedding"] for record in payload["records"]],
        target.embedding_model,
    )


@dataclass(frozen=True)
class ProjectionPublication:
    repository: LineagePersistence
    profile: BoundSearchProjection
    scope: DocumentScope
    operation_id: str
    publication: SourcePublicationBinding
    source_revision: str
    processor_revision: str

    def check(self, candidate, admission):
        target = candidate.target
        if (
            target.tenant_id,
            target.workspace_id,
            target.source_id,
            target.operation_id,
            target.version_id,
            target.expected_version_id,
            target.expected_extraction_id,
            target.attempt_id,
            target.descriptor_sha256,
            target.source_revision,
            target.processor_revision,
            target.route_revision,
            target.collection_incarnation,
        ) != (
            self.scope.tenant_id,
            self.scope.workspace_id,
            admission.source_id,
            self.operation_id,
            admission.version_id,
            admission.expected_version_id,
            admission.expected_extraction_id,
            self.publication.attempt_id,
            self.publication.descriptor_sha256,
            self.source_revision,
            self.processor_revision,
            self.profile.route_revision,
            self.profile.collection_incarnation,
        ):
            raise ConflictException(
                "The retained search publication has changed", code="DOCUMENT_OPERATION_CONFLICT"
            )
        return candidate

    async def lookup(self, admission):
        async with self.repository.read() as unit:
            candidate = await unit.projections.lookup(
                self.scope.tenant_id, self.scope.workspace_id, self.operation_id
            )
        return self.check(candidate, admission) if candidate is not None else None

    async def prepare(
        self, admission: Admission, binding: EmbeddingSetBinding, extraction_id: str, payload: dict
    ):
        records = payload["records"]
        target = ProjectionTarget(
            tenant_id=self.scope.tenant_id,
            workspace_id=self.scope.workspace_id,
            source_id=admission.source_id,
            operation_id=self.operation_id,
            version_id=admission.version_id,
            extraction_id=extraction_id,
            expected_version_id=admission.expected_version_id,
            expected_extraction_id=admission.expected_extraction_id,
            attempt_id=self.publication.attempt_id,
            descriptor_sha256=self.publication.descriptor_sha256,
            source_revision=self.source_revision,
            processor_revision=self.processor_revision,
            embedding_set_id=binding.set_id,
            embedding_model=binding.embedding_model,
            dimensions=binding.dimensions,
            manifest_digest=projection_manifest_sha256(records),
            record_count=len(records),
            generation_id=str(uuid4()),
            route_revision=self.profile.route_revision,
            collection_incarnation=self.profile.collection_incarnation,
        )
        async with self.repository.write() as unit:
            await unit.claim_source(self.scope, admission.source_id)
            await unit.one(LineageQuery("head", self.scope, source_id=admission.source_id, lock="update"))
            existing = await unit.projections.lookup(
                self.scope.tenant_id, self.scope.workspace_id, self.operation_id
            )
            if existing is not None:
                return self.check(existing, admission)
            await unit.projections.prepare(target, payload)
        return PreparedProjection(target, payload, "prepared")

    async def current_source(self, candidate) -> SourceRow:
        async with self.repository.write() as unit:
            if not await unit.projections.ready(candidate.target):
                raise unavailable()

            source = await unit.source(
                LineageQuery("source", self.scope, equal={"id": candidate.target.source_id})
            )
            if source is None:
                raise unavailable()
            return source

    async def verify(self, candidate, *, publish):
        target = candidate.target
        namespace = scope_namespace(target.tenant_id, target.workspace_id)
        transport = self.profile.transport
        method = transport.publish_generation if publish else transport.verify_generation
        async with asyncio.timeout(90):
            verified = await method(
                candidate.payload["records"],
                namespace=namespace,
                generation_id=target.generation_id,
                manifest_sha256=target.manifest_digest,
                incarnation=target.collection_incarnation,
            )
        if (
            verified.namespace,
            verified.generation_id,
            verified.incarnation,
            verified.manifest_sha256,
            verified.record_count,
        ) != (
            namespace,
            target.generation_id,
            target.collection_incarnation,
            target.manifest_digest,
            target.record_count,
        ):
            raise ValueError("Verified generation differs from its immutable target")
        return verified

    async def verify_current(self, candidate):
        try:
            await self.verify(candidate, publish=False)
        except Exception as exc:
            if getattr(exc, "code", None) in {"generation_integrity", "generation_missing"}:
                # A read may race a newer publication. Only the inspected target can lose readiness.
                async with self.repository.write() as unit:
                    await unit.projections.invalidate(candidate.target)
            raise unavailable() from exc

    async def stage(self, candidate):
        if candidate.state != "prepared":
            raise unavailable()
        async with self.repository.write() as unit:
            token = await unit.projections.claim(candidate.target)
        if token is None:
            raise unavailable()
        try:
            receipt = await self.verify(candidate, publish=True)
        except Exception as exc:
            retryable = isinstance(exc, (TimeoutError, ConnectionError)) or getattr(exc, "retryable", False)
            async with self.repository.write() as unit:
                await unit.projections.fail(
                    candidate.target,
                    token,
                    retry_seconds=random.randint(1, min(300, 2 ** min(token, 9))) if retryable else None,
                )
            raise unavailable() from exc
        return token, receipt


def retained_binding(target):
    provider, model = split_embedding_model(target.embedding_model)
    return EmbeddingSetBinding(target.embedding_set_id, provider, model, target.dimensions)
