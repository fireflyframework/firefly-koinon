# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Private immutable producer inputs; PostgreSQL alone computes authoritative hashes."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import InitVar, dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy import text

SCHEMA = "koinon.structured-metadata-provenance.v1"
MAX_INPUTS = 500


class MetadataProvenanceInvalid(ValueError):
    """The producer cannot establish a complete, unambiguous input identity."""


class MetadataOperationConflict(ValueError):
    """An operation identity or its observed target no longer matches the request."""


def _uuid(value: Any) -> UUID:
    try:
        result = value if isinstance(value, UUID) else UUID(value)
        if str(result) != str(value):
            raise ValueError
        return result
    except (ValueError, TypeError, AttributeError) as error:
        raise MetadataProvenanceInvalid("Use canonical UUID identities") from error


def _json(value: Any, maximum: int) -> str:
    try:
        encoded = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        if len(encoded.encode("utf-8")) > maximum:
            raise MetadataProvenanceInvalid("Metadata exceeds its byte limit")
        return encoded
    except (ValueError, TypeError, UnicodeError) as error:
        raise MetadataProvenanceInvalid("Metadata must be bounded JSON") from error


@dataclass(frozen=True, slots=True, order=True)
class TableSnapshot:
    dataset_id: UUID
    table_id: UUID
    snapshot_id: UUID

    def __post_init__(self):
        for name in ("dataset_id", "table_id", "snapshot_id"):
            object.__setattr__(self, name, _uuid(getattr(self, name)))

    def document(self) -> dict[str, str]:
        return {name: str(getattr(self, name)) for name in ("dataset_id", "table_id", "snapshot_id")}


@dataclass(frozen=True, slots=True)
class MetadataManifest:
    tables: tuple[TableSnapshot, ...] = ()
    provenance_ids: tuple[UUID, ...] = ()
    query_ids: tuple[UUID, ...] = ()

    def __post_init__(self):
        if len(self.tables) > MAX_INPUTS:
            raise MetadataProvenanceInvalid("At most 500 table inputs are allowed")
        pins: dict[UUID, TableSnapshot] = {}
        for pin in self.tables:
            if not isinstance(pin, TableSnapshot):
                raise MetadataProvenanceInvalid("Supply resolved table snapshot identities")
            if pins.setdefault(pin.table_id, pin) != pin:
                raise MetadataProvenanceInvalid("Conflicting dataset or snapshot for one table")
        object.__setattr__(self, "tables", tuple(sorted(pins.values())))
        for name in ("provenance_ids", "query_ids"):
            values = getattr(self, name)
            if len(values) > MAX_INPUTS:
                raise MetadataProvenanceInvalid("At most 500 ancestry identities are allowed")
            object.__setattr__(self, name, tuple(sorted({_uuid(value) for value in values})))
        _json(self.document(), 256 * 1024)

    def document(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "complete": True,
            "tables": [pin.document() for pin in self.tables],
            "provenance_ids": [str(value) for value in self.provenance_ids],
            "query_ids": [str(value) for value in self.query_ids],
        }

    @classmethod
    def parse(cls, value: Mapping[str, Any]) -> MetadataManifest:
        if (
            not isinstance(value, dict)
            or set(value) != {"schema", "complete", "tables", "provenance_ids", "query_ids"}
            or value["schema"] != SCHEMA
            or value["complete"] is not True
            or any(not isinstance(value[name], list) for name in ("tables", "provenance_ids", "query_ids"))
        ):
            raise MetadataProvenanceInvalid("A complete exact metadata manifest is required")
        try:
            result = cls(
                tuple(TableSnapshot(**pin) for pin in value["tables"]),
                tuple(value["provenance_ids"]),
                tuple(value["query_ids"]),
            )
        except TypeError as error:
            raise MetadataProvenanceInvalid("Invalid table snapshot identity") from error
        if result.document() != value:
            raise MetadataProvenanceInvalid("Manifest identities must be sorted and unique")
        return result

    @classmethod
    def combine(
        cls,
        tables: Iterable[TableSnapshot] = (),
        parents: Iterable[tuple[UUID, MetadataManifest]] = (),
        *,
        query_ids: Iterable[UUID] = (),
    ) -> MetadataManifest:
        pins, ancestry, queries = set(tables), set(), set(query_ids)
        for identifier, parent in parents:
            if not isinstance(parent, cls):
                raise MetadataProvenanceInvalid("Every input needs a complete immutable manifest")
            ancestry.update((identifier, *parent.provenance_ids))
            pins.update(parent.tables)
            queries.update(parent.query_ids)
        return cls(tuple(pins), tuple(ancestry), tuple(queries))


