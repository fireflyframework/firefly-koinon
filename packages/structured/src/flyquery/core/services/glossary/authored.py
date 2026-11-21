# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Immutable, source-free provenance for explicitly admitted workspace glossary writes."""

import json
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import text

from flyquery.core.services.glossary.errors import GlossaryRevisionConflict


@dataclass(frozen=True, slots=True)
class GlossaryWriteScope:
    tenant: str
    workspace: str
    actor: str
    receipt: UUID | None


def authoring_options(request):
    scope = getattr(request.state, "verified_glossary_write", None)
    return {"authoring": scope} if scope is not None else {}


def manifest(root=None):
    return {
        "schema": "koinon.structured-metadata-provenance.v1",
        "complete": True,
        "tables": [],
        "query_ids": [],
        "provenance_ids": [str(root)] if root else [],
    }


async def authored_term(session, tenant, workspace, identifier):
    """Read only identity and revision for terms with a complete, workspace-only origin."""
    result = await session.execute(
        text("""
            SELECT t.updated_at, p.id AS source_provenance_id, root.id AS origin
            FROM flyquery_glossary_terms t
            JOIN flyquery_workspaces w ON w.id=t.workspace_id AND w.tenant_id=t.tenant_id AND w.status='ACTIVE'
            JOIN flyquery_metadata_provenance p ON p.id=t.source_provenance_id
            JOIN flyquery_metadata_provenance root ON root.id=
                CASE WHEN p.manifest_json->'provenance_ids'='[]'::jsonb THEN p.id
                     ELSE (p.manifest_json->'provenance_ids'->>0)::uuid END
            WHERE t.id=:id AND t.tenant_id=:tenant AND t.workspace_id=:workspace
              AND (p.tenant_id,p.workspace_id,p.entity_kind,p.entity_id,p.producer_kind)
                =(t.tenant_id,t.workspace_id,'glossary',t.id,'manual')
              AND (root.tenant_id,root.workspace_id,root.entity_kind,root.entity_id,root.producer_kind)
                =(t.tenant_id,t.workspace_id,'glossary',t.id,'manual')
              AND root.manifest_json=CAST(:empty AS jsonb)
              AND (p.id=root.id OR p.manifest_json=jsonb_set(CAST(:empty AS jsonb),'{provenance_ids}',
                                                              jsonb_build_array(root.id::text)))
              AND root.payload_json->'related_columns_json'='[]'::jsonb
              AND root.payload_json->'related_metrics_json'='[]'::jsonb
              AND t.related_columns_json='[]'::jsonb AND t.related_metrics_json='[]'::jsonb
              AND p.payload_json=public.koinon_metadata_payload('glossary',to_jsonb(t))
        """),
        {"id": identifier, "tenant": tenant, "workspace": workspace, "empty": json.dumps(manifest())},
    )
    return result.mappings().one_or_none()


async def issue_receipt(session, identifier, scope, fields, *, root=None):
    receipt = uuid4()
    result = await session.execute(
        text("""
            WITH input AS (
                SELECT t.id,t.tenant_id,t.workspace_id,
                       public.koinon_metadata_payload('glossary',to_jsonb(t) || CAST(:patch AS jsonb)) AS payload,
                       CAST(:manifest AS jsonb) AS manifest
                FROM flyquery_glossary_terms t
                JOIN flyquery_workspaces w ON w.id=t.workspace_id AND w.tenant_id=t.tenant_id AND w.status='ACTIVE'
                WHERE t.id=:id AND t.tenant_id=:tenant AND t.workspace_id=:workspace
                  AND t.source_provenance_id IS NOT DISTINCT FROM CAST(:previous AS uuid)
            )
            INSERT INTO flyquery_metadata_provenance
              (id,tenant_id,workspace_id,entity_kind,entity_id,payload_json,payload_sha256,
               manifest_json,manifest_sha256,created_by,producer_kind,producer_operation_id,
               producer_ordinal,producer_size,request_sha256)
            SELECT :receipt,tenant_id,workspace_id,'glossary',id,payload,public.koinon_json_sha256(payload),
                   manifest,public.koinon_json_sha256(manifest),:actor,'manual',:receipt,0,1,
                   public.koinon_json_sha256(jsonb_build_object('operation','workspace-glossary',
                       'actor',CAST(:actor AS text),'previous',CAST(:previous AS uuid),'payload',payload,
                       'manifest',manifest))
            FROM input RETURNING id
        """),
        {
            "receipt": receipt,
            "id": identifier,
            "tenant": scope.tenant,
            "workspace": UUID(scope.workspace),
            "actor": scope.actor,
            "previous": scope.receipt,
            "patch": json.dumps(fields),
            "manifest": json.dumps(manifest(root)),
        },
    )
    if result.scalar_one_or_none() is None:
        raise GlossaryRevisionConflict()
    return receipt
