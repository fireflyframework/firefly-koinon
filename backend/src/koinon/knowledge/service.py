# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from uuid import uuid4

from pyfly.container import Provider, component, service
from pyfly.core import config_properties
from pyfly.kernel import (
    ConflictException,
    DuplicateKeyException,
    InvalidRequestException,
    PayloadTooLargeException,
    ServiceUnavailableException,
)

from koinon.catalog.errors import AccessDenied, InvalidHierarchy
from koinon.catalog.mappers import entry_dto
from koinon.catalog.service import PARENTS, CatalogService
from koinon.integrations.content_sources.read_service import SourceReader
from koinon.knowledge.adapters import NativeDomains
from koinon.knowledge.bulk_queries.query_ports import QueryAuthorize, QueryCommit, QueryPublicationGuard
from koinon.knowledge.capture_receipt import NativeEvidenceReceipt
from koinon.knowledge.curated.ports import CuratedCorpusPort
from koinon.knowledge.entities import DomainBinding
from koinon.knowledge.query_access.ports import WorkspaceQueryPolicyPort
from koinon.knowledge.repositories import DomainBindingRepository
from koinon.knowledge.search_dtos import SearchAdmission
from koinon.organization_knowledge.runtime import settings_for_operation
from koinon.organization_knowledge.service import OrganizationKnowledgeService
from koinon.security.policy_reads import policy_read, snapshot_values


@component(name="knowledge.settings")
@config_properties(prefix="koinon.knowledge")
@dataclass
class KnowledgeSettings:
    max_upload_bytes: int = 32 * 1024 * 1024
    max_search_workspaces: int = 32
    max_lineage_nodes: int = 1000

    def __post_init__(self):
        if type(self.max_upload_bytes) is not int or not 1 <= self.max_upload_bytes <= 32 * 1024**2:
            raise ValueError(
                "Synchronous uploads support at most 32 MiB; use queued Library intake for larger originals"
            )