@dataclass(frozen=True, slots=True)
class MetadataMutation:
    kind: str
    action: str
    target: UUID | None
    prior_provenance: UUID | None
    prior_revision: str | None
    changes: InitVar[Mapping[str, Any]]
    _changes: str = field(init=False, repr=False)

    def __post_init__(self, changes):
        if (
            self.kind not in {"relation", "glossary", "metric", "dimension", "example"}
            or self.action not in {"create", "update", "delete"}
            or not isinstance(changes, Mapping)
        ):
            raise MetadataProvenanceInvalid("Incomplete metadata mutation")
        if self.action == "create":
            if any(value is not None for value in (self.target, self.prior_provenance, self.prior_revision)):
                raise MetadataProvenanceInvalid("Create cannot carry prior identity or revision")
        elif (
            self.target is None
            or self.prior_provenance is None
            or not isinstance(self.prior_revision, str)
            or not self.prior_revision
            or len(self.prior_revision) > 128
        ):
            raise MetadataProvenanceInvalid("Mutation requires a target, prior provenance and revision")
        if self.action == "delete" and changes:
            raise MetadataProvenanceInvalid("Delete cannot carry protected field changes")
        for name in ("target", "prior_provenance"):
            if getattr(self, name) is not None:
                object.__setattr__(self, name, _uuid(getattr(self, name)))
        object.__setattr__(self, "_changes", _json(dict(changes), 1024 * 1024))

    def document(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "action": self.action,
            "target": str(self.target) if self.target is not None else None,
            "prior_provenance": str(self.prior_provenance) if self.prior_provenance is not None else None,
            "prior_revision": self.prior_revision,
            "changes": json.loads(self._changes),
        }

    def command(self) -> dict[str, Any]:
        """Caller-visible command identity excludes the server-resolved prior pointer."""
        return {key: value for key, value in self.document().items() if key != "prior_provenance"}


@dataclass(frozen=True, slots=True)
class MetadataAuthoring:
    tenant: str
    workspace: UUID
    actor: str
    producer: str
    operation: UUID
    members: tuple[MetadataMutation, ...]
    manifest: MetadataManifest

    def __post_init__(self):
        if (
            not isinstance(self.tenant, str)
            or not self.tenant
            or not isinstance(self.actor, str)
            or not self.actor
            or self.producer not in {"manual", "query", "ingest"}
            or not 1 <= len(self.members) <= MAX_INPUTS
            or any(not isinstance(member, MetadataMutation) for member in self.members)
            or not isinstance(self.manifest, MetadataManifest)
        ):
            raise MetadataProvenanceInvalid("Incomplete scoped authoring operation")
        object.__setattr__(self, "members", tuple(self.members))
        for name in ("workspace", "operation"):
            object.__setattr__(self, name, _uuid(getattr(self, name)))
        targets = [member.target for member in self.members if member.target is not None]
        if len(targets) != len(set(targets)):
            raise MetadataProvenanceInvalid("A publication group cannot mutate one target twice")
        if len(self.members) != 1 and any(member.action == "delete" for member in self.members):
            raise MetadataProvenanceInvalid("Deletion requires a single-target operation")
        if any(
            member.prior_provenance is not None
            and member.prior_provenance not in self.manifest.provenance_ids
            for member in self.members
        ):
            raise MetadataProvenanceInvalid("The complete manifest must retain prior provenance")
        _json(self.request_document(), 2 * 1024 * 1024)

    @property
    def size(self) -> int:
        return len(self.members)

    def request_document(self) -> dict[str, Any]:
        return {
            "schema": "koinon.structured-metadata-request.v1",
            "tenant": self.tenant,
            "workspace": str(self.workspace),
            "actor": self.actor,
            "producer": self.producer,
            "operation": str(self.operation),
            "members": [member.document() for member in self.members],
            "manifest": self.manifest.document(),
        }

    def _identifier(self, kind: str, ordinal: int) -> UUID:
        if type(ordinal) is not int or not 0 <= ordinal < self.size:
            raise MetadataProvenanceInvalid("Ordinal must belong to this publication group")
        identity = [
            self.tenant,
            str(self.workspace),
            self.actor,
            self.producer,
            self.members[ordinal].kind,
            kind,
            ordinal,
        ]
        return uuid5(self.operation, _json(identity, 16 * 1024))

    def entity_id(self, ordinal: int) -> UUID:
        generated = self._identifier("entity", ordinal)
        return self.members[ordinal].target or generated

    def provenance_id(self, ordinal: int) -> UUID:
        return self._identifier("provenance", ordinal)


