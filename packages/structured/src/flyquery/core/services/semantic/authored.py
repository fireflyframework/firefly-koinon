# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Atomic semantic publication after exact-source admission by the product adapter."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from pyfly.data.transaction import infrastructure_unit
from sqlalchemy import text

from flyquery.core.services.metadata_provenance import (
    MetadataAuthoring,
    MetadataManifest,
    MetadataOperationConflict,
    issue_metadata,
    load_metadata_result,
    lock_metadata_operation,
    lookup_metadata_operation,
    record_metadata_result,
)

TABLES = {"metric": "flyquery_semantic_metrics", "dimension": "flyquery_semantic_dimensions"}
COMMON = "id,tenant_id,workspace_id,dataset_id,name,label,description,definition_yaml,compiled_sql_template,status,current_version,metadata_json,created_at,updated_at"


@dataclass(frozen=True, slots=True)
class SemanticWriteScope:
    descriptor: MetadataAuthoring
    fields: dict | None = None
    parent_heads: tuple[tuple[str, UUID, UUID], ...] = ()

    def __post_init__(self):
        if self.descriptor.size != 1 or self.descriptor.members[0].kind not in TABLES:
            raise MetadataOperationConflict("Expected one semantic command")


def authoring_options(request):
    scope = getattr(request.state, "verified_semantic_write", None)
    return {"authoring": scope} if scope is not None else {}


async def semantic_identity(session, tenant, workspace, kind, identifier):
    """Project only revision and immutable provenance, never semantic protected fields."""
    result = await session.execute(
        text(f"""
        SELECT t.id,t.dataset_id,t.updated_at,t.current_version,p.id AS source_provenance_id,p.manifest_json
        FROM {TABLES[kind]} t JOIN flyquery_metadata_provenance p ON p.id=t.source_provenance_id
        JOIN flyquery_datasets d ON d.id=t.dataset_id AND d.tenant_id=t.tenant_id
          AND d.workspace_id=t.workspace_id AND d.status='ACTIVE'
        WHERE t.id=:id AND t.tenant_id=:tenant AND t.workspace_id=:workspace
          AND (p.tenant_id,p.workspace_id,p.entity_kind,p.entity_id,p.semantic_version)
            =(t.tenant_id,t.workspace_id,:kind,t.id,t.current_version)
          AND p.payload_sha256=public.koinon_json_sha256(public.koinon_metadata_payload(:kind,to_jsonb(t)))
    """),
        dict(id=identifier, tenant=tenant, workspace=workspace, kind=kind),
    )
    return result.mappings().one_or_none()


async def _lock_publication_inputs(session, scope, target_kind, parameters):
    """Lock the target and its current parent heads in the same order for every publisher."""
    for kind, table in sorted(TABLES.items()):
        expected = {
            entity: receipt for parent_kind, entity, receipt in scope.parent_heads if parent_kind == kind
        }
        ids = set(expected)
        if kind == target_kind:
            ids.add(parameters["id"])
        if not ids:
            continue
        result = await session.execute(
            text(f"""
            SELECT t.id,t.source_provenance_id,t.status,
              p.payload_sha256=public.koinon_json_sha256(public.koinon_metadata_payload(:kind,to_jsonb(t))) AS intact
            FROM {table} t
            LEFT JOIN flyquery_metadata_provenance p ON p.id=t.source_provenance_id
              AND (p.tenant_id,p.workspace_id,p.entity_kind,p.entity_id,p.semantic_version)
                =(t.tenant_id,t.workspace_id,:kind,t.id,t.current_version)
            WHERE t.tenant_id=:tenant AND t.workspace_id=:workspace AND t.id=ANY(:ids)
            ORDER BY t.id FOR UPDATE OF t
            """),
            {**parameters, "kind": kind, "ids": sorted(ids)},
        )
        actual = {
            row.id: row.source_provenance_id
            for row in result
            if row.id in expected and row.status == "PUBLISHED" and row.intact
        }
        if actual != expected:
            raise MetadataOperationConflict("A semantic dependency changed after admission")


