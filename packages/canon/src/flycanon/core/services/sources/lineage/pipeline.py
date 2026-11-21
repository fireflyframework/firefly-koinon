# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Strict product intake: admit, transform without locks, then compare and promote."""

import contextlib
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AsyncExitStack
from typing import Any
from uuid import uuid4

from pyfly.agentic.content.binary import BinaryArtifact
from pyfly.container import service
from pyfly.kernel import ConflictException, ServiceUnavailableException

from flycanon.core.mappers.intake_mapper import _metadata_to_json
from flycanon.core.services.embeddings.embedding_sets import bind_embedding_set, current_embedding_set
from flycanon.core.services.ingestion.loaders import LoadedDocument, Section
from flycanon.core.services.sources.intake_events import publish_success
from flycanon.core.services.sources.intake_runtime import SourceIntakeComponents
from flycanon.core.services.sources.intake_transforms import (
    apply_pii_policy,
    embedder_for,
    first_text,
    merge_artifacts,
)
from flycanon.core.services.sources.lineage.capture import artifact, manifest, signature
from flycanon.core.services.sources.lineage.dtos import Admission, DocumentScope, SourcePublicationBinding
from flycanon.core.services.sources.lineage.ports import (
    LineageQuery,
    LineageRecord,
    PublicationGuard,
    StageAuthorization,
)
from flycanon.core.services.sources.lineage.projection_service import (
    NativeExtraction,
    ProjectionPublication,
    restore_output,
    retain_artifact,
    retain_output,
    retained_binding,
    unavailable,
    verify_retained,
)
from flycanon.core.services.sources.lineage.service import DocumentLineage, identity
from flycanon.interfaces.dtos.ingestion import IngestionResult
from flycanon.interfaces.dtos.source import SubmitSourceRequest
from flycanon.interfaces.enums import SourceKind
from flycanon.models.entities.source import SourceRow


