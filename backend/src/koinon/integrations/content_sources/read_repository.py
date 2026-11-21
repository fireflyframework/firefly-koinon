# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Resolve immutable imports in bounded primary reads; never contact a provider here."""

from types import SimpleNamespace
from typing import Literal, cast

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import cast as sql_cast
from sqlalchemy import func, literal, or_, select, true, tuple_
from sqlalchemy.dialects.postgresql import JSONB

from koinon.integrations.content_sources.dtos import Provider
from koinon.integrations.content_sources.entities import PersonalSourceConnection
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.import_entities import SourceImportAttempt
from koinon.integrations.content_sources.mapping_entities import SourceMapping, SourceObject
from koinon.integrations.content_sources.read_dtos import (
    LocalFolderSourcePin,
    LocalSourcePin,
    ResolvedFolderSourceOrigin,
    ResolvedSourceOrigin,
)
from koinon.integrations.content_sources.reader_access import RemoteFolderReadTarget, RemoteReadTarget
from koinon.integrations.content_sources.sync_entities import (
    SourceFolderBinding,
    SourceFolderPublication,
    SourceImportedAsset,
    SourceImportedVersion,
    SourceMappingPolicy,
    SourceSyncCompletionEvidence,
    SourceSyncObservation,
    SourceSyncRun,
    SourceSyncState,
    SourceSyncWork,
)
from koinon.jobs.entities import Job  # noqa: F401 -- sync runs reference canonical job metadata
from koinon.knowledge.bulk.entities import BulkItem  # noqa: F401 -- source attempts reference intake metadata
from koinon.knowledge.entities import DomainBinding