async def lookup_metadata_operation(session, tenant, workspace, actor, producer, operation, commands):
    """Compare commands in SQL; return recorded input identities without hydrating protected changes."""
    parameters = {
        "tenant": tenant,
        "workspace": _uuid(workspace),
        "actor": actor,
        "producer": producer,
        "operation": _uuid(operation),
        "commands": _json(commands, 2 * 1024 * 1024),
    }
    result = await session.execute(
        text("""
        WITH records(id,entity_kind,entity_id,producer_ordinal,producer_size,request_sha256,request_json,
            tenant_id,workspace_id,created_by,producer_kind,producer_operation_id,is_noop) AS NOT MATERIALIZED (
          SELECT provenance_id,entity_kind,entity_id,producer_ordinal,producer_size,request_sha256,request_json,
            tenant_id,workspace_id,created_by,producer_kind,producer_operation_id,is_noop
          FROM flyquery_metadata_command_results
          UNION ALL
          SELECT id,entity_kind,entity_id,producer_ordinal,producer_size,request_sha256,request_json,
            tenant_id,workspace_id,created_by,producer_kind,producer_operation_id,false
          FROM flyquery_metadata_provenance p
          WHERE NOT EXISTS (SELECT FROM flyquery_metadata_command_results r
            WHERE (r.tenant_id,r.workspace_id,r.created_by,r.producer_kind,r.producer_operation_id)
              =(p.tenant_id,p.workspace_id,p.created_by,p.producer_kind,p.producer_operation_id))
          UNION ALL
          SELECT prior_provenance_id,entity_kind,entity_id,0,1,request_sha256,request_json,
            tenant_id,workspace_id,created_by,producer_kind,producer_operation_id,false
          FROM flyquery_metadata_delete_receipts
        ), committed AS MATERIALIZED (
          SELECT id,entity_kind,entity_id,producer_ordinal,producer_size,request_sha256,is_noop FROM records
          WHERE tenant_id=:tenant AND workspace_id=:workspace AND created_by=:actor
            AND producer_kind=:producer AND producer_operation_id=:operation
          ORDER BY producer_ordinal LIMIT 501
        ), decoded AS MATERIALIZED (
          SELECT request_json->'manifest' AS manifest,
            (SELECT jsonb_agg(value-'changes' ORDER BY ordinality)
             FROM jsonb_array_elements(request_json->'members') WITH ORDINALITY) AS identities,
            request_sha256=public.koinon_json_sha256(request_json) AND
            (SELECT jsonb_agg(value-'prior_provenance' ORDER BY ordinality)
             FROM jsonb_array_elements(request_json->'members') WITH ORDINALITY)
              =CAST(:commands AS jsonb) AS command_matches
          FROM records
          WHERE tenant_id=:tenant AND workspace_id=:workspace AND created_by=:actor
            AND producer_kind=:producer AND producer_operation_id=:operation AND producer_ordinal=0
          LIMIT 1
        )
        SELECT c.id,c.entity_kind,c.entity_id,c.producer_ordinal,c.producer_size,c.request_sha256,c.is_noop,
          CASE WHEN c.producer_ordinal=0 THEN d.manifest END AS manifest,
          CASE WHEN c.producer_ordinal=0 THEN d.identities END AS identities,d.command_matches
        FROM committed c CROSS JOIN decoded d ORDER BY c.producer_ordinal
    """),
        parameters,
    )
    rows = list(result.mappings())
    if not rows:
        return None
    if (
        len(rows) > MAX_INPUTS
        or any(row["command_matches"] is not True for row in rows)
        or any(
            row["producer_size"] != len(rows) or row["producer_ordinal"] != ordinal
            for ordinal, row in enumerate(rows)
        )
        or len({row["request_sha256"] for row in rows}) != 1
    ):
        raise MetadataOperationConflict("The operation key was used for a different command")
    first = rows[0]
    try:
        members = tuple(
            MetadataMutation(**identity, changes=command["changes"])
            for identity, command in zip(first["identities"], commands, strict=True)
        )
        authoring = MetadataAuthoring(
            tenant, workspace, actor, producer, operation, members, MetadataManifest.parse(first["manifest"])
        )
    except (TypeError, KeyError, MetadataProvenanceInvalid) as error:
        raise MetadataOperationConflict("The recorded operation cannot establish exact replay") from error
    if any(
        (row["is_noop"] and row["id"] != authoring.members[ordinal].prior_provenance)
        or (
            not row["is_noop"]
            and authoring.members[ordinal].action != "delete"
            and row["id"] != authoring.provenance_id(ordinal)
        )
        or row["entity_id"] != authoring.entity_id(ordinal)
        or row["entity_kind"] != authoring.members[ordinal].kind
        for ordinal, row in enumerate(rows)
    ):
        raise MetadataOperationConflict("The recorded group has different output identities")
    return authoring