@service(name="canon.DocumentLineagePipeline")
class DocumentLineagePipeline:
    def __init__(self, components: SourceIntakeComponents, lineage: DocumentLineage):
        self.components = components
        self.lineage = lineage

    async def run(
        self,
        *,
        request: SubmitSourceRequest,
        content: bytes,
        tenant_id: str,
        workspace_id: str,
        actor: str | None,
        filename: str | None,
        content_type: str | None,
        logical_key: str,
        operation_id: str,
        source_id: str | None = None,
        expected_source_version_id: str | None = None,
        expected_extraction_id: str | None = None,
        authorize_commit: Callable[[], Awaitable[None]] | None = None,
        correlation_id: str | None = None,
        publication_guard: PublicationGuard | None = None,
        validate_processing: StageAuthorization | None = None,
        validate_publication: StageAuthorization | None = None,
        original_reference=None,
        prepared_document=None,
        source_publication: SourcePublicationBinding | None = None,
        source_revision: str | None = None,
        processor_revision: str | None = None,
    ) -> SourceRow:
        service = self.components
        if not service.settings.store_originals:
            raise ServiceUnavailableException(
                "Durable originals must be enabled before processing", code="DOCUMENT_ORIGINAL_UNAVAILABLE"
            )
        if service.settings.vector_store != "pgvector" or (
            source_publication is not None and not service.indexer.supports_source_publication
        ):
            raise ServiceUnavailableException(
                "Immutable document promotion requires the native transactional index",
                code="DOCUMENT_LINEAGE_INDEX_REQUIRED",
            )
        scope = DocumentScope(tenant_id, str(workspace_id), actor or "")
        projection = None
        if getattr(service.settings, "search_projection", None) is not None:
            profile = service.indexer.search_projection
            if profile is None or source_publication is None or not source_revision or not processor_revision:
                raise unavailable()
            projection = ProjectionPublication(
                self.lineage.repository,
                profile,
                scope,
                operation_id,
                source_publication,
                source_revision,
                processor_revision,
            )
        await self.lineage.require_schema()
        if validate_processing is not None:
            await validate_processing()
        async with AsyncExitStack() as guards:
            if publication_guard is not None:
                await guards.enter_async_context(publication_guard())
            admission = await self.lineage.admit(
                scope,
                logical_key=logical_key,
                operation_id=operation_id,
                content=content,
                filename=filename,
                media_type=content_type,
                source_id=source_id,
                expected_source_version_id=expected_source_version_id,
                expected_extraction_id=expected_extraction_id,
                original_reference=original_reference,
                source_publication=source_publication,
            )
        completed = await self.lineage.committed(scope, admission.source_id, admission.version_id)
        candidate = await projection.lookup(admission) if projection else None
        if completed is not None:
            head = await self.lineage.head(scope, admission.source_id)
            if head is None or head["extraction_id"] != completed["id"]:
                raise ConflictException(
                    "This completed document operation has been superseded",
                    code="DOCUMENT_OPERATION_SUPERSEDED",
                )
            if projection is not None:
                if candidate is None or candidate.target.extraction_id != completed["id"]:
                    raise unavailable()
                await projection.current_source(candidate)
                await verify_retained(self.lineage, scope, admission, candidate)
                await projection.verify_current(candidate)
                async with AsyncExitStack() as guards:
                    if publication_guard is not None:
                        await guards.enter_async_context(publication_guard())
                    if authorize_commit is not None:
                        await authorize_commit()
                    if validate_publication is not None:
                        await validate_publication()
                    return await projection.current_source(candidate)
            return await service.source_repository.get(
                admission.source_id, tenant_id=tenant_id, workspace_id=workspace_id
            )
        try:
            if candidate is not None:
                return await self._publish_candidate(
                    projection,
                    candidate,
                    scope,
                    admission,
                    authorize_commit,
                    correlation_id,
                    publication_guard,
                    validate_processing,
                    validate_publication,
                )
            return await self._transform(
                scope,
                admission,
                request,
                content,
                filename,
                content_type,
                authorize_commit,
                correlation_id,
                publication_guard,
                validate_processing,
                validate_publication,
                prepared_document,
                projection,
            )
        except Exception as error:
            await self.lineage.failed(scope, admission, type(error).__name__)
            raise

    async def _transform(
        self,
        scope: DocumentScope,
        admission: Admission,
        request: SubmitSourceRequest,
        content: bytes,
        filename: str | None,
        content_type: str | None,
        authorize_commit: Callable[[], Awaitable[None]] | None,
        correlation_id: str | None,
        publication_guard: PublicationGuard | None = None,
        validate_processing: StageAuthorization | None = None,
        validate_publication: StageAuthorization | None = None,
        prepared_document=None,
        projection: ProjectionPublication | None = None,
    ) -> SourceRow:
        service = self.components
        if validate_processing is not None:
            await validate_processing()
        outputs = (
            [
                BinaryArtifact(
                    bytes=prepared_document.text.encode(),
                    media_type="text/markdown",
                    filename=(filename or "document") + ".md",
                    kind="markdown",
                )
            ]
            if prepared_document is not None
            else await service.binary_normalizer.normalise(
                content, declared_media_type=content_type, filename=filename
            )
        )
        observations = []
        merged_kind, merged, metadata = merge_artifacts(
            outputs, filename, loaders=service.loaders, observer=lambda *record: observations.append(record)
        )
        processed, metadata = apply_pii_policy(
            merged, metadata, policy=service.pii_policy, scanner=service.pii_scanner
        )
        source = SourceRow(
            id=admission.source_id,
            tenant_id=scope.tenant_id,
            workspace_id=scope.workspace_id,
            kind=(
                SourceKind.markdown
                if prepared_document is not None
                else (request.kind if request.kind != SourceKind.unknown else merged_kind)
            ).value,
            status="pending",
            filename=filename,
            uri=request.uri,
            content_type=content_type,
            content_sha256="",
            content_bytes=0,
            metadata_json={**_metadata_to_json(request.metadata), **metadata},
        )
        result = service.ingestion.ingest(
            source=source,
            content=processed,
            tenant_id=scope.tenant_id,
            workspace_id=scope.workspace_id,
            **(
                {
                    "loaded_document": LoadedDocument(
                        sections=[Section(**section) for section in prepared_document.sections]
                    )
                }
                if prepared_document is not None and processed == merged
                else {}
            ),
        )
        if prepared_document is not None:
            source.kind = request.kind.value
        if len(result.chunks) > getattr(service.settings, "file_chunks_max", 4096):
            raise ValueError("Document exceeds its configured chunk limit")
        first = outputs[0] if outputs else None
        extracted = service.metadata_extractor.extract(
            first.bytes if first else processed,
            media_type=first.media_type if first else content_type or "",
            filename=filename,
            text_sample=first_text(result.chunks),
        )
        source.metadata_json = {
            **source.metadata_json,
            "extracted": (
                prepared_document.metadata if prepared_document is not None else extracted.to_dict()
            ),
        }
        if prepared_document is not None:
            from flycanon.core.services.ingestion.file_parser import parse_document_file

            normalizer_signature = signature(parse_document_file)
            normalizer_signature["configuration"] = {
                "raw_max_bytes": service.settings.max_bytes,
                "expanded_max_bytes": service.settings.file_expanded_max_bytes,
                "text_max_bytes": service.settings.file_text_max_bytes,
                "chunks_max": service.settings.file_chunks_max,
            }
            normalizer_signature["configuration_recorded"] = True
        else:
            normalizer_signature = signature(service.binary_normalizer)
        artifacts, edges = [], []

        async def capture_output(content, role, media_type, ordinal=0):
            if projection is not None:
                return await retain_artifact(
                    self.lineage, scope, admission, content, role, media_type, ordinal
                )
            return await artifact(self.lineage, scope, source.id, content, role, media_type)

        included = {index for index, _, used, _ in observations if used} if observations else {0}
        for index, output in enumerate(outputs):
            record = await capture_output(output.bytes, "normalizer_output", output.media_type, index)
            artifacts.append(record)
            edges.append(
                (
                    "normalize",
                    admission.artifact_id,
                    record["id"],
                    normalizer_signature,
                    {
                        "filename": output.filename,
                        "kind": str(output.kind),
                        "derived_from": list(output.derived_from),
                        "merge_included": index in included,
                        "merge_reason": next(
                            (reason for child, _, _, reason in observations if child == index), None
                        ),
                    },
                )
            )
        merged_artifact = await capture_output(merged, "merged", "application/octet-stream")
        artifacts.append(merged_artifact)
        edges.extend(
            ("merge", record["id"], merged_artifact["id"], signature(merge_artifacts), {})
            for index, record in enumerate(artifacts[:-1])
            if index in included
        )
        processed_artifact = await capture_output(processed, "normalized", "application/octet-stream")
        artifacts.append(processed_artifact)
        edges.append(
            (
                "pii_policy",
                merged_artifact["id"],
                processed_artifact["id"],
                {"policy": service.pii_policy.value},
                {},
            )
        )
        binding, embedder = await embedder_for(
            tenant_id=scope.tenant_id,
            workspace_id=scope.workspace_id,
            embeddings=service.embeddings,
            embedding_sets=service.embedding_sets,
            embedding_registry=service.embedding_registry,
        )
        with bind_embedding_set(binding) if binding is not None else contextlib.nullcontext():
            if validate_processing is not None:
                await validate_processing()
            embeddings = await embedder.embed([chunk.content for chunk in result.chunks])
            if validate_processing is not None:
                await validate_processing()
            for chunk in result.chunks:
                chunk.embedding_model = embedder.model
            return await self._promote(
                scope,
                admission,
                result,
                artifacts,
                edges,
                processed_artifact,
                embeddings,
                embedder.model,
                authorize_commit,
                correlation_id,
                publication_guard,
                validate_publication,
                projection=projection,
                validate_processing=validate_processing,
            )

    async def _promote(
        self,
        scope: DocumentScope,
        admission: Admission,
        result: IngestionResult,
        artifacts: list[LineageRecord],
        edges: list[tuple[str, str, str, dict[str, Any], dict[str, Any]]],
        normalized: LineageRecord,
        embeddings: Sequence[Sequence[float]],
        embedding_model: str,
        authorize_commit: Callable[[], Awaitable[None]] | None,
        correlation_id: str | None,
        publication_guard: PublicationGuard | None = None,
        validate_publication: StageAuthorization | None = None,
        *,
        projection: ProjectionPublication | None = None,
        validate_processing: StageAuthorization | None = None,
    ) -> SourceRow:
        service, source = self.components, result.source
        extraction_id = str(uuid4())
        parts = manifest(scope, admission, result, extraction_id, normalized["id"])
        implementation = {
            "loader": signature(service.loaders.get(SourceKind(source.kind))),
            "chunker": signature(service.ingestion.chunker),
        }
        source.object_store_key = admission.object_key
        source.metadata_json = {
            **source.metadata_json,
            "_persisted_original": {"sha256": admission.sha256, "bytes": admission.bytes},
            "_source_lineage": {"version_id": admission.version_id, "extraction_id": extraction_id},
        }
        output = NativeExtraction(
            result,
            artifacts,
            edges,
            parts,
            implementation,
            extraction_id,
            normalized["id"],
            embeddings,
            embedding_model,
        )
        if projection is not None:
            binding = current_embedding_set()
            if binding is None or binding.embedding_model != embedding_model:
                raise unavailable()
            candidate = await projection.prepare(admission, binding, extraction_id, retain_output(output))
            return await self._publish_candidate(
                projection,
                candidate,
                scope,
                admission,
                authorize_commit,
                correlation_id,
                publication_guard,
                validate_processing,
                validate_publication,
            )
        return await self._commit(
            scope,
            admission,
            output,
            authorize_commit,
            correlation_id,
            publication_guard,
            validate_publication,
        )

    async def _publish_candidate(
        self,
        projection,
        candidate,
        scope,
        admission,
        authorize_commit,
        correlation_id,
        publication_guard,
        validate_processing,
        validate_publication,
    ):
        if validate_processing is not None:
            await validate_processing()
        await verify_retained(self.lineage, scope, admission, candidate)
        output = restore_output(candidate)
        if validate_processing is not None:
            await validate_processing()
        # Check the publisher immediately before sending retained content to the search backend.
        # Release the guard's transaction before opening the remote connection.
        async with AsyncExitStack() as guards:
            if publication_guard is not None:
                await guards.enter_async_context(publication_guard())
            if authorize_commit is not None:
                await authorize_commit()
        token, receipt = await projection.stage(candidate)
        with bind_embedding_set(retained_binding(candidate.target)):
            return await self._commit(
                scope,
                admission,
                output,
                authorize_commit,
                correlation_id,
                publication_guard,
                validate_publication,
                staged=(candidate.target, token, receipt),
            )

    async def _commit(
        self,
        scope,
        admission,
        output: NativeExtraction,
        authorize_commit,
        correlation_id,
        publication_guard,
        validate_publication,
        *,
        staged=None,
    ):
        service, source = self.components, output.result.source
        extraction_id = output.extraction_id
        async with AsyncExitStack() as guards:
            if publication_guard is not None:
                await guards.enter_async_context(publication_guard())
            if authorize_commit is not None:
                await authorize_commit()
            session = await guards.enter_async_context(self.lineage.repository.write())
            await session.claim_source(scope, source.id)
            if staged is not None:
                target, token, receipt = staged
                await session.projections.begin_promotion(target, token)
            head = await session.one(LineageQuery("head", scope, source_id=source.id, lock="update"))
            if (head["version_id"], head["extraction_id"]) != (
                admission.expected_version_id,
                admission.expected_extraction_id,
            ):
                raise ConflictException(
                    "Document changed during processing; review its current version",
                    code="DOCUMENT_VERSION_CONFLICT",
                )
            await session.perform(
                LineageQuery(
                    "source",
                    scope,
                    lock="update",
                    equal={"id": source.id, "tenant_id": scope.tenant_id, "workspace_id": scope.workspace_id},
                )
            )
            base = identity(scope, source.id)
            if output.artifacts:
                await session.insert("artifact", output.artifacts)
            await session.insert(
                "extraction",
                dict(
                    id=extraction_id,
                    **base,
                    version_id=admission.version_id,
                    purpose="ingestion",
                    normalized_artifact_id=output.normalized_id,
                    predecessor_id=admission.expected_extraction_id,
                    implementation=output.implementation,
                    coverage="file_section",
                    projection={
                        "kind": source.kind,
                        "filename": source.filename,
                        "content_sha256": source.content_sha256,
                        "n_chunks": source.n_chunks,
                    },
                ),
            )
            for ordinal, (stage, input_id, output_id, observed, parameters) in enumerate(output.edges):
                await session.insert(
                    "step",
                    dict(
                        id=str(uuid4()),
                        **base,
                        extraction_id=extraction_id,
                        ordinal=ordinal,
                        stage=stage,
                        input_artifact_id=input_id,
                        output_artifact_id=output_id,
                        implementation=observed,
                        parameters=parameters,
                    ),
                )
            if output.parts:
                await session.insert("part", output.parts)
            updated = await service.source_repository.update(source)
            await service.chunk_repository.replace_for_source(source.id, output.result.chunks)
            await service.indexer.replace_for_source(
                source=updated,
                chunks=output.result.chunks,
                embeddings=output.embeddings,
                embedding_model=output.embedding_model,
                tenant_id=scope.tenant_id,
                workspace_id=scope.workspace_id,
            )
            await session.update(
                LineageQuery("head", scope, source_id=source.id),
                dict(version_id=admission.version_id, extraction_id=extraction_id),
            )
            await session.insert(
                "event",
                dict(
                    id=str(uuid4()),
                    **base,
                    version_id=admission.version_id,
                    extraction_id=extraction_id,
                    status="committed",
                ),
            )
            if staged is not None:
                await session.projections.activate(
                    target,
                    token,
                    verified_digest=receipt.manifest_sha256,
                    verified_count=receipt.record_count,
                )
            await service.audit.record(
                event_type="source.version_committed",
                subject_kind="source",
                subject_id=source.id,
                tenant_id=scope.tenant_id,
                workspace_id=scope.workspace_id,
                actor=scope.actor,
                correlation_id=correlation_id,
                payload={
                    "version_id": admission.version_id,
                    "extraction_id": extraction_id,
                    "raw_sha256": admission.sha256,
                    "n_chunks": source.n_chunks,
                },
            )
            if validate_publication is not None:
                await validate_publication()
        await publish_success(
            service.event_publisher, service.settings, source=updated, correlation_id=correlation_id
        )
        return updated
