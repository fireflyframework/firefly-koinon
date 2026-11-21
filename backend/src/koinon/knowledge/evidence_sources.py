# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Resolve current native provenance only after all canonical source ancestors are admitted."""

from hashlib import sha256
from uuid import UUID

from pyfly.container import Provider, service
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.transaction import infrastructure_unit
from pyfly.kernel import PayloadTooLargeException, ServiceUnavailableException
from sqlalchemy import select

from koinon.evidence.ports import SourceResolverPort
from koinon.knowledge.adapters import NativeDomains, native_scope
from koinon.knowledge.curated.reads import CuratedKnowledgeReads
from koinon.knowledge.service import KnowledgeFacade
from koinon.knowledge.source_integrity import (
    DatasetPolicyState,
    SourceOccurrences,
    document_policy,
    unavailable,
)


@service(name="knowledge.evidence_sources")
class NativeSourceResolver(SourceResolverPort):
    def __init__(
        self,
        knowledge: KnowledgeFacade,
        domains: NativeDomains,
        datasources: DataSourceRegistry,
        curated: Provider[CuratedKnowledgeReads | None] | None = None,
    ):
        self.knowledge, self.domains, self.datasources = knowledge, domains, datasources
        self.curated = curated

    async def resolve_for_write(self, subject, tenant_id, sources):
        return await self.resolve(subject, tenant_id, sources, _lock_parts=True)

    async def resolve_bounds(self, subject, tenant_id, sources):
        from koinon.knowledge.curated.dtos import DocumentEvidence, StructuredEvidence

        occurrences = SourceOccurrences()
        occurrences.reserve(len(sources))
        output = {}
        for reference in sources:
            occurrences.remember(reference)
            if reference.kind != "knowledge_version":
                output[reference.id] = reference
                continue
            await self.knowledge_version(subject, tenant_id, reference)
            reader = self.curated.get() if self.curated else None
            if reader is None:
                raise unavailable()
            selected = (
                await reader.version(subject, tenant_id, reference.asset_id, reference.knowledge_version)
            ).selected_version
            if selected.version_id != reference.knowledge_version_id:
                raise unavailable()
            occurrences.reserve(len(selected.evidence))
            for evidence in selected.evidence:
                if isinstance(evidence, DocumentEvidence | StructuredEvidence):
                    occurrences.remember(evidence.source)
                    output[evidence.source.id] = evidence.source
        return tuple(output[key] for key in sorted(output))

    async def resolve(self, subject, tenant_id, sources, *, _lock_parts=False):
        if len(sources) > 500:
            raise PayloadTooLargeException("Select fewer source references", code="EVIDENCE_TOO_LARGE")
        occurrences = SourceOccurrences()
        for reference in sources:
            occurrences.remember(reference)
        admitted = []
        for reference in sources:
            chain = await self.knowledge._chain(subject, tenant_id, reference.asset_id)
            if reference.kind == "knowledge_version":
                if chain[0].kind != "knowledge_item":
                    raise unavailable()
                admitted.append((reference, chain, None))
                continue
            if (
                chain[0].kind != reference.kind
                or reference.kind not in {"document", "dataset"}
                or len(chain) < 2
                or reference.source_id is not None
                and reference.source_id != chain[1].id
            ):
                raise unavailable()
            domain = "canon" if reference.kind == "document" else "structured"
            binding = await self.knowledge.binding(tenant_id, reference.asset_id, domain, entry=chain[0])
            admitted.append((reference, chain, binding))
        from koinon.knowledge.document_part_receipts import verify_part_sources

        async def authorize_parts(values):
            for reference, binding in values:
                chain = await self.knowledge._chain(subject, tenant_id, reference.asset_id)
                current = await self.knowledge.binding(tenant_id, reference.asset_id, "canon", entry=chain[0])
                if (
                    chain[0].kind != "document"
                    or reference.source_id is not None
                    and reference.source_id != chain[1].id
                    or (current.native_id, current.native_workspace_id)
                    != (binding.native_id, binding.native_workspace_id)
                ):
                    raise unavailable()

        parts = await verify_part_sources(
            self.domains,
            subject,
            tenant_id,
            [
                (reference, binding)
                for reference, _, binding in admitted
                if reference.source_part_id is not None
            ],
            current=True,
            lock=_lock_parts,
            authorize=authorize_parts,
        )
        result = []
        for reference, _chain, binding in admitted:
            if binding is None:
                result.append(await self.knowledge_version(subject, tenant_id, reference))
                continue
            if reference.source_part_id is not None:
                result.append(parts[reference.id])
                continue
            if reference.kind == "document":
                resolved = await self.document(subject, tenant_id, reference, binding)
            else:
                resolved = await self.dataset(subject, tenant_id, reference, binding)
            result.append(
                reference.model_copy(
                    update={
                        "availability": resolved["availability"],
                        "current_revision": resolved["current_revision"],
                    }
                )
            )
        for reference in sources:
            await self.knowledge._chain(subject, tenant_id, reference.asset_id)
        return tuple(result)

    async def knowledge_version(self, subject, tenant_id, reference):
        reader = self.curated.get() if self.curated is not None else None
        if reader is None:
            raise ServiceUnavailableException(
                "Committed knowledge provenance is unavailable", code="KNOWLEDGE_UNAVAILABLE"
            )
        used = (
            await reader.version(subject, tenant_id, reference.asset_id, reference.knowledge_version)
        ).selected_version
        if (
            used.version_id != reference.knowledge_version_id
            or "knowledge-content-sha256:" + used.content_sha256 != reference.used_revision
            or reference.quote is not None
            and reference.quote not in used.content.body
        ):
            raise unavailable()
        current = (await reader.version(subject, tenant_id, reference.asset_id)).selected_version
        return reference.model_copy(
            update={
                "availability": "available" if current.version_id == used.version_id else "changed",
                "current_revision": "knowledge-content-sha256:" + current.content_sha256,
            }
        )

    async def document(self, subject, tenant_id, reference, binding):
        if reference.source_part_id is not None:
            from koinon.knowledge.document_part_receipts import verify_part

            resolved = await verify_part(self.domains, subject, tenant_id, binding, reference, current=True)
            return {"availability": resolved.availability, "current_revision": resolved.current_revision}
        from flycanon.models.repositories import ChunkRepository, SourceRepository

        with native_scope("canon", tenant_id, binding.native_workspace_id, subject):
            source = await self.domains._resolve(SourceRepository).get(
                binding.native_id, tenant_id=tenant_id, workspace_id=binding.native_workspace_id
            )
            source_revision = None
            chunk_found = False
            chunk_hash = None
            matches = None
            if source is not None:
                if not (reference.used_revision or "").startswith("chunk-sha256:"):
                    source_revision = ((source.metadata_json or {}).get("_persisted_original") or {}).get(
                        "sha256"
                    ) or source.content_sha256
                if reference.chunk_id:
                    chunks = await self.domains._resolve(ChunkRepository).get_many([reference.chunk_id])
                    if len(chunks) > 1 and (reference.used_revision or "").startswith("chunk-sha256:"):
                        raise unavailable()
                    if len(chunks) == 1:
                        chunk = chunks[0]
                        if (chunk.tenant_id, chunk.workspace_id, chunk.source_id) != (
                            tenant_id,
                            binding.native_workspace_id,
                            binding.native_id,
                        ):
                            raise unavailable()
                        chunk_found = True
                        if (reference.used_revision or "").startswith("chunk-sha256:"):
                            chunk_hash = sha256(chunk.content.encode()).hexdigest()
                        if reference.quote is not None:
                            matches = reference.quote in chunk.content
            resolution = document_policy(
                source_found=source is not None,
                source_revision=source_revision,
                chunk_requested=bool(reference.chunk_id),
                chunk_found=chunk_found,
                chunk_sha256=chunk_hash,
                used_revision=reference.used_revision,
                quote_present=reference.quote is not None,
                quote_matches=matches,
            )
        return {
            "availability": resolution.availability,
            "current_revision": resolution.current_revision,
            "quote": reference.quote,
            "page": reference.page,
            "section": reference.section,
        }

    async def dataset(self, subject, tenant_id, reference, binding):
        from flyquery.core.services.query.query_repository import QueryRepository
        from flyquery.models.entities.schema import SchemaSnapshot
        from flyquery.models.entities.table import Table

        if reference.chunk_id is not None:
            raise unavailable()
        try:
            dataset, workspace = UUID(binding.native_id), UUID(binding.native_workspace_id)
            snapshot = UUID(reference.snapshot_id) if reference.snapshot_id else None
            query_id = UUID(reference.query_id) if reference.query_id else None
        except ValueError as error:
            raise unavailable() from error
        with native_scope("structured", tenant_id, binding.native_workspace_id, subject):
            if query_id:
                query = await self.domains._resolve(QueryRepository).get_query(
                    query_id, tenant_id=tenant_id, workspace_id=workspace, policy_only=True
                )
                if (
                    not query
                    or str(query.get("dataset_id")) != binding.native_id
                    or query.get("execution_status") not in {"OK", "REFINED_OK"}
                ):
                    raise unavailable()
            try:
                datasource = self.datasources.get("structured")
            except KeyError as error:
                raise ServiceUnavailableException(
                    "Enable the structured knowledge data source and its retained migrations",
                    code="DOMAIN_PREREQUISITE_REQUIRED",
                ) from error
            async with infrastructure_unit(datasource) as session:
                tables = (
                    await session.execute(
                        select(Table.id, Table.current_snapshot_id).where(
                            Table.tenant_id == tenant_id,
                            Table.workspace_id == workspace,
                            Table.dataset_id == dataset,
                            Table.is_active.is_(True),
                        )
                    )
                ).all()
                pinned = None
                if snapshot:
                    pinned = (
                        await session.execute(
                            select(SchemaSnapshot.table_id, SchemaSnapshot.status).where(
                                SchemaSnapshot.id == snapshot,
                                SchemaSnapshot.tenant_id == tenant_id,
                                SchemaSnapshot.workspace_id == workspace,
                                SchemaSnapshot.dataset_id == dataset,
                            )
                        )
                    ).one_or_none()
                resolution = DatasetPolicyState(tables).resolve(
                    used_revision=reference.used_revision,
                    quote_present=reference.quote is not None,
                    snapshot=snapshot,
                    pinned=pinned,
                )
        return {
            "availability": resolution.availability,
            "current_revision": resolution.current_revision,
            "quote": None,
            "page": None,
            "section": None,
        }
