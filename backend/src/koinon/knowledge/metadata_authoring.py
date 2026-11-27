# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Resolve private authoring inputs without loading their protected metadata text."""

from types import SimpleNamespace
from uuid import UUID

from pyfly.data.transaction import infrastructure_unit
from sqlalchemy import text

from koinon.catalog.errors import AccessDenied
from koinon.knowledge.adapters import native_scope


class StructuredMetadataInputs:
    def __init__(self, datasources, tenant: str, workspace: str, actor: str):
        self.datasources = datasources
        self.tenant, self.workspace, self.actor = tenant, UUID(workspace), actor
        self._binding_identities = ()

    async def _owner(self, knowledge, catalog_workspace, dataset):
        owners = await knowledge.bindings.find_all(
            tenant_id=self.tenant,
            domain="structured",
            entity_kind="dataset",
            native_id=str(dataset),
            native_workspace_id=str(self.workspace),
        )
        if len(owners) != 1 or owners[0].workspace_id != catalog_workspace:
            raise AccessDenied(
                "Dataset ownership is unavailable or ambiguous", code="GLOSSARY_REFERENCE_UNAVAILABLE"
            )
        chain = await knowledge._chain(self.actor, self.tenant, owners[0].catalog_id, identities_only=True)
        if chain[0].kind != "dataset" or chain[-1].id != catalog_workspace:
            raise AccessDenied(
                "Dataset ownership disagrees with its catalog scope", code="LEGACY_SCOPE_DENIED"
            )
        return owners[0]

    async def _read(self, sql, **parameters):
        with native_scope("structured", self.tenant, str(self.workspace), self.actor):
            async with infrastructure_unit(self.datasources.get("structured"), read_only=True) as session:
                result = await session.execute(
                    text(sql),
                    {
                        "tenant": self.tenant,
                        "workspace": self.workspace,
                        **parameters,
                    },
                )
                return [dict(row) for row in result.mappings()]

    async def glossary(self, columns, metrics, *, previous=None):
        """Resolve exact column identities and full immutable ancestry, never infer locality."""
        from flyquery.core.services.metadata_provenance import (
            MetadataManifest,
            MetadataProvenanceInvalid,
            TableSnapshot,
        )

        if len(columns) > 64 or len(metrics) > 64:
            raise AccessDenied("Glossary input limit exceeded", code="GLOSSARY_REFERENCE_UNAVAILABLE")
        pins, parents = [], []
        for reference in dict.fromkeys(columns):
            rows = await self._read(
                """
                SELECT s.dataset_id,s.table_id,s.id AS snapshot_id
                FROM flyquery_schema_objects o
                JOIN flyquery_tables t ON t.id=o.table_id AND t.tenant_id=o.tenant_id
                  AND t.workspace_id=o.workspace_id AND t.current_snapshot_id=o.snapshot_id
                JOIN flyquery_schema_snapshots s ON s.id=o.snapshot_id AND s.table_id=t.id
                  AND s.dataset_id=t.dataset_id AND s.tenant_id=t.tenant_id AND s.workspace_id=t.workspace_id
                JOIN flyquery_datasets d ON d.id=t.dataset_id AND d.tenant_id=t.tenant_id
                  AND d.workspace_id=t.workspace_id
                WHERE o.tenant_id=:tenant AND o.workspace_id=:workspace
                  AND (o.id::text=:reference OR o.qualified_name=:reference)
                  AND o.kind='COLUMN' AND o.is_active AND t.is_active
                  AND s.status='READY' AND d.status='ACTIVE'
                LIMIT 2
            """,
                reference=reference,
            )
            if len(rows) != 1:
                raise AccessDenied(
                    "Column identity is unavailable or ambiguous", code="GLOSSARY_REFERENCE_UNAVAILABLE"
                )
            pins.append(TableSnapshot(**rows[0]))
        for reference in dict.fromkeys(metrics):
            rows = await self._read(
                """
                SELECT p.id,p.manifest_json
                FROM flyquery_semantic_metrics m
                JOIN flyquery_datasets d ON d.id=m.dataset_id AND d.tenant_id=m.tenant_id
                  AND d.workspace_id=m.workspace_id
                JOIN flyquery_metadata_provenance p ON p.id=m.source_provenance_id
                  AND p.tenant_id=m.tenant_id AND p.workspace_id=m.workspace_id
                  AND p.entity_kind='metric' AND p.entity_id=m.id AND p.semantic_version=m.current_version
                WHERE m.tenant_id=:tenant AND m.workspace_id=:workspace
                  AND (m.id::text=:reference OR m.name=:reference)
                  AND m.status<>'RETIRED' AND d.status='ACTIVE'
                  AND p.payload_sha256=public.koinon_json_sha256(
                      public.koinon_metadata_payload('metric',to_jsonb(m)))
                LIMIT 2
            """,
                reference=reference,
            )
            if len(rows) != 1:
                raise AccessDenied(
                    "Metric provenance is unavailable or ambiguous", code="GLOSSARY_REFERENCE_UNAVAILABLE"
                )
            parents.append((rows[0]["id"], rows[0]["manifest_json"]))
        if previous is not None:
            rows = await self._read(
                """
                SELECT id,manifest_json FROM flyquery_metadata_provenance
                WHERE id=:previous AND tenant_id=:tenant AND workspace_id=:workspace
            """,
                previous=UUID(str(previous)),
            )
            if len(rows) != 1:
                raise AccessDenied(
                    "Previous provenance is unavailable", code="GLOSSARY_REFERENCE_UNAVAILABLE"
                )
            parents.append((rows[0]["id"], rows[0]["manifest_json"]))
        try:
            return MetadataManifest.combine(
                pins, ((identifier, MetadataManifest.parse(manifest)) for identifier, manifest in parents)
            )
        except MetadataProvenanceInvalid as error:
            raise AccessDenied(
                "Complete input provenance is unavailable", code="GLOSSARY_REFERENCE_UNAVAILABLE"
            ) from error

    async def _ancestor_datasets(self, manifest):
        """Recover semantic owners from immutable receipts, including inputs without tables."""
        if not manifest.provenance_ids:
            return set()
        rows = await self._read(
            """
            SELECT p.id,p.entity_kind,d.id AS dataset_id
            FROM flyquery_metadata_provenance p
            LEFT JOIN flyquery_datasets d ON d.id::text=p.payload_json->>'dataset_id'
              AND d.tenant_id=p.tenant_id AND d.workspace_id=p.workspace_id AND d.status='ACTIVE'
            WHERE p.tenant_id=:tenant AND p.workspace_id=:workspace
              AND p.id=ANY(CAST(:ancestors AS uuid[]))
              AND p.payload_sha256=public.koinon_json_sha256(p.payload_json)
              AND p.manifest_sha256=public.koinon_json_sha256(p.manifest_json)
            """,
            ancestors=list(manifest.provenance_ids),
        )
        if {row["id"] for row in rows} != set(manifest.provenance_ids):
            raise AccessDenied("Input provenance is unavailable", code="GLOSSARY_REFERENCE_UNAVAILABLE")
        datasets = set()
        for row in rows:
            if row["entity_kind"] in {"metric", "dimension"}:
                if row["dataset_id"] is None:
                    raise AccessDenied(
                        "Input dataset is unavailable", code="GLOSSARY_REFERENCE_UNAVAILABLE"
                    )
                datasets.add(row["dataset_id"])
        return datasets

    async def authorize(self, manifest, knowledge, catalog_workspace, operation):
        """Authorize immutable inputs and their current owners before loading protected text."""
        references = []
        bindings = {}
        for dataset in sorted(await self._ancestor_datasets(manifest)):
            bindings[dataset] = await self._owner(knowledge, catalog_workspace, dataset)
        for pin in manifest.tables:
            if pin.dataset_id not in bindings:
                bindings[pin.dataset_id] = await self._owner(knowledge, catalog_workspace, pin.dataset_id)
            references.append(
                SimpleNamespace(
                    id=str(pin.snapshot_id),
                    asset_id=bindings[pin.dataset_id].catalog_id,
                    kind="dataset",
                    snapshot_id=str(pin.snapshot_id),
                    source_version_id=None,
                    extraction_id=None,
                    query_id=None,
                    knowledge_version_id=None,
                )
            )
        if references:
            await operation.reader.sources(self.actor, self.tenant, tuple(references), operation=operation)
        pinned_datasets = {pin.dataset_id for pin in manifest.tables}
        owner_assets = tuple(
            owner.catalog_id for dataset, owner in bindings.items() if dataset not in pinned_datasets
        )
        if owner_assets:
            await operation.reader.entries(self.actor, self.tenant, owner_assets, operation=operation)
        self._binding_identities = tuple(
            (dataset, owner.id, owner.catalog_id) for dataset, owner in sorted(bindings.items())
        )

    async def confirm_bindings(self, knowledge, catalog_workspace):
        """Repeat exact primary ownership checks inside the existing tenant-locked source fence."""
        for dataset, identifier, asset in self._binding_identities:
            current = await self._owner(knowledge, catalog_workspace, dataset)
            if (current.id, current.catalog_id) != (identifier, asset):
                raise AccessDenied("Dataset ownership changed before publication", code="LEGACY_SCOPE_DENIED")
