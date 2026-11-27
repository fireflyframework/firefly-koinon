# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Private glossary publication context and immutable native identity checks."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text

from flyquery.core.services.glossary.errors import GlossaryRevisionConflict
from flyquery.core.services.metadata_provenance import (
    MetadataAuthoring,
    MetadataOperationConflict,
    issue_metadata,
    load_metadata_result,
    lock_metadata_operation,
    lookup_metadata_operation,
)


@dataclass(frozen=True, slots=True)
class GlossaryWriteScope:
    tenant: str
    workspace: str
    actor: str
    receipt: UUID | None
    descriptor: MetadataAuthoring


def authoring_options(request):
    scope = getattr(request.state, "verified_glossary_write", None)
    return {"authoring": scope} if scope is not None else {}


async def authored_term(session, tenant, workspace, identifier):
    """Project scope, revision and immutable input identities, never protected glossary text."""
    result = await session.execute(
        text("""
            SELECT t.updated_at,p.id AS source_provenance_id,p.manifest_json,p.payload_sha256
            FROM flyquery_glossary_terms t
            JOIN flyquery_workspaces w ON w.id=t.workspace_id AND w.tenant_id=t.tenant_id AND w.status='ACTIVE'
            JOIN flyquery_metadata_provenance p ON p.id=t.source_provenance_id
            WHERE t.id=:id AND t.tenant_id=:tenant AND t.workspace_id=:workspace
              AND (p.tenant_id,p.workspace_id,p.entity_kind,p.entity_id)
                =(t.tenant_id,t.workspace_id,'glossary',t.id)
              AND p.payload_sha256=public.koinon_json_sha256(
                    public.koinon_metadata_payload('glossary',to_jsonb(t)))
        """),
        {"id": identifier, "tenant": tenant, "workspace": workspace},
    )
    return result.mappings().one_or_none()


async def committed_term(session, scope):
    """After source admission, serialize publishers and recover the original committed effect."""
    descriptor = scope.descriptor
    await lock_metadata_operation(session, descriptor)
    try:
        existing = await lookup_metadata_operation(
            session,
            descriptor.tenant,
            descriptor.workspace,
            descriptor.actor,
            descriptor.producer,
            descriptor.operation,
            [member.command() for member in descriptor.members],
        )
    except MetadataOperationConflict as error:
        raise GlossaryRevisionConflict() from error
    if existing is None:
        return None
    if existing.request_document() != descriptor.request_document():
        raise GlossaryRevisionConflict()
    try:
        recorded = await load_metadata_result(session, descriptor, 0)
    except MetadataOperationConflict as error:
        raise GlossaryRevisionConflict() from error
    if recorded is not None:
        return recorded
    result = await session.execute(
        text("""
        SELECT t.id,t.tenant_id,t.workspace_id,t.term,t.definition,t.synonyms_json,t.tags_json,
          t.related_columns_json,t.related_metrics_json,t.created_at,t.updated_at
        FROM flyquery_glossary_terms t JOIN flyquery_metadata_provenance p ON p.id=t.source_provenance_id
        JOIN flyquery_workspaces w ON w.id=t.workspace_id AND w.tenant_id=t.tenant_id AND w.status='ACTIVE'
        WHERE t.id=:entity AND t.tenant_id=:tenant AND t.workspace_id=:workspace
          AND t.source_provenance_id=:receipt
          AND p.payload_sha256=public.koinon_json_sha256(public.koinon_metadata_payload('glossary',to_jsonb(t)))
    """),
        {
            "entity": descriptor.entity_id(0),
            "tenant": descriptor.tenant,
            "workspace": descriptor.workspace,
            "receipt": descriptor.provenance_id(0),
        },
    )
    row = result.mappings().one_or_none()
    if row is None:
        raise GlossaryRevisionConflict()
    return dict(row)


async def issue_receipt(session, identifier, scope, fields):
    if identifier != scope.descriptor.entity_id(0):
        raise GlossaryRevisionConflict()
    try:
        return await issue_metadata(session, scope.descriptor, 0, fields)
    except MetadataOperationConflict as error:
        raise GlossaryRevisionConflict() from error