@repository(name="content_sources.read_repository")
class SourceReadRepository(Repository[SourceImportedAsset, str]):
    async def document_owners(self, tenant, native_workspace, native_source, lineage):
        """Resolve retained owners, including unacknowledged admissions, before permissions."""
        from koinon.integrations.content_sources.publication_entities import SourcePublicationBaseline

        if not lineage or len(lineage) > 1000:
            raise SourceError("unavailable")
        sources = {item[1] for item in lineage}
        attempts = {item[2] for item in lineage if item[2] is not None}
        retained = select(SourceImportedVersion.attempt_id).where(
            SourceImportedVersion.tenant_id == tenant,
            SourceImportedVersion.domain == "canon",
            SourceImportedVersion.native_workspace_id == native_workspace,
            SourceImportedVersion.native_source_id == native_source,
        )
        imported = SourceImportedVersion
        baseline = SourcePublicationBaseline
        rows = (
            await self._require_session().execute(
                select(
                    SourceImportAttempt.id,
                    SourceImportAttempt.source_id,
                    SourceImportAttempt.asset_id,
                    imported.native_workspace_id,
                    imported.native_source_id,
                    imported.native_version_id,
                    baseline.descriptor_sha256,
                    baseline.acknowledgement_sha256,
                )
                .outerjoin(imported, imported.attempt_id == SourceImportAttempt.id)
                .outerjoin(baseline, baseline.attempt_id == SourceImportAttempt.id)
                .where(
                    SourceImportAttempt.tenant_id == tenant,
                    or_(
                        SourceImportAttempt.source_id.in_(sources),
                        SourceImportAttempt.id.in_(attempts),
                        SourceImportAttempt.id.in_(retained),
                    ),
                )
                .order_by(SourceImportAttempt.id)
                .limit(1001)
            )
        ).all()
        return document_catalog_owners(lineage, rows, native_workspace, native_source)

    def _json_type(self, document, *path):
        if self._require_session().get_bind().dialect.name == "sqlite":
            return func.json_type(document, "$." + ".".join(path))
        selected = sql_cast(document, JSONB)
        for name in path:
            selected = selected[name]
        return func.jsonb_typeof(selected)

    def _values(self, document, *path):
        if self._require_session().get_bind().dialect.name == "sqlite":
            selected = func.json_extract(document, "$." + ".".join(path)) if path else document
            return func.json_each(selected).table_valued("value")
        selected = sql_cast(document, JSONB)
        for name in path:
            selected = selected[name]
        return func.jsonb_array_elements(selected).table_valued("value").lateral()

    def _text(self, document, name):
        if self._require_session().get_bind().dialect.name == "sqlite":
            return func.json_extract(document, "$." + name)
        return sql_cast(document, JSONB)[name].astext

    async def curated_state(self, tenant, identifier):
        from koinon.knowledge.curated.entities import CuratedCatalogState

        value = await self._require_session().scalar(
            select(CuratedCatalogState).where(
                CuratedCatalogState.tenant_id == tenant, CuratedCatalogState.item_id == identifier
            )
        )
        if value is None:
            raise SourceError("access_denied")
        return value

    async def review_references(self, tenant, identifier, owner):
        from koinon.evidence.entities import EvidenceReview

        review = EvidenceReview
        memory = (
            await self._require_session().execute(
                select(review.id, review.snapshot_json["memory_bindings"]).where(
                    review.id == identifier, review.tenant_id == tenant, review.owner_subject == owner
                )
            )
        ).first()
        if memory is None:
            raise SourceError("access_denied")
        values = self._values(review.manifest_json)
        fields = (
            "id",
            "asset_id",
            "kind",
            "source_version_id",
            "extraction_id",
            "source_part_id",
            "snapshot_id",
            "query_id",
            "knowledge_version_id",
        )
        rows = (
            (
                await self._require_session().execute(
                    select(*(self._text(values.c.value, name).label(name) for name in fields))
                    .select_from(review)
                    .join(values, true())
                    .where(review.id == identifier, review.tenant_id == tenant, review.owner_subject == owner)
                    .limit(501)
                )
            )
            .mappings()
            .all()
        )
        if len(rows) > 500:
            raise SourceError("size_exceeded")
        return tuple(SimpleNamespace(**dict(row)) for row in rows), memory[1] or ()

    async def run_references(self, tenant, identifiers, owner):
        from koinon.assistants.entities import ChatRun, ChatThread, ToolResult
        from koinon.assistants.memory.entities import ChatMemoryManifest

        if len(identifiers) > 100:
            raise SourceError("size_exceeded")
        selected = tuple(
            await self._require_session().scalars(
                select(ChatRun.id)
                .join(ChatThread, ChatThread.id == ChatRun.thread_id)
                .where(
                    ChatRun.tenant_id == tenant,
                    ChatThread.tenant_id == tenant,
                    ChatThread.subject == owner,
                    ChatRun.id.in_(identifiers),
                )
            )
        )
        if set(selected) != set(identifiers):
            raise SourceError("access_denied")
        results = (
            await self._require_session().execute(
                select(
                    ToolResult.id,
                    ToolResult.run_id,
                    ToolResult.kind,
                    ToolResult.payload["generation"]["status"].as_string(),
                )
                .where(ToolResult.run_id.in_(selected))
                .limit(2001)
            )
        ).all()
        if len(results) > 2000:
            raise SourceError("size_exceeded")
        sources = await self.result_references(
            tenant,
            tuple(row[0] for row in results),
            owner=owner,
            expected_runs={row[0]: row[1] for row in results},
        )
        row = ChatMemoryManifest
        manifests = (
            await self._require_session().execute(
                select(row.run_id, row.generation_id, row.manifest_sha256)
                .where(row.tenant_id == tenant, row.subject == owner, row.run_id.in_(selected))
                .limit(201)
            )
        ).all()
        if len(manifests) > 200:
            raise SourceError("size_exceeded")
        known_generations = {row[1] for row in manifests}
        if any(
            kind == "generation" and status != "started" and identifier not in known_generations
            for identifier, _, kind, status in results
        ):
            raise SourceError("unavailable")
        bindings = tuple(
            SimpleNamespace(run_id=run, generation_id=generation, manifest_sha256=digest, results=())
            for run, generation, digest in manifests
        )
        return sources, bindings

    async def mutation_entries(self, tenant, identifiers):
        from koinon.catalog.entities import CatalogEntry

        entry = CatalogEntry
        branch = (
            select(entry.id, literal(0).label("depth"))
            .where(entry.tenant_id == tenant, entry.id.in_(identifiers))
            .cte("reader_mutation_branch", recursive=True)
        )
        branch = branch.union_all(
            select(entry.id, branch.c.depth + 1)
            .join(branch, entry.parent_id == branch.c.id)
            .where(entry.tenant_id == tenant, branch.c.depth < 16)
        )
        result = tuple(await self._require_session().scalars(select(branch.c.id).distinct().limit(1001)))
        if len(result) > 1000:
            raise SourceError("size_exceeded")
        return result

    async def curated_entry_references(self, tenant, identifiers):
        from koinon.knowledge.curated.entities import CuratedCatalogState

        state = CuratedCatalogState
        rows = (
            await self._require_session().execute(
                select(
                    state.item_id,
                    func.coalesce(state.serving_version_id, state.head_version_id),
                )
                .where(state.tenant_id == tenant, state.item_id.in_(identifiers))
                .limit(1001)
            )
        ).all()
        if len(rows) > 1000:
            raise SourceError("size_exceeded")
        return tuple(
            SimpleNamespace(
                asset_id=asset,
                kind="knowledge_version",
                knowledge_version_id=version,
                source_version_id=None,
                extraction_id=None,
                source_part_id=None,
                snapshot_id=None,
                query_id=None,
            )
            for asset, version in rows
        )

    async def search_candidates(self, tenant, *, workspace_id=None, project_id=None, collection_id=None):
        from koinon.catalog.entities import CatalogEntry

        entry = CatalogEntry
        statement = select(entry.id).where(
            entry.tenant_id == tenant, entry.kind.in_(("document", "knowledge_item"))
        )
        if workspace_id:
            statement = statement.where(entry.workspace_id == workspace_id)
        if project_id:
            statement = statement.where(entry.project_id == project_id)
        if collection_id:
            branch = (
                select(entry.id, literal(0).label("depth"))
                .where(entry.tenant_id == tenant, entry.id == collection_id)
                .cte("reader_search_branch", recursive=True)
            )
            branch = branch.union_all(
                select(entry.id, branch.c.depth + 1)
                .join(branch, entry.parent_id == branch.c.id)
                .where(entry.tenant_id == tenant, branch.c.depth < 16)
            )
            statement = statement.where(entry.id.in_(select(branch.c.id)))
        rows = tuple(await self._require_session().scalars(statement.order_by(entry.id).limit(1001)))
        if len(rows) > 1000:
            raise SourceError("size_exceeded")
        return rows

    async def memory_references(self, tenant, bindings, owner):
        from koinon.assistants.entities import ChatRun, ChatThread, ToolResult
        from koinon.assistants.memory.entities import ChatMemoryManifest

        if len(bindings) > 200:
            raise SourceError("size_exceeded")
        wanted = {
            binding.generation_id: (binding.run_id, binding.manifest_sha256)
            for binding in bindings
            if binding.generation_id
        }
        if any(wanted[b.generation_id] != (b.run_id, b.manifest_sha256) for b in bindings if b.generation_id):
            raise SourceError("authority_changed")
        results = {pin.id for binding in bindings for pin in binding.results}
        expected_runs = {pin.id: binding.run_id for binding in bindings for pin in binding.results}
        if wanted:
            row = ChatMemoryManifest
            session = self._require_session()
            # A hidden manifest and a missing manifest both produce a NULL outer join.
            visible_absence = true()
            if session.get_bind().dialect.name == "postgresql":
                visible_absence = ~func.pg_catalog.row_security_active("public.koinon_chat_memory_manifests")
            generations = (
                await session.execute(
                    select(
                        ToolResult.id,
                        ChatRun.id,
                        ChatThread.id,
                        row.id,
                        row.run_id,
                        row.thread_id,
                        row.tenant_id,
                        row.subject,
                        row.manifest_sha256,
                    )
                    .select_from(ToolResult)
                    .join(ChatRun, ChatRun.id == ToolResult.run_id)
                    .join(ChatThread, ChatThread.id == ChatRun.thread_id)
                    .outerjoin(row, row.generation_id == ToolResult.id)
                    .where(
                        ToolResult.id.in_(wanted),
                        ToolResult.kind == "generation",
                        ChatRun.tenant_id == tenant,
                        ChatThread.tenant_id == tenant,
                        ChatThread.subject == owner,
                        ChatThread.deleted_at.is_(None),
                        or_(row.id.is_not(None), visible_absence),
                    )
                )
            ).all()
            if len(generations) != len(wanted) or any(
                (run, checksum) != wanted[gen]
                or mid is not None
                and (m_run, m_thread, m_tenant, m_owner) != (run, thread, tenant, owner)
                for gen, run, thread, mid, m_run, m_thread, m_tenant, m_owner, checksum in generations
            ):
                raise SourceError("authority_changed")
            present = [
                (gen, run, checksum) for gen, (run, checksum) in wanted.items() if checksum is not None
            ]
            for path in ("dependencies", "turns") if present else ():
                dependencies = self._values(row.manifest_json, path)
                pins = self._values(dependencies.c.value, "result_pins")
                referenced = (
                    await self._require_session().execute(
                        select(self._text(dependencies.c.value, "run_id"), self._text(pins.c.value, "id"))
                        .select_from(row)
                        .join(dependencies, true())
                        .join(pins, true())
                        .where(
                            row.tenant_id == tenant,
                            row.subject == owner,
                            tuple_(row.generation_id, row.run_id, row.manifest_sha256).in_(present),
                        )
                        .limit(2001)
                    )
                ).all()
                if len(referenced) > 2000:
                    raise SourceError("size_exceeded")
                for run, identifier in referenced:
                    if (
                        not run
                        or not identifier
                        or identifier in expected_runs
                        and expected_runs[identifier] != run
                    ):
                        raise SourceError("authority_changed")
                    results.add(identifier)
                    expected_runs[identifier] = run
        return await self.result_references(tenant, results, owner=owner, expected_runs=expected_runs)

    async def result_references(self, tenant, identifiers, *, owner=None, expected_runs=None):
        from koinon.assistants.entities import ChatRun, ChatThread, ToolResult

        if len(identifiers) > 2000:
            raise SourceError("size_exceeded")
        if not identifiers:
            return ()
        statement = (
            select(ToolResult.id, ToolResult.run_id)
            .join(ChatRun, ChatRun.id == ToolResult.run_id)
            .join(ChatThread, ChatThread.id == ChatRun.thread_id)
            .where(
                ChatRun.tenant_id == tenant, ChatThread.tenant_id == tenant, ToolResult.id.in_(identifiers)
            )
        )
        if owner is not None:
            statement = statement.where(ChatThread.subject == owner)
        identities = (await self._require_session().execute(statement)).all()
        expected_runs = expected_runs or {}
        if {row[0] for row in identities} != set(identifiers) or any(
            identifier in expected_runs and run != expected_runs[identifier] for identifier, run in identities
        ):
            raise SourceError("access_denied")
        incomplete = await self._require_session().scalar(
            select(ToolResult.id)
            .where(
                ToolResult.id.in_(identifiers),
                ToolResult.kind.in_(("search", "query", "schema", "lineage")),
                ToolResult.payload["source_manifest"]["complete"].as_boolean().is_distinct_from(True),
            )
            .limit(1)
        )
        if incomplete is not None:
            raise SourceError("unavailable")
        shapes = (
            await self._require_session().execute(
                select(
                    ToolResult.kind,
                    self._json_type(ToolResult.payload, "source_manifest", "sources"),
                    self._json_type(ToolResult.payload, "release", "source_refs"),
                ).where(ToolResult.id.in_(identifiers))
            )
        ).all()
        for kind, sources, release in shapes:
            if (
                (kind in ("search", "query", "schema", "lineage") and sources != "array")
                or sources not in (None, "array")
                or release not in (None, "array")
            ):
                raise SourceError("unavailable")
        fields = (
            "id",
            "asset_id",
            "kind",
            "source_version_id",
            "extraction_id",
            "source_part_id",
            "snapshot_id",
            "query_id",
            "knowledge_version_id",
        )
        rows = []
        for path in (("source_manifest", "sources"), ("release", "source_refs")):
            values = self._values(ToolResult.payload, *path)
            rows.extend(
                (
                    await self._require_session().execute(
                        select(*(self._text(values.c.value, name).label(name) for name in fields))
                        .select_from(ToolResult)
                        .join(ChatRun, ChatRun.id == ToolResult.run_id)
                        .join(values, true())
                        .where(ChatRun.tenant_id == tenant, ToolResult.id.in_(identifiers))
                        .limit(501)
                    )
                )
                .mappings()
                .all()
            )
        if len(rows) > 500:
            raise SourceError("size_exceeded")
        if any(
            row["kind"] not in ("document", "dataset", "knowledge_version")
            or not isinstance(row["asset_id"], str)
            or not row["asset_id"]
            or not isinstance(row["id"], str)
            or not row["id"]
            for row in rows
        ):
            raise SourceError("unavailable")
        return tuple(SimpleNamespace(**dict(row)) for row in rows)

    async def reference_context(self, tenant, reference):
        from koinon.knowledge.curated.entities import CuratedCatalogState, CuratedSourceRoot

        session = self._require_session()
        if reference.kind == "knowledge_version":
            state = await session.scalar(
                select(CuratedCatalogState).where(
                    CuratedCatalogState.tenant_id == tenant, CuratedCatalogState.item_id == reference.asset_id
                )
            )
            roots = set(
                await session.scalars(
                    select(CuratedSourceRoot.source_asset_id).where(
                        CuratedSourceRoot.tenant_id == tenant,
                        CuratedSourceRoot.item_id == reference.asset_id,
                        CuratedSourceRoot.native_version_id == reference.knowledge_version_id,
                    )
                )
            )
            if roots and state is None:
                raise SourceError("unavailable")
            return state, roots
        marker = await session.scalar(
            select(SourceImportedAsset.asset_id).where(
                SourceImportedAsset.tenant_id == tenant, SourceImportedAsset.asset_id == reference.asset_id
            )
        )
        if marker is None:
            return None, None
        binding = await session.scalar(
            select(DomainBinding).where(
                DomainBinding.tenant_id == tenant,
                DomainBinding.catalog_id == reference.asset_id,
                DomainBinding.domain == ("canon" if reference.kind == "document" else "structured"),
            )
        )
        if binding is None:
            raise SourceError("unavailable")
        return binding, True

    async def reference_pins(self, tenant, reference, binding, snapshots=()):
        from koinon.integrations.content_sources.read_dtos import LocalSourcePin

        if reference.kind == "document":
            if not reference.source_version_id or not reference.extraction_id:
                raise SourceError("unavailable")
            return (
                LocalSourcePin(
                    reference.asset_id,
                    "canon",
                    binding.native_workspace_id,
                    binding.native_id,
                    reference.source_version_id,
                    reference.extraction_id,
                    reference.source_part_id,
                ),
            )
        if not snapshots:
            raise SourceError("unavailable")
        rows = (
            await self._require_session().execute(
                select(SourceImportedVersion, SourceImportAttempt.receipt_json)
                .join(SourceImportAttempt, SourceImportAttempt.id == SourceImportedVersion.attempt_id)
                .where(
                    SourceImportedVersion.tenant_id == tenant,
                    SourceImportAttempt.tenant_id == tenant,
                    SourceImportedVersion.asset_id == reference.asset_id,
                    SourceImportedVersion.domain == "structured",
                )
                .limit(1001)
            )
        ).all()
        if len(rows) > 1000:
            raise SourceError("size_exceeded")
        covered, pins = set(), []
        for row, receipt in rows:
            matching = set(snapshots) & {
                str(table.get("snapshot_id")) for table in (receipt or {}).get("tables", [])
            }
            if matching:
                covered.update(matching)
                pins.append(
                    LocalSourcePin(
                        row.asset_id,
                        "structured",
                        row.native_workspace_id,
                        row.native_source_id,
                        row.native_version_id,
                    )
                )
        if covered != set(snapshots):
            raise SourceError("unavailable")
        return tuple(pins)

    async def expected_extractions(self, tenant, pins):
        imported = select(SourceImportedAsset.asset_id).where(SourceImportedAsset.tenant_id == tenant)
        rows = list(
            await self._require_session().scalars(
                select(SourceImportedVersion).where(
                    SourceImportedVersion.tenant_id == tenant,
                    SourceImportedVersion.asset_id.in_(imported),
                    SourceImportedVersion.domain == "canon",
                    tuple_(
                        SourceImportedVersion.asset_id,
                        SourceImportedVersion.native_workspace_id,
                        SourceImportedVersion.native_source_id,
                        SourceImportedVersion.native_version_id,
                    ).in_(
                        [
                            (pin.asset_id, pin.native_workspace_id, pin.native_source_id, pin.version_id)
                            for pin in pins
                            if isinstance(pin, LocalSourcePin) and pin.domain == "canon"
                        ]
                    ),
                )
            )
        )
        return {
            (
                row.asset_id,
                row.native_workspace_id,
                row.native_source_id,
                row.native_version_id,
            ): row.extraction_id
            for row in rows
        }

    @staticmethod
    def _entry_ancestors(tenant, identifiers):
        from koinon.catalog.entities import CatalogEntry

        ancestors = (
            select(CatalogEntry.id, CatalogEntry.parent_id, literal(0).label("depth"))
            .where(CatalogEntry.tenant_id == tenant, CatalogEntry.id.in_(identifiers))
            .cte("source_entry_ancestors", recursive=True)
        )
        return ancestors.union_all(
            select(CatalogEntry.id, CatalogEntry.parent_id, ancestors.c.depth + 1)
            .join(ancestors, CatalogEntry.id == ancestors.c.parent_id)
            .where(CatalogEntry.tenant_id == tenant, ancestors.c.depth < 16)
        )

    async def folder_pins(self, tenant, identifiers):
        ancestors = self._entry_ancestors(tenant, identifiers)
        folder = SourceFolderPublication
        latest = (
            select(folder.local_folder_id, func.max(folder.canonical_revision).label("revision"))
            .where(folder.tenant_id == tenant, folder.local_folder_id.in_(select(ancestors.c.id)))
            .group_by(folder.local_folder_id)
            .subquery()
        )
        folder_rows = (
            await self._require_session().execute(
                select(folder.local_folder_id, folder.id, folder.observation_id, folder.canonical_revision)
                .join(
                    latest,
                    (folder.local_folder_id == latest.c.local_folder_id)
                    & (folder.canonical_revision == latest.c.revision),
                )
                .where(folder.tenant_id == tenant)
                .order_by(folder.local_folder_id)
                .limit(1001)
            )
        ).all()
        if len(folder_rows) > 1000:
            raise SourceError("size_exceeded")
        return tuple(LocalFolderSourcePin(*row) for row in folder_rows)

    async def entry_read_state(self, tenant, identifiers):
        """Pin classification and placement without selecting canonical payload columns."""
        from koinon.catalog.entities import CatalogEntry

        if len(identifiers) > 1000:
            raise SourceError("size_exceeded")
        entry = CatalogEntry
        ancestors = self._entry_ancestors(tenant, identifiers)
        rows = tuple(
            (
                await self._require_session().execute(
                    select(
                        entry.id,
                        entry.parent_id,
                        entry.kind,
                        entry.workspace_id,
                        entry.project_id,
                        entry.status,
                        entry.mutation_revision,
                    )
                    .where(entry.tenant_id == tenant, entry.id.in_(select(ancestors.c.id)))
                    .order_by(entry.id)
                    .limit(16001)
                )
            ).all()
        )
        if len(rows) > 16000:
            raise SourceError("size_exceeded")
        by_id = {row.id: row for row in rows}
        for identifier in identifiers:
            seen = set()
            while identifier is not None:
                if identifier not in by_id or identifier in seen or len(seen) >= 16:
                    raise SourceError("access_denied")
                seen.add(identifier)
                identifier = by_id[identifier].parent_id
        return rows

    async def _adopted_attempts(self, tenant, attempt_ids):
        """Recheck database-verified adoption, its effective native publication, and destination drift."""
        if not attempt_ids or self._require_session().get_bind().dialect.name != "postgresql":
            return set()
        evidence, work, run = SourceSyncCompletionEvidence, SourceSyncWork, SourceSyncRun
        obj, attempt, version = SourceObject, SourceImportAttempt, SourceImportedVersion
        status = (
            func.public.koinon_folder_publication_status(
                obj.tenant_id, obj.mapping_id, obj.id, SourceMapping.owner
            )
            .table_valued("remote_version", "published_at", "searchable")
            .lateral()
        )
        return set(
            await self._require_session().scalars(
                select(attempt.id)
                .join(version, version.attempt_id == attempt.id)
                .join(obj, obj.id == attempt.object_id)
                .join(SourceMapping, SourceMapping.id == obj.mapping_id)
                .join(evidence, evidence.attempt_id == attempt.id)
                .join(work, work.id == evidence.publication_adoption_id)
                .join(run, run.id == evidence.run_id)
                .join(SourceSyncState, SourceSyncState.mapping_id == run.mapping_id)
                .join(status, true())
                .where(
                    attempt.tenant_id == tenant,
                    attempt.id.in_(attempt_ids),
                    evidence.tenant_id == obj.tenant_id,
                    evidence.mapping_id == obj.mapping_id,
                    evidence.object_id == obj.id,
                    evidence.generation == obj.generation,
                    evidence.processing_resolution_id == work.processing_resolution_id,
                    evidence.published_native_version_id == version.native_version_id,
                    evidence.published_native_version_id == obj.published_native_version_id,
                    evidence.published_local_revision == obj.published_local_revision,
                    evidence.published_sha256 == obj.published_sha256,
                    evidence.published_sha256 == attempt.sha256,
                    obj.item_id == attempt.remote_item_id,
                    obj.state == "imported",
                    work.remote_version == obj.remote_version,
                    work.status == "imported",
                    run.mapping_revision == obj.mapping_revision,
                    run.policy_id == SourceSyncState.accepted_policy_id,
                    status.c.searchable,
                )
            )
        )

    async def entry_pins(self, tenant, identifiers, *, version_id=None):
        session = self._require_session()
        ancestors = self._entry_ancestors(tenant, identifiers)
        folder_pins = await self.folder_pins(tenant, identifiers)
        markers = list(
            await session.scalars(
                select(SourceImportedAsset)
                .where(
                    SourceImportedAsset.tenant_id == tenant,
                    or_(
                        SourceImportedAsset.asset_id.in_(select(ancestors.c.id)),
                        SourceImportedAsset.source_id.in_(select(ancestors.c.id)),
                    ),
                )
                .limit(1001)
            )
        )
        if len(markers) > 1000:
            raise SourceError("size_exceeded")
        if not markers:
            return folder_pins
        assets = {marker.asset_id for marker in markers}
        same_generation = SourceImportAttempt.generation == SourceObject.generation
        statement = (
            select(SourceImportedVersion, same_generation)
            .join(SourceImportAttempt, SourceImportAttempt.id == SourceImportedVersion.attempt_id)
            .join(SourceObject, SourceObject.id == SourceImportAttempt.object_id)
            .where(
                SourceImportedVersion.tenant_id == tenant,
                SourceImportAttempt.tenant_id == tenant,
                SourceObject.tenant_id == tenant,
                SourceImportedVersion.asset_id.in_(assets),
            )
        )
        if version_id is not None:
            statement = statement.where(SourceImportedVersion.native_version_id == version_id)
        else:
            statement = statement.where(
                or_(
                    same_generation,
                    SourceImportedVersion.native_version_id == SourceObject.published_native_version_id,
                )
            )
        candidates = (await session.execute(statement.limit(1001))).all()
        if len(candidates) > 1000:
            raise SourceError("size_exceeded")
        adopted = (
            await self._adopted_attempts(
                tenant, {row.attempt_id for row, current in candidates if not current}
            )
            if version_id is None
            else set()
        )
        rows = [
            row
            for row, current in candidates
            if version_id is not None or current or row.attempt_id in adopted
        ]
        if {row.asset_id for row in rows} != assets:
            raise SourceError("unavailable")
        return folder_pins + tuple(
            LocalSourcePin(
                row.asset_id,
                cast(Literal["canon", "structured"], row.domain),
                row.native_workspace_id,
                row.native_source_id,
                row.native_version_id,
                row.extraction_id,
            )
            for row in rows
        )

    async def _resolve_folders(self, tenant, pins):
        """Compare retained evidence using identity columns only, before canonical payload reads."""
        from koinon.integrations.content_sources.read_authority import source_authority
        from koinon.integrations.content_sources.sync_checkpoints import event_hash

        if not pins:
            return ()
        session = self._require_session()
        publication, observation, work = SourceFolderPublication, SourceSyncObservation, SourceSyncWork
        pins = tuple(dict.fromkeys(pins))
        if len(pins) > 1000:
            raise SourceError("size_exceeded")
        rows = (
            await session.execute(
                select(
                    publication,
                    observation,
                    work,
                    SourceObject,
                    SourceMapping,
                    PersonalSourceConnection,
                    SourceMappingPolicy,
                    SourceFolderBinding,
                )
                .join(observation, observation.id == publication.observation_id)
                .join(work, work.id == publication.work_id)
                .join(SourceObject, SourceObject.id == publication.object_id)
                .join(SourceMapping, SourceMapping.id == publication.mapping_id)
                .join(PersonalSourceConnection, PersonalSourceConnection.id == SourceMapping.connection_id)
                .join(SourceSyncState, SourceSyncState.mapping_id == SourceMapping.id)
                .join(SourceMappingPolicy, SourceMappingPolicy.id == SourceSyncState.accepted_policy_id)
                .join(
                    SourceFolderBinding,
                    (SourceFolderBinding.tenant_id == publication.tenant_id)
                    & (SourceFolderBinding.mapping_id == publication.mapping_id)
                    & (SourceFolderBinding.local_folder_id == publication.local_folder_id),
                )
                .where(
                    publication.tenant_id == tenant, publication.id.in_([pin.publication_id for pin in pins])
                )
                .limit(1001)
                .execution_options(populate_existing=True)
            )
        ).all()
        await self._require_feed_read(tenant, [(row[4], row[3]) for row in rows])
        indexed = {row[0].id: row for row in rows}
        if len(rows) != len(indexed) or len(rows) > 1000:
            raise SourceError("unavailable")
        folder_ids = tuple(dict.fromkeys(pin.folder_id for pin in pins))
        latest = dict(
            (
                await session.execute(
                    select(publication.local_folder_id, func.max(publication.canonical_revision))
                    .where(publication.tenant_id == tenant, publication.local_folder_id.in_(folder_ids))
                    .group_by(publication.local_folder_id)
                )
            ).all()
        )
        identities = await self.entry_read_state(tenant, folder_ids)
        identity_by_id = {row.id: row for row in identities}
        result = []
        for pin in pins:
            row = indexed.get(pin.publication_id)
            if row is None:
                raise SourceError("unavailable")
            published, observed, pending, obj, mapping, importer, policy, binding = row
            if (
                published.local_folder_id != pin.folder_id
                or published.observation_id != pin.observation_id
                or published.canonical_revision != pin.canonical_revision
            ):
                raise SourceError("unavailable")
            if any(value.tenant_id != tenant for value in row):
                raise SourceError("access_denied")
            authority, digest = source_authority(importer)
            if (
                policy.accepted_at is None
                or policy.accepted_by != mapping.owner
                or policy.owner != mapping.owner
                or policy.mapping_revision != mapping.revision
                or policy.authority_sha256 != digest
                or not isinstance(policy.policy_json, dict)
                or policy.policy_json.get("authority") != authority
            ):
                raise SourceError("authority_changed")
            event = observed.event_json
            if not isinstance(event, dict):
                raise SourceError("unavailable")
            prior = event.get("item", {})
            ancestry = event.get("ancestry", [])
            if (
                not isinstance(prior, dict)
                or prior.get("kind") != "folder"
                or not isinstance(ancestry, list)
                or not ancestry
                or any(not isinstance(value, str) or not value for value in ancestry)
                or not isinstance(prior.get("parents"), list)
                or len(prior["parents"]) != 1
                or prior["parents"][0] != ancestry[-1]
                or observed.event_sha256 != event_hash(event)
                or pending.event_sha256 != observed.event_sha256
                or observed.remote_version is None
                or prior.get("version") != observed.remote_version
                or prior.get("item_id") != obj.item_id
                or prior.get("scope")
                != {
                    "drive_id": mapping.drive_id,
                    "account": {
                        "provider": mapping.provider,
                        "subject": mapping.external_subject,
                        "tenant_id": mapping.external_tenant,
                    },
                }
            ):
                raise SourceError("unavailable")
            if (
                mapping.status not in {"active", "paused"}
                or importer.status != "connected"
                or importer.owner != mapping.owner
                or (
                    importer.provider,
                    importer.external_subject,
                    importer.external_tenant,
                    importer.issuer,
                    importer.config_fingerprint,
                )
                != (
                    mapping.provider,
                    mapping.external_subject,
                    mapping.external_tenant,
                    mapping.issuer,
                    mapping.config_fingerprint,
                )
                or obj.mapping_revision != mapping.revision
                or obj.mapping_id != mapping.id
                or obj.state not in {"imported", "pending", "failed"}
                or obj.remote_kind != "folder"
                or obj.remote_name != prior.get("name")
                or obj.remote_parent_id != prior["parents"][0]
                or obj.remote_ancestry_json != ancestry
                or obj.generation != observed.generation
                or obj.remote_version != observed.remote_version
                or pending.generation != observed.generation
                or pending.remote_version != observed.remote_version
                or obj.published_native_version_id is not None
                or obj.published_local_revision != str(pin.canonical_revision)
                or obj.published_sha256 != published.canonical_sha256
                or binding.remote_folder_id != obj.item_id
                or binding.local_parent_id != published.local_parent_id
                or binding.remote_parent_id != prior["parents"][0]
                or binding.ancestry_json != ancestry
            ):
                raise SourceError("version_changed")
            if latest.get(pin.folder_id) != pin.canonical_revision:
                raise SourceError("version_changed")
            current = identity_by_id.get(pin.folder_id)
            if (
                current is None
                or current.kind not in {"folder", "collection", "corpus"}
                or current.parent_id != published.local_parent_id
                or current.mutation_revision != pin.canonical_revision
                or current.workspace_id != mapping.workspace_id
                or current.project_id != mapping.project_id
            ):
                raise SourceError("version_changed")
            try:
                target = RemoteFolderReadTarget(
                    cast(Provider, mapping.provider),
                    mapping.drive_id,
                    obj.item_id,
                    observed.remote_version,
                    mapping.external_tenant,
                    name=prior["name"],
                    parents=tuple(prior["parents"]),
                    mime_type=prior["mime_type"],
                    size_bytes=prior.get("size_bytes"),
                    ancestry=tuple(ancestry),
                    root_ancestry=tuple(policy.root_ancestry_json),
                )
            except (KeyError, TypeError, ValueError) as error:
                raise SourceError("unavailable") from error
            result.append(
                ResolvedFolderSourceOrigin(
                    pin,
                    mapping.id,
                    mapping.revision,
                    obj.id,
                    obj.generation,
                    target,
                    mapping.config_fingerprint,
                    policy.id,
                    policy.authority_sha256,
                    binding.revision,
                    identities,
                )
            )
        return tuple(result)

    async def resolve(self, tenant, pins):
        session = self._require_session()
        folder_pins = tuple(pin for pin in pins if isinstance(pin, LocalFolderSourcePin))
        pins = tuple(pin for pin in pins if isinstance(pin, LocalSourcePin))
        # A direct folder or native reference cannot omit its managed ancestors.
        identifiers = tuple(pin.folder_id for pin in folder_pins) + tuple(pin.asset_id for pin in pins)
        inherited = await self.folder_pins(tenant, identifiers) if identifiers else ()
        folder_origins = await self._resolve_folders(tenant, folder_pins + inherited)
        if not pins:
            return folder_origins
        identifiers = {pin.asset_id for pin in pins}
        bindings = list(
            await session.scalars(
                select(DomainBinding).where(
                    DomainBinding.tenant_id == tenant, DomainBinding.catalog_id.in_(identifiers)
                )
            )
        )
        bound = {(row.catalog_id, row.domain): row for row in bindings}
        markers = {
            row.asset_id: row
            for row in await session.scalars(
                select(SourceImportedAsset).where(
                    SourceImportedAsset.tenant_id == tenant, SourceImportedAsset.asset_id.in_(identifiers)
                )
            )
        }
        for pin in pins:
            binding = bound.get((pin.asset_id, pin.domain))
            if (
                binding is None
                or binding.native_workspace_id != pin.native_workspace_id
                or (pin.domain == "canon" and binding.native_id != pin.native_source_id)
            ):
                raise SourceError("access_denied")
        imported = tuple(pin for pin in pins if pin.asset_id in markers)
        if not imported:
            return folder_origins
        version = SourceImportedVersion
        rows = (
            await session.execute(
                select(
                    version,
                    SourceImportAttempt,
                    SourceMapping,
                    SourceObject,
                    PersonalSourceConnection,
                )
                .join(SourceImportAttempt, SourceImportAttempt.id == version.attempt_id)
                .join(SourceMapping, SourceMapping.id == SourceImportAttempt.mapping_id)
                .join(SourceObject, SourceObject.id == SourceImportAttempt.object_id)
                .join(PersonalSourceConnection, PersonalSourceConnection.id == SourceMapping.connection_id)
                .where(
                    version.tenant_id == tenant,
                    SourceImportAttempt.tenant_id == tenant,
                    SourceMapping.tenant_id == tenant,
                    SourceObject.tenant_id == tenant,
                    PersonalSourceConnection.tenant_id == tenant,
                    tuple_(
                        version.asset_id,
                        version.domain,
                        version.native_workspace_id,
                        version.native_source_id,
                        version.native_version_id,
                    ).in_(
                        [
                            (
                                pin.asset_id,
                                pin.domain,
                                pin.native_workspace_id,
                                pin.native_source_id,
                                pin.version_id,
                            )
                            for pin in imported
                        ]
                    ),
                )
            )
        ).all()
        await self._require_feed_read(tenant, [(mapping, obj) for _, _, mapping, obj, _ in rows])
        versions = {}
        adopted_attempts = await self._adopted_attempts(
            tenant,
            {
                attempt.id
                for receipt, attempt, mapping, obj, _ in rows
                if (obj.generation != attempt.generation or mapping.revision != attempt.mapping_revision)
                and obj.state == "imported"
                and obj.published_native_version_id == receipt.native_version_id
            },
        )
        for receipt, attempt, mapping, obj, importer in rows:
            key = (
                receipt.asset_id,
                receipt.domain,
                receipt.native_workspace_id,
                receipt.native_source_id,
                receipt.native_version_id,
            )
            if key in versions:
                raise SourceError("unavailable")
            versions[key] = (receipt, attempt, mapping, obj, importer)
        result = []
        policies = {}
        for policy, state in (
            await session.execute(
                select(SourceMappingPolicy, SourceSyncState)
                .join(SourceSyncState, SourceSyncState.accepted_policy_id == SourceMappingPolicy.id)
                .where(
                    SourceMappingPolicy.tenant_id == tenant,
                    SourceSyncState.tenant_id == tenant,
                    SourceSyncState.mapping_id.in_({value[2].id for value in versions.values()}),
                )
            )
        ).all():
            policies[state.mapping_id] = policy
        for pin in imported:
            value = versions.get(
                (pin.asset_id, pin.domain, pin.native_workspace_id, pin.native_source_id, pin.version_id)
            )
            if value is None:
                raise SourceError("unavailable")
            receipt, attempt, mapping, obj, importer = value
            adopted = attempt.id in adopted_attempts
            from koinon.integrations.content_sources.read_authority import source_authority

            authority, authority_digest = source_authority(importer)
            policy = policies.get(mapping.id)
            if (
                policy is None
                or policy.accepted_at is None
                or policy.accepted_by != mapping.owner
                or policy.mapping_revision != mapping.revision
                or policy.owner != mapping.owner
                or policy.authority_sha256 != authority_digest
                or policy.policy_json.get("authority") != authority
            ):
                raise SourceError("authority_changed")
            marker = markers[pin.asset_id]
            if not adopted and (
                obj.generation != attempt.generation or obj.remote_version != attempt.remote_version
            ):
                raise SourceError("version_changed")
            if (
                receipt.extraction_id != pin.extraction_id
                or receipt.native_asset_id != bound[(pin.asset_id, pin.domain)].native_id
                or receipt.source_id != marker.source_id
                or attempt.source_id != marker.source_id
                or attempt.asset_id != pin.asset_id
                or attempt.committed_at is None
                or not attempt.receipt_json
                or mapping.status not in {"active", "paused"}
                or importer.status != "connected"
                or importer.owner != mapping.owner
                or (
                    importer.provider,
                    importer.external_subject,
                    importer.external_tenant,
                    importer.issuer,
                    importer.config_fingerprint,
                )
                != (
                    mapping.provider,
                    mapping.external_subject,
                    mapping.external_tenant,
                    mapping.issuer,
                    mapping.config_fingerprint,
                )
                or (not adopted and mapping.revision != attempt.mapping_revision)
                or obj.mapping_id != mapping.id
                or obj.mapping_revision != mapping.revision
                or obj.state not in {"imported", "pending", "failed"}
                or (mapping.provider, mapping.external_tenant, mapping.drive_id)
                != (attempt.provider, attempt.external_tenant, attempt.drive_id)
            ):
                raise SourceError("unavailable")
            result.append(
                ResolvedSourceOrigin(
                    pin,
                    attempt.id,
                    mapping.id,
                    mapping.revision,
                    obj.id,
                    obj.generation,
                    RemoteReadTarget(
                        cast(Provider, attempt.provider),
                        attempt.drive_id,
                        attempt.remote_item_id,
                        obj.remote_version if adopted else attempt.remote_version,
                        attempt.external_tenant,
                    ),
                    mapping.config_fingerprint,
                    policy.id,
                    policy.authority_sha256,
                )
            )
        return folder_origins + tuple(result)

    async def _require_feed_read(self, tenant, rows):
        from koinon.integrations.content_sources.sync_intake import feed_blocks

        groups = {}
        for mapping, obj in rows:
            if mapping.schema_version == 2:
                groups.setdefault(mapping.id, []).append(obj)
        for mapping_id, objects in groups.items():
            if await feed_blocks(self._require_session(), tenant, mapping_id, objects, reading=True):
                raise SourceError("unavailable")

    async def lock_origins(self, tenant, origins, connections):
        from koinon.catalog.entities import CatalogEntry

        session = self._require_session()
        mapping_ids = {origin.mapping_id for origin in origins}
        importer_ids = select(SourceMapping.connection_id).where(
            SourceMapping.tenant_id == tenant, SourceMapping.id.in_(mapping_ids)
        )
        await session.execute(
            select(PersonalSourceConnection.id)
            .where(
                PersonalSourceConnection.tenant_id == tenant,
                or_(
                    PersonalSourceConnection.id.in_([row[0] for row in connections]),
                    PersonalSourceConnection.id.in_(importer_ids),
                ),
            )
            .order_by(PersonalSourceConnection.id)
            .with_for_update()
        )
        for entity, identifiers in (
            (SourceMapping, mapping_ids),
            (SourceObject, {origin.object_id for origin in origins}),
            (
                SourceImportAttempt,
                {origin.attempt_id for origin in origins if isinstance(origin, ResolvedSourceOrigin)},
            ),
        ):
            await session.execute(
                select(entity.id)
                .where(
                    entity.tenant_id == tenant,
                    entity.id.in_(identifiers),
                )
                .order_by(entity.id)
                .with_for_update()
            )
            if entity is SourceMapping and mapping_ids:
                await session.execute(
                    select(SourceSyncState.mapping_id)
                    .where(SourceSyncState.tenant_id == tenant, SourceSyncState.mapping_id.in_(mapping_ids))
                    .order_by(SourceSyncState.mapping_id)
                    .with_for_update()
                )
        folders = tuple(origin for origin in origins if isinstance(origin, ResolvedFolderSourceOrigin))
        if folders:
            await session.execute(
                select(CatalogEntry.id)
                .where(
                    CatalogEntry.tenant_id == tenant,
                    CatalogEntry.id.in_({row.id for origin in folders for row in origin.ancestry}),
                )
                .order_by(CatalogEntry.id)
                .with_for_update()
            )
            await session.execute(
                select(SourceFolderBinding.local_folder_id)
                .where(
                    SourceFolderBinding.tenant_id == tenant,
                    SourceFolderBinding.local_folder_id.in_({origin.pin.folder_id for origin in folders}),
                )
                .order_by(SourceFolderBinding.mapping_id, SourceFolderBinding.remote_folder_id)
                .with_for_update()
            )

    async def check_connections(self, actor, tenant, revisions):
        if not revisions:
            return ()
        rows = list(
            await self._require_session().scalars(
                select(PersonalSourceConnection)
                .where(
                    PersonalSourceConnection.tenant_id == tenant,
                    PersonalSourceConnection.owner == actor,
                    PersonalSourceConnection.id.in_(revisions),
                )
                .order_by(PersonalSourceConnection.id)
                .execution_options(populate_existing=True)
            )
        )
        if len(rows) != len(revisions) or any(
            row.status != "connected"
            or row.revision != revisions[row.id]
            or row.refresh_operation is not None
            for row in rows
        ):
            raise SourceError("authority_changed")
        return tuple(
            (
                row.id,
                row.revision,
                row.provider,
                row.config_fingerprint,
                row.external_subject,
                row.external_tenant,
                row.issuer,
                tuple(row.scopes),
            )
            for row in rows
        )


def document_catalog_owners(lineage, imports, native_workspace, native_source):
    """Classify only complete, exact native/primary publication identity agreements."""
    if not lineage or len(lineage) > 1000 or len(imports) > 1000:
        raise SourceError("unavailable")
    by_attempt = {row[0]: row for row in imports}
    if len(by_attempt) != len(imports):
        raise SourceError("unavailable")
    imported_sources = {row[1] for row in imports}
    seen, owners = set(), set()
    for version, source, attempt, digest in lineage:
        if attempt is None:
            if source in imported_sources or digest is not None:
                raise SourceError("unavailable")
            owners.add(source)
            continue
        record = by_attempt.get(attempt)
        if (
            record is None
            or record[1] != source
            or tuple(record[3:6]) != (native_workspace, native_source, version)
            or record[6] != digest
            or not record[7]
        ):
            raise SourceError("unavailable")
        seen.add(attempt)
        owners.add(record[2])
    if seen != set(by_attempt):
        raise SourceError("unavailable")
    return tuple(sorted(owners))