async def publish_authored(factory, scope, fields):
    """Publish a complete revision and immutable history in the same native transaction."""
    descriptor = scope.descriptor
    member = descriptor.members[0]
    kind = member.kind
    table = TABLES[kind]
    columns = COMMON + f",{kind}_type"
    allowed = {
        "dataset_id",
        "name",
        "label",
        "description",
        "definition_yaml",
        "compiled_sql_template",
        "status",
        "metadata_json",
        f"{kind}_type",
    }
    fields = {key: value for key, value in fields.items() if key != "created_by"}
    if set(fields) - allowed:
        raise MetadataOperationConflict("Unknown semantic fields")
    parameters = dict(
        id=descriptor.entity_id(0),
        tenant=descriptor.tenant,
        workspace=descriptor.workspace,
        kind=kind,
        receipt=descriptor.provenance_id(0),
    )
    async with infrastructure_unit(factory) as session:
        await lock_metadata_operation(session, descriptor)
        committed = await lookup_metadata_operation(
            session,
            descriptor.tenant,
            descriptor.workspace,
            descriptor.actor,
            descriptor.producer,
            descriptor.operation,
            [member.command()],
        )
        if committed is not None:
            if committed.request_document() != descriptor.request_document():
                raise MetadataOperationConflict("Recorded semantic inputs differ")
            saved = await load_metadata_result(session, descriptor, 0)
            if saved is not None:
                return saved
            result = await session.execute(
                text(f"""
                SELECT {",".join("t." + key for key in columns.split(","))}
                FROM {table} t JOIN flyquery_metadata_provenance p ON p.id=t.source_provenance_id
                WHERE t.id=:id AND t.tenant_id=:tenant AND t.workspace_id=:workspace
                  AND t.source_provenance_id=:receipt AND p.semantic_version=t.current_version
                  AND p.payload_sha256=public.koinon_json_sha256(public.koinon_metadata_payload(:kind,to_jsonb(t)))
            """),
                parameters,
            )
            row = result.mappings().one_or_none()
            if row is None:
                raise MetadataOperationConflict("Committed semantic revision has changed")
            return dict(row)
        await _lock_publication_inputs(session, scope, kind, parameters)
        if member.action == "create":
            values = {
                "label": None,
                "description": None,
                "compiled_sql_template": None,
                "metadata_json": {},
                "status": "DRAFT",
                **fields,
            }
            insert = {**parameters, **values, "metadata_json": json.dumps(values["metadata_json"])}
            await session.execute(
                text(f"""
                INSERT INTO {table} (id,tenant_id,workspace_id,dataset_id,name,label,description,
                  definition_yaml,compiled_sql_template,{kind}_type,status,current_version,metadata_json)
                VALUES (:id,:tenant,:workspace,:dataset_id,:name,:label,:description,:definition_yaml,
                  :compiled_sql_template,:{kind}_type,:status,1,CAST(:metadata_json AS jsonb))
            """),
                insert,
            )
            version = 1
            patch = {}
        elif member.action == "update":
            current = await semantic_identity(
                session, descriptor.tenant, descriptor.workspace, kind, parameters["id"]
            )
            if current is None or current["source_provenance_id"] != member.prior_provenance:
                raise MetadataOperationConflict("Semantic provenance changed")
            if current["updated_at"] != datetime.fromisoformat(member.prior_revision):
                raise MetadataOperationConflict("Semantic revision changed")
            inherited = MetadataManifest.combine(
                parents=(
                    (
                        current["source_provenance_id"],
                        MetadataManifest.parse(current["manifest_json"]),
                    ),
                )
            )
            if inherited == descriptor.manifest:
                prior = await session.execute(
                    text(
                        f"SELECT {columns} FROM {table} WHERE tenant_id=:tenant AND workspace_id=:workspace AND id=:id"
                    ),
                    parameters,
                )
                row = dict(prior.mappings().one())
                if all(row[key] == value for key, value in fields.items()):
                    return await record_metadata_result(
                        session, descriptor, 0, provenance_id=current["source_provenance_id"]
                    )
            version = current["current_version"] + 1
            patch = {**fields, "current_version": version}
        else:
            raise MetadataOperationConflict("Unsupported semantic mutation")
        # PostgreSQL validates the expected revision and old digest while taking the row lock.
        receipt = await issue_metadata(session, descriptor, 0, patch, semantic_version=version)
        changes = {**patch, "source_provenance_id": receipt}
        updates = ",".join(
            f"{key}=CAST(:{key} AS jsonb)" if key == "metadata_json" else f"{key}=:{key}" for key in changes
        )
        bound = {**parameters, **changes}
        if "metadata_json" in bound:
            bound["metadata_json"] = json.dumps(bound["metadata_json"])
        result = await session.execute(
            text(f"""
            UPDATE {table} SET {updates},updated_at=clock_timestamp()
            WHERE id=:id AND tenant_id=:tenant AND workspace_id=:workspace RETURNING {columns}
        """),
            bound,
        )
        row = dict(result.mappings().one())
        await session.execute(
            text("""
            INSERT INTO flyquery_semantic_versions
              (tenant_id,workspace_id,kind,parent_id,version,definition_yaml,compiled_sql_template,
               created_by,source_provenance_id)
            VALUES (:tenant,:workspace,:kind,:id,:version,:definition_yaml,:compiled_sql_template,:actor,:receipt)
        """),
            {
                **parameters,
                "version": version,
                "actor": descriptor.actor,
                "definition_yaml": row["definition_yaml"],
                "compiled_sql_template": row["compiled_sql_template"],
            },
        )
        return await record_metadata_result(session, descriptor, 0, provenance_id=receipt)


