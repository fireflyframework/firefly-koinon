# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Compare original dataset occurrences with the policy columns in one scoped native query."""

import json
from collections import defaultdict
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text

from koinon.knowledge.source_integrity import DatasetPolicyState, unavailable


@dataclass(frozen=True, slots=True)
class _Table:
    id: UUID
    current_snapshot_id: UUID | None


@dataclass(frozen=True, slots=True)
class _Snapshot:
    table_id: UUID
    status: str


_POLICY_INPUTS = text("""
    WITH scope AS MATERIALIZED (
        SELECT :tenant AS t, CAST(:workspace AS uuid) AS w
        WHERE current_setting('app.tenant_id',true)=:tenant
            AND current_setting('app.workspace_id',true)=CAST(CAST(:workspace AS uuid) AS text)
    ), wanted AS MATERIALIZED (
        SELECT DISTINCT * FROM jsonb_to_recordset(CAST(:candidates AS jsonb))
            source(dataset uuid, snap uuid, query_id uuid)
    ), roots AS MATERIALIZED (SELECT DISTINCT dataset FROM wanted), observations AS (
        SELECT 'scope' AS kind,NULL::uuid AS dataset,NULL::uuid AS id,NULL::uuid AS related,true AS ok
        FROM scope
        UNION ALL
        SELECT 'table',r.dataset,t.id,t.current_snapshot_id,true FROM scope,roots r
        JOIN public.flyquery_tables t ON t.dataset_id=r.dataset
        WHERE t.tenant_id=scope.t AND t.workspace_id=scope.w AND t.is_active
        UNION ALL
        SELECT 'snapshot',r.dataset,s.id,s.table_id,s.status='READY' FROM scope,
             (SELECT DISTINCT dataset,snap FROM wanted WHERE snap IS NOT NULL) r
        JOIN public.flyquery_schema_snapshots s ON (s.dataset_id,s.id)=(r.dataset,r.snap)
        WHERE s.tenant_id=scope.t AND s.workspace_id=scope.w
        UNION ALL
        SELECT 'query',r.dataset,q.id,NULL::uuid,q.execution_status IN ('OK','REFINED_OK')
               AND (q.consumer_context IS NULL OR q.consumer_context::jsonb='null'::jsonb)
        FROM scope,(SELECT DISTINCT dataset,query_id FROM wanted WHERE query_id IS NOT NULL) r
        JOIN public.flyquery_queries q ON (q.dataset_id,q.id)=(r.dataset,r.query_id)
        WHERE q.tenant_id=scope.t AND q.workspace_id=scope.w
    ) SELECT kind,dataset,id,related,ok FROM observations LIMIT 8194
""")


async def compare_dataset_occurrences(session, tenant, workspace, candidates):
    """Compare under an already scoped native transaction. A consumer-bound query needs separate authority."""
    if not candidates:
        return ()
    if len(candidates) > 500:
        raise unavailable()
    selected = []
    try:
        workspace = UUID(str(workspace))
        for occurrence, root in candidates:
            if occurrence.kind != "dataset" or occurrence.chunk_id is not None:
                raise unavailable()
            selected.append(
                (
                    UUID(str(root)),
                    UUID(occurrence.snapshot_id) if occurrence.snapshot_id else None,
                    UUID(occurrence.query_id) if occurrence.query_id else None,
                )
            )
    except (ValueError, TypeError) as error:
        raise unavailable() from error
    inputs = [dict(dataset=root, snap=snap, query_id=query) for root, snap, query in selected]
    rows = (
        await session.execute(
            _POLICY_INPUTS,
            {
                "tenant": tenant,
                "workspace": workspace,
                "candidates": json.dumps(inputs, default=str),
            },
        )
    ).all()
    if len(rows) > 8193 or not any(row.kind == "scope" for row in rows):
        raise unavailable()
    tables, snapshots, queries = defaultdict(list), {}, {}
    for row in rows:
        if row.kind == "table":
            tables[row.dataset].append(_Table(row.id, row.related))
        elif row.kind == "snapshot":
            snapshots[row.dataset, row.id] = _Snapshot(row.related, "READY" if row.ok else "unavailable")
        elif row.kind == "query":
            queries[row.dataset, row.id] = row.ok
    states = {root: DatasetPolicyState(tables[root]) for root in {row[0] for row in selected}}
    output = []
    for (occurrence, _), (root, snap, query) in zip(candidates, selected, strict=True):
        if query and queries.get((root, query)) is not True:
            raise unavailable()
        output.append(
            states[root].resolve(
                used_revision=occurrence.used_revision,
                quote_present=occurrence.quote_octets is not None,
                snapshot=snap,
                pinned=snapshots.get((root, snap)),
            )
        )
    return tuple(output)