async def lock_metadata_operation(session, authoring):
    """Serialize identical operation publishers before the first native effect."""
    identity = [
        authoring.tenant,
        str(authoring.workspace),
        authoring.actor,
        authoring.producer,
        str(authoring.operation),
    ]
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:identity,0))"),
        {"identity": _json(identity, 16 * 1024)},
    )


_TABLES = {
    "glossary": "flyquery_glossary_terms",
    "relation": "flyquery_relations",
    "metric": "flyquery_semantic_metrics",
    "dimension": "flyquery_semantic_dimensions",
    "example": "flyquery_examples",
}

_RESULT_COMMON = "id,tenant_id,workspace_id,created_at,updated_at"
_RESULT_SEMANTIC = (
    "dataset_id,name,label,description,definition_yaml,compiled_sql_template,"
    "status,current_version,metadata_json"
)
_RESULT_COLUMNS = {
    "glossary": _RESULT_COMMON
    + ",term,definition,synonyms_json,tags_json,related_columns_json,related_metrics_json",
    "metric": _RESULT_COMMON + "," + _RESULT_SEMANTIC + ",metric_type",
    "dimension": _RESULT_COMMON + "," + _RESULT_SEMANTIC + ",dimension_type",
}


def _result_parameters(descriptor, ordinal):
    descriptor.provenance_id(ordinal)
    if descriptor.members[ordinal].kind not in _RESULT_COLUMNS:
        raise MetadataProvenanceInvalid("Unsupported metadata result kind")
    return {
        "tenant": descriptor.tenant,
        "workspace": descriptor.workspace,
        "actor": descriptor.actor,
        "producer": descriptor.producer,
        "operation": descriptor.operation,
        "ordinal": ordinal,
        "request": _json(descriptor.request_document(), 2 * 1024 * 1024),
    }


async def load_metadata_result(session, descriptor, ordinal):
    """Hydrate the original public response after the caller authorizes its recorded inputs."""
    parameters = _result_parameters(descriptor, ordinal)
    kind = descriptor.members[ordinal].kind
    projection = ",".join("native." + column for column in _RESULT_COLUMNS[kind].split(","))
    result = await session.execute(
        text(f"""
            SELECT {projection},
                r.request_json=CAST(:request AS jsonb)
                AND r.request_sha256=public.koinon_json_sha256(r.request_json)
                AND p.payload_json=public.koinon_metadata_payload(r.entity_kind,r.result_json)
                AS valid_result
            FROM flyquery_metadata_command_results r
            JOIN flyquery_metadata_provenance p ON p.id=r.provenance_id
              AND (p.tenant_id,p.workspace_id,p.entity_kind,p.entity_id)
                =(r.tenant_id,r.workspace_id,r.entity_kind,r.entity_id)
            CROSS JOIN LATERAL jsonb_populate_record(NULL::{_TABLES[kind]},r.result_json) native
            WHERE r.tenant_id=:tenant AND r.workspace_id=:workspace AND r.created_by=:actor
              AND r.producer_kind=:producer AND r.producer_operation_id=:operation
              AND r.producer_ordinal=:ordinal
        """),
        parameters,
    )
    row = result.mappings().one_or_none()
    if row is None:
        return None
    response = dict(row)
    if response.pop("valid_result") is not True:
        raise MetadataOperationConflict("Recorded metadata result differs from its command or provenance")
    return response


async def record_metadata_result(session, descriptor, ordinal, *, provenance_id):
    """Persist the database-owned response in the publication transaction, including unchanged writes."""
    parameters = {**_result_parameters(descriptor, ordinal), "provenance": provenance_id}
    await session.execute(
        text("SELECT public.koinon_record_metadata_result(CAST(:request AS jsonb),:ordinal,:provenance)"),
        parameters,
    )
    result = await load_metadata_result(session, descriptor, ordinal)
    if result is None:
        raise MetadataOperationConflict("The metadata result was not durably recorded")
    return result