async def execute_authored(factory, scope, tenant, workspace, kind):
    descriptor = scope.descriptor
    if (descriptor.tenant, descriptor.workspace, descriptor.members[0].kind) != (
        tenant,
        UUID(str(workspace)),
        kind,
    ):
        raise MetadataOperationConflict("Semantic scope mismatch")
    from pyfly.kernel import ConflictException
    from sqlalchemy.exc import IntegrityError

    try:
        return await publish_authored(factory, scope, scope.fields or {})
    except MetadataOperationConflict as error:
        raise ConflictException("Semantic revision changed", code="SEMANTIC_REVISION_CONFLICT") from error
    except IntegrityError as error:
        if getattr(error.orig, "sqlstate", None) == "23505":
            raise ConflictException(
                "Semantic name or operation already exists", code="SEMANTIC_REVISION_CONFLICT"
            ) from error
        raise


@dataclass(frozen=True, slots=True)
class SemanticReadScope:
    tenant: str
    workspace: UUID
    kind: str
    receipts: tuple[UUID, ...]
    history: bool = False
    limit: int | None = None
    offset: int = 0
    confirm: Callable[[], Awaitable[None]] | None = None


def read_options(request):
    scope = getattr(request.state, "verified_semantic_read", None)
    return {"admission": scope} if scope is not None else {}


def semantic_page(request, items, limit, offset):
    from flyquery.interfaces.pagination import Paginated

    admission = getattr(request.state, "verified_semantic_read", None)
    if admission is not None:
        limit, offset = admission.limit, admission.offset
        total = len(items) if offset == 0 and len(items) < limit else None
        return Paginated.of(items, total=total, limit=limit, offset=offset)
    if limit is None and not offset:
        return Paginated.of(items, total=len(items))
    limit = 100 if limit is None else limit
    return Paginated.of(items[offset : offset + limit], total=len(items), limit=limit, offset=offset)


async def read_authorized(factory, admission, tenant, workspace, kind):
    """Hydrate only identities whose exact source manifests have already been authorized."""
    if (admission.tenant, admission.workspace, admission.kind) != (tenant, UUID(str(workspace)), kind):
        raise MetadataOperationConflict("Semantic read scope mismatch")
    if admission.confirm is not None:
        await admission.confirm()
    if not admission.receipts:
        return []
    parameters = dict(
        tenant=tenant, workspace=UUID(str(workspace)), kind=kind, receipts=list(admission.receipts)
    )
    if admission.history:
        query = """
          SELECT v.id,v.tenant_id,v.workspace_id,v.kind,v.parent_id,v.version,
            v.definition_yaml,v.compiled_sql_template,v.created_by,v.created_at
          FROM flyquery_semantic_versions v JOIN flyquery_metadata_provenance p ON p.id=v.source_provenance_id
          WHERE v.tenant_id=:tenant AND v.workspace_id=:workspace AND v.kind=:kind
            AND v.source_provenance_id=ANY(:receipts)
            AND (p.tenant_id,p.workspace_id,p.entity_kind,p.entity_id,p.semantic_version)
              =(v.tenant_id,v.workspace_id,v.kind,v.parent_id,v.version)
            AND p.payload_json->>'definition_yaml'=v.definition_yaml
            AND p.payload_json->>'compiled_sql_template' IS NOT DISTINCT FROM v.compiled_sql_template
          ORDER BY v.version
        """
    else:
        columns = COMMON + f",{kind}_type"
        query = f"""
          SELECT {",".join("t." + key for key in columns.split(","))}
          FROM {TABLES[kind]} t JOIN flyquery_metadata_provenance p ON p.id=t.source_provenance_id
          WHERE t.tenant_id=:tenant AND t.workspace_id=:workspace AND t.source_provenance_id=ANY(:receipts)
            AND (p.tenant_id,p.workspace_id,p.entity_kind,p.entity_id,p.semantic_version)
              =(t.tenant_id,t.workspace_id,:kind,t.id,t.current_version)
            AND p.payload_sha256=public.koinon_json_sha256(public.koinon_metadata_payload(:kind,to_jsonb(t)))
          ORDER BY t.name,t.id
        """
    async with infrastructure_unit(factory, read_only=True) as session:
        result = await session.execute(text(query), parameters)
        rows = [dict(row) for row in result.mappings()]
    if len(rows) != len(admission.receipts):
        raise MetadataOperationConflict("Semantic pointers changed after source admission")
    return rows