@service(name="knowledge.facade")
class KnowledgeFacade:
    def __init__(
        self,
        catalog: CatalogService,
        bindings: DomainBindingRepository,
        domains: NativeDomains,
        settings: KnowledgeSettings,
        curated: Provider[CuratedCorpusPort | None] | None = None,
        knowledge_settings: OrganizationKnowledgeService | None = None,
        source_reader: Provider[SourceReader | None] | None = None,
        query_policy: WorkspaceQueryPolicyPort | None = None,
    ):
        self.catalog, self.bindings, self.domains, self.settings = catalog, bindings, domains, settings
        self.curated = curated
        self.knowledge_settings = knowledge_settings
        self.source_reader = source_reader
        self.query_policy = query_policy

    async def authorize_source_entries(
        self,
        subject,
        tenant,
        identifiers,
        *,
        version_id=None,
        extraction_id=None,
        part_id=None,
        operation=None,
    ):
        reader = self.source_reader.get() if self.source_reader is not None else None
        if reader is None:
            return None
        return await reader.entries(
            subject,
            tenant,
            identifiers,
            version_id=version_id,
            extraction_id=extraction_id,
            part_id=part_id,
            operation=operation,
        )

    async def _chain(
        self, subject: str, tenant_id: str, entry_id: str, permission="catalog:read", *, identities_only=False
    ):
        await self.catalog._refresh_managed_memberships(subject)
        async with policy_read():
            return await self._read_chain(
                subject, tenant_id, entry_id, permission, identities_only=identities_only
            )

    async def _read_chain(
        self, subject: str, tenant_id: str, entry_id: str, permission="catalog:read", *, identities_only=False
    ):
        chain, seen = [], set()
        current = entry_id
        while current is not None:
            if current in seen or len(seen) >= 16:
                raise InvalidHierarchy("Catalog ancestry is cyclic or too deep", code="INVALID_ANCESTRY")
            seen.add(current)
            entry = await (self.catalog.get_identity if identities_only else self.catalog.get)(
                subject, tenant_id, current
            )
            if entry.status == "archived":
                raise AccessDenied("This resource or its ancestor is archived", code="RESOURCE_ARCHIVED")
            chain.append(entry)
            current = entry.parent_id
        if not chain or chain[-1].kind != "workspace":
            raise InvalidHierarchy("Resource has no valid workspace ancestor", code="INVALID_ANCESTRY")
        workspace = chain[-1]
        project = next((entry for entry in chain if entry.kind == "project"), None)
        for index, entry in enumerate(chain):
            parent = chain[index + 1] if index + 1 < len(chain) else None
            if (parent.kind if parent else None) not in PARENTS.get(entry.kind, ()):
                raise InvalidHierarchy("Resource ancestry has incompatible kinds", code="INVALID_ANCESTRY")
            if entry.workspace_id != workspace.id or (
                entry.kind != "workspace" and entry.project_id != (project.id if project else None)
            ):
                raise InvalidHierarchy("Resource ancestry disagrees with its scope", code="INVALID_ANCESTRY")
        await self.catalog.authorize(subject, tenant_id, permission, workspace.id)
        return chain

    async def binding(self, tenant_id: str, catalog_id: str, domain: str, *, entry=None) -> DomainBinding:
        observed = snapshot_values(self, "bindings")
        key = (tenant_id, domain, catalog_id)
        rows = observed.get(key) if observed is not None else None
        if rows is None:
            rows = await self.bindings.find_all(tenant_id=tenant_id, catalog_id=catalog_id, domain=domain)
            if observed is not None:
                observed[key] = rows
        if not rows:
            raise AccessDenied("The resource has no admitted domain binding", code="BINDING_UNAVAILABLE")
        binding = rows[0]
        if entry is not None and (
            binding.workspace_id != entry.workspace_id or binding.entity_kind != entry.kind
        ):
            raise AccessDenied("Native binding scope disagrees with catalog", code="BINDING_SCOPE_MISMATCH")
        if entry is not None:
            workspace = (
                binding
                if entry.kind == "workspace"
                else await self.binding(tenant_id, entry.workspace_id, domain)
            )
            if binding.native_workspace_id != workspace.native_id or workspace.entity_kind != "workspace":
                raise AccessDenied(
                    "Native workspace disagrees with its admitted workspace binding",
                    code="BINDING_SCOPE_MISMATCH",
                )
        return binding

    async def direct_sql_binding(self, tenant_id, workspace):
        binding = await self.binding(tenant_id, workspace.id, "structured", entry=workspace)
        aliases = await self.bindings.find_all(
            tenant_id=tenant_id,
            native_workspace_id=binding.native_workspace_id,
            domain="structured",
            entity_kind="workspace",
        )
        if {row.catalog_id for row in aliases} != {workspace.id}:
            raise AccessDenied("Structured workspace binding is ambiguous", code="BINDING_SCOPE_MISMATCH")
        return binding.native_workspace_id

    async def _bind(self, subject, tenant_id, entry, domain, native_id, native_workspace_id, details=None):
        rows = await self.bindings.find_all(tenant_id=tenant_id, catalog_id=entry.id, domain=domain)
        if rows:
            if rows[0].native_id != str(native_id) or rows[0].native_workspace_id != str(native_workspace_id):
                raise InvalidHierarchy(
                    "An existing native binding cannot be replaced", code="BINDING_CONFLICT"
                )
            return rows[0]
        binding = DomainBinding(
            id=str(uuid4()),
            tenant_id=tenant_id,
            catalog_id=entry.id,
            workspace_id=entry.workspace_id,
            domain=domain,
            entity_kind=entry.kind,
            native_id=str(native_id),
            native_workspace_id=str(native_workspace_id),
            details_json=details or {},
            created_by=subject,
        )
        try:
            return await self.bindings.save(binding)
        except DuplicateKeyException:
            existing = await self.binding(tenant_id, entry.id, domain)
            if existing.native_id != str(native_id):
                raise InvalidHierarchy(
                    "Concurrent native bindings disagree", code="BINDING_CONFLICT"
                ) from None
            return existing

    async def _workspace(self, subject, tenant_id, workspace, domain):
        rows = await self.bindings.find_all(tenant_id=tenant_id, catalog_id=workspace.id, domain=domain)
        if rows:
            return await self.binding(tenant_id, workspace.id, domain, entry=workspace)
        native = await self.domains.ensure_workspace(
            domain=domain, tenant_id=tenant_id, catalog_id=workspace.id, name=workspace.name, actor=subject
        )
        return await self._bind(subject, tenant_id, workspace, domain, native, native)

    async def upload(
        self,
        subject,
        tenant_id,
        *,
        workspace_id,
        project_id,
        parent_id,
        mode,
        filename,
        content: bytes,
        _on_source=None,
    ):
        chain = await self._chain(subject, tenant_id, parent_id, "ingest:write")
        parent, workspace = chain[0], chain[-1]
        if (
            parent.kind not in {"collection", "corpus"}
            or workspace.id != workspace_id
            or parent.project_id != project_id
        ):
            raise InvalidHierarchy(
                "Select matching workspace, project and collection/corpus", code="INVALID_PARENT"
            )
        self._validate_file(filename, content)
        if mode not in {"document", "dataset"}:
            raise InvalidRequestException("Choose document or dataset mode", code="INVALID_INGEST_MODE")
        metadata = {"sha256": sha256(content).hexdigest(), "bytes": len(content), "mode": mode}
        source = await self.catalog.create(
            subject, tenant_id, kind="source", name=filename, parent_id=parent_id, metadata=metadata
        )
        await self.catalog.update(subject, tenant_id, source.id, {"status": "pending"})
        if _on_source is not None:
            await _on_source(await self.catalog.get(subject, tenant_id, source.id))
        domain = "canon" if mode == "document" else "structured"
        created_assets = []
        try:
            native_workspace = await self._workspace(subject, tenant_id, workspace, domain)
            arguments = dict(
                tenant_id=tenant_id,
                workspace_id=native_workspace.native_id,
                catalog_workspace_id=workspace.id,
                filename=filename,
                content=content,
                actor=subject,
                source_catalog_id=source.id,
            )
            if mode == "document":

                async def authorize_document_commit():
                    await self._chain(subject, tenant_id, source.id, "ingest:write")
                    await self.catalog.authorize(subject, tenant_id, "catalog:write", workspace.id)

                arguments["authorize_commit"] = authorize_document_commit
            result = await (
                self.domains.ingest_document(**arguments)
                if mode == "document"
                else self.domains.ingest_dataset(**arguments)
            )
            native_id = result["source_id"] if mode == "document" else result["file_id"]
            await self._bind(
                subject, tenant_id, source, domain, native_id, native_workspace.native_id, result
            )
            asset = await self.catalog.create(
                subject,
                tenant_id,
                kind=mode,
                name=filename,
                parent_id=source.id,
                metadata={"sha256": metadata["sha256"]},
            )
            created_assets.append(asset)
            await self.catalog.update(subject, tenant_id, asset.id, {"status": "pending"})
            await self._bind(
                subject,
                tenant_id,
                asset,
                domain,
                result["source_id"] if mode == "document" else result["dataset_id"],
                native_workspace.native_id,
                result,
            )
            for table in result.get("tables", []):
                node = await self.catalog.create(
                    subject,
                    tenant_id,
                    kind="table",
                    name=table["name"],
                    parent_id=asset.id,
                    metadata={"snapshot_id": table.get("snapshot_id")},
                )
                created_assets.append(node)
                await self.catalog.update(subject, tenant_id, node.id, {"status": "pending"})
                await self._bind(
                    subject, tenant_id, node, domain, table["table_id"], native_workspace.native_id, table
                )
            for created in created_assets:
                await self.catalog.update(subject, tenant_id, created.id, {"status": "ready"})
            asset = await self.catalog.get(subject, tenant_id, asset.id)
            source = await self.catalog.update(subject, tenant_id, source.id, {"status": "ready"})
            return {"source": entry_dto(source), "assets": [entry_dto(asset)]}
        except Exception as error:
            for created in created_assets:
                await self.catalog.update(subject, tenant_id, created.id, {"status": "error"})
            await self.catalog.update(
                subject,
                tenant_id,
                source.id,
                {"status": "error", "metadata": {**metadata, "failure_type": type(error).__name__}},
            )
            raise

    def _validate_file(self, filename, content):
        if (
            not filename
            or len(filename) > 255
            or filename in {".", ".."}
            or any(character in filename for character in ("/", "\\", "\0"))
        ):
            raise ValueError("Use a filename without directory components")
        if not content:
            raise InvalidRequestException("The uploaded file is empty", code="EMPTY_UPLOAD")
        if len(content) > self.settings.max_upload_bytes:
            raise PayloadTooLargeException(
                "Upload exceeds the configured byte limit", code="UPLOAD_TOO_LARGE"
            )

    async def _admit_search(
        self,
        subject,
        tenant_id,
        *,
        workspace_id,
        project_id,
        collection_id,
        asset_ids,
        curated,
        _source_admitted=False,
    ) -> SearchAdmission:
        await self.catalog._refresh_managed_memberships(subject)
        async with policy_read():
            await self.catalog._prefetch_ancestry(
                tenant_id, [value for value in (workspace_id, project_id, collection_id) if value]
            )
            for identifier, kinds in (
                (workspace_id, {"workspace"}),
                (project_id, {"project"}),
                (collection_id, {"collection", "corpus"}),
            ):
                if identifier:
                    selected = (await self._chain(subject, tenant_id, identifier, "knowledge:search"))[0]
                    if selected.kind not in kinds or (workspace_id and selected.workspace_id != workspace_id):
                        raise InvalidHierarchy(
                            "Search filters disagree with their ancestry", code="INVALID_SEARCH_SCOPE"
                        )
                    if (
                        project_id
                        and selected.kind not in {"workspace"}
                        and selected.project_id != project_id
                    ):
                        raise InvalidHierarchy(
                            "Search filters disagree with their project", code="INVALID_SEARCH_SCOPE"
                        )
            if asset_ids is not None and (
                not isinstance(asset_ids, list)
                or len(asset_ids) > (1000 if _source_admitted else 128)
                or any(
                    not isinstance(identifier, str) or not 1 <= len(identifier) <= 64
                    for identifier in asset_ids
                )
            ):
                raise InvalidRequestException(
                    "Select at most 128 valid asset IDs", code="INVALID_ASSET_SCOPE"
                )
            await self.catalog._prefetch_ancestry(tenant_id, asset_ids or ())
            assets = (
                await self.catalog.list(subject, tenant_id, kind="document", workspace_id=workspace_id)
                if asset_ids is None
                else [
                    (await self._chain(subject, tenant_id, identifier, "knowledge:search"))[0]
                    for identifier in dict.fromkeys(asset_ids)
                ]
            )
            if asset_ids is None and curated is not None:
                assets += await self.catalog.list(
                    subject, tenant_id, kind="knowledge_item", workspace_id=workspace_id
                )
            await self.catalog._prefetch_ancestry(tenant_id, [entry.id for entry in assets])
            observed = snapshot_values(self, "bindings")
            if observed is not None:
                identifiers = tuple(
                    dict.fromkeys([entry.id for entry in assets] + [entry.workspace_id for entry in assets])
                )
                for identifier in identifiers:
                    observed[(tenant_id, "canon", identifier)] = []
                for binding in await self.bindings.for_catalog_ids(tenant_id, "canon", identifiers):
                    observed[(tenant_id, "canon", binding.catalog_id)] = [binding]
            groups = {}
            curated_groups = {}
            for asset in assets:
                chain = await self._chain(subject, tenant_id, asset.id, "knowledge:search")
                asset = chain[0]
                mismatched = (
                    asset.kind not in {"document", "knowledge_item"}
                    or (workspace_id and asset.workspace_id != workspace_id)
                    or (project_id and asset.project_id != project_id)
                    or (collection_id and collection_id not in {entry.id for entry in chain})
                )
                if mismatched:
                    if asset_ids is not None:
                        raise InvalidHierarchy(
                            "Selected assets disagree with the document search context",
                            code="INVALID_ASSET_SCOPE",
                        )
                    continue
                if asset.kind == "document" and asset.status != "ready":
                    if asset_ids is not None:
                        raise ConflictException(
                            "Document intake is unfinished; inspect its retained upload before searching",
                            code="DOCUMENT_NOT_READY",
                        )
                    continue
                binding = await self.binding(tenant_id, asset.id, "canon", entry=asset)
                if asset.kind == "knowledge_item":
                    if curated is None:
                        raise AccessDenied("Curated retrieval is unavailable", code="KNOWLEDGE_UNAVAILABLE")
                    key = (asset.workspace_id, binding.native_workspace_id)
                    groups.setdefault(key, {})
                    curated_groups.setdefault(key, {})[binding.native_id] = (asset, chain[1])
                    continue
                groups.setdefault((asset.workspace_id, binding.native_workspace_id), {})[
                    binding.native_id
                ] = (
                    asset,
                    chain[1],
                )
            if len(groups) > self.settings.max_search_workspaces:
                raise InvalidRequestException(
                    "Narrow the search to a workspace or project", code="SEARCH_SCOPE_TOO_WIDE"
                )
            return SearchAdmission(assets, groups, curated_groups)

    async def _authorize_search_assets(self, subject, tenant_id, identifiers) -> None:
        await self.catalog._refresh_managed_memberships(subject)
        async with policy_read():
            await self.catalog._prefetch_ancestry(tenant_id, identifiers)
            for identifier in identifiers:
                await self._chain(subject, tenant_id, identifier, "knowledge:search")

    async def search(
        self,
        subject,
        tenant_id,
        *,
        question,
        workspace_id=None,
        project_id=None,
        collection_id=None,
        asset_ids=None,
        limit=10,
        answer=False,
        reader_source_connections=None,
        _capture: NativeEvidenceReceipt | None = None,
    ):
        if not question.strip() or not 1 <= limit <= 100:
            raise InvalidRequestException(
                "Supply a question and a limit from 1 to 100", code="INVALID_SEARCH"
            )
        reader = self.source_reader.get() if self.source_reader is not None else None
        source_operation = (
            await reader.begin(subject, tenant_id, reader_source_connections) if reader else None
        )
        curated = self.curated.get() if self.curated is not None else None
        if reader is not None:
            if asset_ids is not None and (
                not isinstance(asset_ids, list)
                or len(asset_ids) > 128
                or any(not isinstance(value, str) or not 1 <= len(value) <= 64 for value in asset_ids)
            ):
                raise InvalidRequestException(
                    "Select at most 128 valid asset IDs", code="INVALID_ASSET_SCOPE"
                )
            asset_ids = await reader.search_assets(
                subject,
                tenant_id,
                asset_ids=asset_ids,
                operation=source_operation,
                workspace_id=workspace_id,
                project_id=project_id,
                collection_id=collection_id,
            )
        admission = await self._admit_search(
            subject,
            tenant_id,
            workspace_id=workspace_id,
            project_id=project_id,
            collection_id=collection_id,
            asset_ids=asset_ids,
            curated=curated,
            _source_admitted=reader is not None,
        )
        assets, groups, curated_groups = admission.assets, admission.documents, admission.curated
        hits, citations, answers = [], [], []
        curated_selections = []
        policy = await settings_for_operation(self.knowledge_settings, subject, tenant_id)
        receipt: NativeEvidenceReceipt = (
            _capture
            if _capture is not None
            else NativeEvidenceReceipt(subject, tenant_id, operation="search")
        )
        receipt.single_document_group = len(groups) == 1 and not any(curated_groups.values())
        if source_operation is not None:
            source_operation.bind_receipt(receipt)
        if not groups:
            identifiers = tuple(
                dict.fromkeys(
                    [entry.id for entry in assets]
                    + [identifier for identifier in (workspace_id, project_id, collection_id) if identifier]
                )
            )

            async def authorize_empty_search():
                if identifiers:
                    await self._authorize_search_assets(subject, tenant_id, identifiers)
                else:
                    await self.catalog.authorize(subject, tenant_id, "knowledge:search", workspace_id)

            await authorize_empty_search()
            receipt.empty_catalog_search(subject, tenant_id, authorize_empty_search)
        for (catalog_workspace, native_workspace), admitted in groups.items():
            knowledge = curated_groups.get((catalog_workspace, native_workspace), {})
            admitted_ids = tuple(asset.id for asset, _ in [*admitted.values(), *knowledge.values()])

            async def authorize_model(asset_ids=admitted_ids):
                await self._authorize_search_assets(subject, tenant_id, asset_ids)

            receipt.authorize_model = authorize_model
            receipt.admit_documents(tenant_id, native_workspace, subject, admitted)
            curated_retrieve = None
            curated_rlm = None
            if knowledge and curated is not None:
                selections = await curated.admit(
                    subject, tenant_id, [asset.id for asset, _ in knowledge.values()]
                )

                curated_selections.extend(selections)

                async def fetch_curated(*, query, limit, selected=selections, native=native_workspace):
                    return await curated.search(
                        subject, tenant_id, native, selected, query=query, limit=limit, _capture=receipt
                    )

                curated_retrieve = fetch_curated
                receipt.admit_knowledge(tenant_id, native_workspace, subject, knowledge, selections)

                async def bind_curated_rlm(selected=selections, native=native_workspace):
                    return await curated.rlm(subject, tenant_id, native, selected)

                curated_rlm = bind_curated_rlm
            result = await self.domains.search(
                tenant_id=tenant_id,
                workspace_id=native_workspace,
                catalog_workspace_id=catalog_workspace,
                source_ids=sorted(admitted),
                question=question,
                limit=limit,
                answer=answer,
                actor=subject,
                _knowledge_settings_snapshot=policy,
                _capture=receipt,
                **({"_curated_retrieve": curated_retrieve} if curated_retrieve is not None else {}),
                **({"_curated_rlm": curated_rlm} if curated_rlm is not None else {}),
            )
            for hit in result.get("hits", []):
                source_id = hit.get("source_id")
                if hit.get("source_kind") == "knowledge_version":
                    if source_id not in knowledge:
                        raise AccessDenied(
                            "Domain returned unadmitted knowledge", code="DOMAIN_SCOPE_MISMATCH"
                        )
                    asset, _ = knowledge[source_id]
                    proof = receipt.knowledge_sources.get(str(hit.get("chunk_id")))
                    if proof is None or proof.asset_id != asset.id:
                        raise AccessDenied(
                            "Exact committed knowledge provenance is required", code="EVIDENCE_UNAVAILABLE"
                        )
                    hits.append(
                        {
                            "id": str(hit["chunk_id"]),
                            "title": proof.title,
                            "text": hit.get("content", ""),
                            "score": hit.get("score", 0),
                            "asset_id": asset.id,
                            "source_id": None,
                            "kind": "knowledge_version",
                            "knowledge_item_id": asset.id,
                            "knowledge_version_id": proof.knowledge_version_id,
                            "knowledge_version": proof.knowledge_version,
                        }
                    )
                    continue
                if source_id not in admitted:
                    raise AccessDenied("Domain returned an unadmitted source", code="DOMAIN_SCOPE_MISMATCH")
                asset, source = admitted[source_id]
                identifier = str(hit.get("chunk_id") or hit.get("id"))
                observed = receipt.documents.get(identifier)
                source_reference = None
                if observed is not None:
                    content = hit.get("content")
                    if (
                        observed.workspace_id != native_workspace
                        or observed.source_id != source_id
                        or observed.chunk_id != identifier
                        or not isinstance(content, str)
                        or observed.digest != sha256(content.encode()).hexdigest()
                        or observed.quote != content[:8000]
                    ):
                        raise AccessDenied(
                            "Search hit differs from its observed source", code="EVIDENCE_UNAVAILABLE"
                        )
                    from koinon.knowledge.evidence_capture import document_reference

                    source_reference = document_reference(
                        observed, asset_id=asset.id, source_id=source.id, title=asset.name[:255]
                    ).model_dump(mode="json")
                elif any(row.workspace_id == native_workspace for row in receipt.documents.values()):
                    raise AccessDenied(
                        "Search hit has no matching source observation", code="EVIDENCE_UNAVAILABLE"
                    )
                hits.append(
                    {
                        "id": identifier,
                        "title": asset.name,
                        "text": hit.get("content", ""),
                        "score": hit.get("score", 0),
                        "asset_id": asset.id,
                        "source_id": source.id,
                        "source_reference": source_reference,
                    }
                )
            for citation in result.get("citations", []):
                if citation.get("source_kind") == "knowledge_version":
                    proof = receipt.knowledge_sources.get(str(citation.get("chunk_id")))
                    if citation.get("source_id") not in knowledge or proof is None:
                        raise AccessDenied("Answer cited unadmitted knowledge", code="DOMAIN_SCOPE_MISMATCH")
                    citations.append(
                        {
                            **citation,
                            "asset_id": proof.asset_id,
                            "source_id": None,
                            "kind": "knowledge_version",
                            "knowledge_item_id": proof.asset_id,
                            "knowledge_version_id": proof.knowledge_version_id,
                            "knowledge_version": proof.knowledge_version,
                        }
                    )
                    continue
                if citation.get("source_id") not in admitted:
                    raise AccessDenied("Answer cited an unadmitted source", code="DOMAIN_SCOPE_MISMATCH")
                asset, source = admitted[citation["source_id"]]
                citations.append({**citation, "asset_id": asset.id, "source_id": source.id})
            if result.get("answer"):
                answers.append(result["answer"])
        if curated_selections and curated is not None:

            async def authorize_knowledge():
                await curated.authorize_release(subject, tenant_id, tuple(curated_selections))

            receipt.authorize_knowledge = authorize_knowledge
            await authorize_knowledge()
        response: dict = {"hits": sorted(hits, key=lambda hit: hit.get("score") or 0, reverse=True)[:limit]}
        if answer:
            response.update(answer="\n\n".join(answers), citations=citations)
        response["knowledge_settings_snapshot"] = policy.model_dump(mode="json")
        if source_operation is not None:
            await source_operation.release()
        return response

    async def query(
        self,
        subject,
        tenant_id,
        *,
        dataset_id,
        question,
        conversation_id=None,
        sql=None,
        reader_source_connections=None,
        _capture: NativeEvidenceReceipt | None = None,
        _query_commit: QueryCommit | None = None,
        _query_publication_guard: QueryPublicationGuard | None = None,
        _query_authorize: QueryAuthorize | None = None,
    ):
        reader = self.source_reader.get() if self.source_reader is not None else None
        source_operation = (
            await reader.begin(subject, tenant_id, reader_source_connections) if reader else None
        )
        source_operation = await self.authorize_source_entries(
            subject, tenant_id, (dataset_id,), operation=source_operation
        )
        chain = await self._chain(subject, tenant_id, dataset_id, "query:execute")
        if chain[0].kind != "dataset":
            raise InvalidHierarchy("Select a dataset", code="INVALID_DATASET")
        self._ready_dataset(chain[0])
        binding = await self.binding(tenant_id, dataset_id, "structured", entry=chain[0])
        policy = await settings_for_operation(self.knowledge_settings, subject, tenant_id)
        _capture = _capture or NativeEvidenceReceipt(subject, tenant_id)
        if source_operation is not None:
            from koinon.knowledge.native_provenance import bind_structured_source

            bind_structured_source(_capture, source_operation, dataset_id, binding)

        confirm_direct_policy = None
        if sql is not None:
            if self.query_policy is None or source_operation is None:
                raise ServiceUnavailableException(
                    "Direct SQL requires workspace policy and source authorization",
                    code="QUERY_POLICY_UNAVAILABLE",
                )
            if await self.direct_sql_binding(tenant_id, chain[-1]) != binding.native_workspace_id:
                raise AccessDenied("Structured workspace binding changed", code="BINDING_SCOPE_MISMATCH")
            direct_policy = await self.query_policy.read(subject, tenant_id, binding.native_workspace_id)
            direct_policy.require_enabled()

            confirm_direct_policy = partial(
                self.query_policy.confirm,
                subject,
                tenant_id,
                binding.native_workspace_id,
                direct_policy.revision,
            )

        async def authorize_model():
            if _query_authorize is not None:
                await _query_authorize()
            current = await self._chain(subject, tenant_id, dataset_id, "query:execute")
            self._ready_dataset(current[0])
            if source_operation is not None and source_operation.used:
                await source_operation.release()

        _capture.authorize_model = authorize_model

        async def commit(value):
            if _query_commit is not None:
                await _query_commit({**value, "knowledge_settings_snapshot": policy.model_dump(mode="json")})

        async def local_authorize():
            current = await self._chain(subject, tenant_id, dataset_id, "query:execute")
            self._ready_dataset(current[0])

            if confirm_direct_policy is not None:
                current_dataset = await self.binding(tenant_id, dataset_id, "structured", entry=current[0])
                if (
                    current_dataset.native_id != binding.native_id
                    or await self.direct_sql_binding(tenant_id, current[-1]) != binding.native_workspace_id
                ):
                    raise AccessDenied("Structured query binding changed", code="BINDING_SCOPE_MISMATCH")

        result = await self.domains.query(
            **(
                {"_direct_policy_confirm": confirm_direct_policy} if confirm_direct_policy is not None else {}
            ),
            tenant_id=tenant_id,
            workspace_id=binding.native_workspace_id,
            catalog_workspace_id=chain[0].workspace_id,
            dataset_id=binding.native_id,
            dataset_allowlist={binding.native_id},
            question=question,
            conversation_id=conversation_id,
            sql=sql,
            actor=subject,
            _knowledge_settings_snapshot=policy,
            **(
                {"_source_operation": source_operation, "_query_local_authorize": local_authorize}
                if source_operation is not None
                else {}
            ),
            **({"_capture": _capture} if _capture is not None else {}),
            **(
                {"_query_commit": commit, "_query_publication_guard": _query_publication_guard}
                if _query_commit is not None or _query_publication_guard is not None
                else {}
            ),
        )
        if source_operation is not None:
            await source_operation.release()
        if confirm_direct_policy is not None:
            await local_authorize()
            await confirm_direct_policy(publication=False)
        return {**result, "knowledge_settings_snapshot": policy.model_dump(mode="json")}

    async def schema(self, subject, tenant_id, dataset_id, *, _capture: NativeEvidenceReceipt | None = None):
        reader = self.source_reader.get() if self.source_reader is not None else None
        source_operation = await reader.begin(subject, tenant_id, None) if reader else None
        source_operation = await self.authorize_source_entries(
            subject, tenant_id, (dataset_id,), operation=source_operation
        )
        chain = await self._chain(subject, tenant_id, dataset_id)
        if chain[0].kind != "dataset":
            raise InvalidHierarchy("Select a dataset", code="INVALID_DATASET")
        self._ready_dataset(chain[0])
        binding = await self.binding(tenant_id, dataset_id, "structured", entry=chain[0])
        _capture = _capture or NativeEvidenceReceipt(subject, tenant_id)
        if source_operation is not None:
            from koinon.knowledge.native_provenance import bind_structured_source

            bind_structured_source(_capture, source_operation, dataset_id, binding)
        result = await self.domains.schema(
            tenant_id=tenant_id,
            workspace_id=binding.native_workspace_id,
            dataset_id=binding.native_id,
            actor=subject,
            **({"_capture": _capture} if _capture is not None else {}),
        )
        table_ids = {}
        for table in await self.catalog.list(
            subject,
            tenant_id,
            kind="table",
            parent_id=dataset_id,
            **({"_include_imported": True} if source_operation is not None else {}),
        ):
            await self._chain(subject, tenant_id, table.id)
            native = await self.binding(tenant_id, table.id, "structured", entry=table)
            table_ids[native.native_id] = table.id
        for table in result.get("tables", []):
            if str(table["id"]) not in table_ids:
                raise AccessDenied("Schema returned an unadmitted table", code="DOMAIN_SCOPE_MISMATCH")
            table["id"] = table_ids[str(table["id"])]
        if source_operation is not None:
            await source_operation.release()
        return result

    @staticmethod
    def _ready_dataset(dataset):
        if dataset.status != "ready" or dataset.metadata_json.get("_koinon_intake"):
            raise ConflictException(
                "Dataset intake is unfinished; reconcile the retained file version before querying",
                code="DATASET_NOT_READY",
            )

    async def authorize_document_read(self, subject, tenant_id, document_id):
        chain = await self._chain(subject, tenant_id, document_id)
        if chain[0].kind != "document":
            raise InvalidHierarchy("Select a document", code="INVALID_DOCUMENT")
        return chain, await self.binding(tenant_id, document_id, "canon", entry=chain[0])

    async def _document(self, subject, tenant_id, document_id):
        return await self.authorize_document_read(subject, tenant_id, document_id)

    async def document_chunks(
        self, subject, tenant_id, document_id, *, offset=0, limit=50, page=None, section=None, q=None
    ):
        source_operation = await self.authorize_source_entries(subject, tenant_id, (document_id,))
        chain, binding = await self._document(subject, tenant_id, document_id)
        if (
            not 0 <= offset <= 100000
            or not 1 <= limit <= 100
            or (page is not None and page < 1)
            or (section is not None and len(section) > 256)
            or (q is not None and len(q) > 512)
        ):
            raise InvalidRequestException("Invalid chunk pagination or filters", code="INVALID_CHUNK_FILTER")
        result = await self.domains.document_chunks(
            tenant_id=tenant_id,
            workspace_id=binding.native_workspace_id,
            source_id=binding.native_id,
            actor=subject,
            offset=offset,
            limit=limit,
            page=page,
            section=section,
            q=q,
        )
        if source_operation is not None:
            await source_operation.release()
        return {
            **result,
            "document_id": document_id,
            "source_id": chain[1].id,
            "native_source_id": binding.native_id,
        }

    async def document_original(self, subject, tenant_id, document_id):
        source_operation = await self.authorize_source_entries(subject, tenant_id, (document_id,))
        _, binding = await self._document(subject, tenant_id, document_id)
        result = await self.domains.document_original(
            tenant_id=tenant_id,
            workspace_id=binding.native_workspace_id,
            source_id=binding.native_id,
            actor=subject,
            max_bytes=self.settings.max_upload_bytes,
        )
        if source_operation is not None:
            await source_operation.release()
        return result

    async def lineage(self, subject, tenant_id, asset_id=None):
        source_operation = (
            await self.authorize_source_entries(subject, tenant_id, (asset_id,)) if asset_id else None
        )
        entries = (
            [*await self._chain(subject, tenant_id, asset_id)]
            if asset_id
            else await self.catalog.list(subject, tenant_id)
        )
        nodes, edges = {}, []
        for entry in entries:
            await self._chain(subject, tenant_id, entry.id)
            nodes[entry.id] = {"id": entry.id, "label": entry.name, "kind": entry.kind}
            if entry.parent_id:
                edges.append({"source": entry.parent_id, "target": entry.id, "label": "contains"})
        if asset_id and entries[0].kind in {"document", "dataset"}:
            asset = entries[0]
            domain = "canon" if asset.kind == "document" else "structured"
            binding = await self.binding(tenant_id, asset_id, domain, entry=asset)
            retained = await self.domains.lineage(
                domain=domain,
                tenant_id=tenant_id,
                workspace_id=binding.native_workspace_id,
                native_id=binding.native_id,
                entity_kind=asset.kind,
                actor=subject,
                limit=self.settings.max_lineage_nodes,
            )
            table_ids = {}
            if asset.kind == "dataset":
                for table in await self.catalog.list(
                    subject,
                    tenant_id,
                    kind="table",
                    parent_id=asset_id,
                    **({"_include_imported": True} if source_operation is not None else {}),
                ):
                    await self._chain(subject, tenant_id, table.id)
                    native = await self.binding(tenant_id, table.id, domain, entry=table)
                    table_ids[native.native_id] = table.id
            replacements = {"$asset": asset_id}
            for node in retained.get("nodes", []):
                identifier = node["id"]
                if node["kind"] == "table":
                    if node.get("native_id") not in table_ids:
                        raise AccessDenied(
                            "Lineage returned an unadmitted table", code="DOMAIN_SCOPE_MISMATCH"
                        )
                    replacements[identifier] = table_ids[node["native_id"]]
                    identifier = replacements[identifier]
                nodes[identifier] = {**node, "id": identifier}
            edges.extend(
                {
                    **edge,
                    "source": replacements.get(edge["source"], edge["source"]),
                    "target": replacements.get(edge["target"], edge["target"]),
                }
                for edge in retained.get("edges", [])
            )
        admitted = set(list(nodes)[: self.settings.max_lineage_nodes])
        if source_operation is not None:
            await source_operation.release()
        return {
            "nodes": [node for key, node in nodes.items() if key in admitted],
            "edges": [edge for edge in edges if edge["source"] in admitted and edge["target"] in admitted],
        }