async def issue_metadata(session, authoring, ordinal, patch, *, semantic_version=None):
    """Insert one immutable receipt; the caller must bind every effect in this transaction."""
    receipt = authoring.provenance_id(ordinal)
    member = authoring.members[ordinal]
    if member.action == "delete":
        raise MetadataProvenanceInvalid("Deletion uses its retained command receipt")
    table = _TABLES[member.kind]
    if {"id", "tenant_id", "workspace_id", "source_provenance_id"} & patch.keys():
        raise MetadataProvenanceInvalid("Protected row identity cannot be patched")
    if ordinal == 0 and authoring.manifest.tables:
        inputs = await session.execute(
            text("""
                SELECT s.id FROM jsonb_to_recordset(CAST(:manifest AS jsonb)->'tables')
                  AS pin(dataset_id uuid,table_id uuid,snapshot_id uuid)
                JOIN flyquery_schema_snapshots s ON s.id=pin.snapshot_id AND s.table_id=pin.table_id
                  AND s.dataset_id=pin.dataset_id
                JOIN flyquery_tables t ON t.id=s.table_id AND t.dataset_id=s.dataset_id
                  AND t.tenant_id=s.tenant_id AND t.workspace_id=s.workspace_id
                JOIN flyquery_datasets d ON d.id=t.dataset_id AND d.tenant_id=t.tenant_id
                  AND d.workspace_id=t.workspace_id
                WHERE s.tenant_id=:tenant AND s.workspace_id=:workspace AND s.status='READY'
                  AND t.is_active AND d.status='ACTIVE'
                ORDER BY s.dataset_id,s.table_id FOR SHARE OF s,t,d
            """),
            {
                "manifest": _json(authoring.manifest.document(), 256 * 1024),
                "tenant": authoring.tenant,
                "workspace": authoring.workspace,
            },
        )
        if len(inputs.all()) != len(authoring.manifest.tables):
            raise MetadataOperationConflict("A recorded metadata input is no longer eligible")
    # The table name comes exclusively from the fixed metadata-kind map above.
    condition = "t.source_provenance_id IS NULL"
    if member.action == "update":
        condition = """t.source_provenance_id=:previous AND t.updated_at=CAST(:revision AS timestamptz)
            AND EXISTS(SELECT 1 FROM flyquery_metadata_provenance prior
                WHERE prior.id=t.source_provenance_id AND prior.tenant_id=t.tenant_id
                  AND prior.workspace_id=t.workspace_id AND prior.entity_kind=:kind AND prior.entity_id=t.id
                  AND prior.payload_sha256=public.koinon_json_sha256(
                      public.koinon_metadata_payload(:kind,to_jsonb(t))))"""
    result = await session.execute(
        text(f"""
        WITH input AS (
          SELECT t.id,t.tenant_id,t.workspace_id,
            public.koinon_metadata_payload(:kind,to_jsonb(t)||CAST(:patch AS jsonb)) AS payload
          FROM {table} t JOIN flyquery_workspaces w
            ON w.id=t.workspace_id AND w.tenant_id=t.tenant_id AND w.status='ACTIVE'
          WHERE t.id=:entity AND t.tenant_id=:tenant AND t.workspace_id=:workspace AND {condition}
          FOR UPDATE OF t
        )
        INSERT INTO flyquery_metadata_provenance
          (id,tenant_id,workspace_id,entity_kind,entity_id,semantic_version,payload_json,payload_sha256,
           manifest_json,manifest_sha256,created_by,producer_kind,producer_operation_id,
           producer_ordinal,producer_size,request_sha256,request_json)
        SELECT :receipt,tenant_id,workspace_id,:kind,id,:version,payload,public.koinon_json_sha256(payload),
          CAST(:manifest AS jsonb),public.koinon_json_sha256(CAST(:manifest AS jsonb)),:actor,:producer,
          :operation,:ordinal,:size,public.koinon_json_sha256(CAST(:request AS jsonb)),CAST(:request AS jsonb)
        FROM input RETURNING id
    """),
        {
            "receipt": receipt,
            "entity": authoring.entity_id(ordinal),
            "kind": member.kind,
            "version": semantic_version,
            "tenant": authoring.tenant,
            "workspace": authoring.workspace,
            "actor": authoring.actor,
            "producer": authoring.producer,
            "operation": authoring.operation,
            "ordinal": ordinal,
            "size": authoring.size,
            "previous": member.prior_provenance,
            "revision": datetime.fromisoformat(member.prior_revision) if member.prior_revision else None,
            "patch": _json(patch, 1024 * 1024),
            "manifest": _json(authoring.manifest.document(), 256 * 1024),
            "request": _json(authoring.request_document(), 2 * 1024 * 1024),
        },
    )
    if result.scalar_one_or_none() != receipt:
        raise MetadataOperationConflict("The metadata target changed before publication")
    return receipt
