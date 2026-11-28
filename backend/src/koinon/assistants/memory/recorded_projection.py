# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL predicates applied before identity JSON leaves the database."""

import json

from sqlalchemy import text

from koinon.evidence.access import unavailable


def _identifier(value):
    return f"""({value} IS NULL OR {value}='null'::jsonb OR (
        jsonb_typeof({value})='string' AND length({value}#>>'{{}}') BETWEEN 1 AND 64))"""


def _ids(value, maximum):
    return f"""(CASE WHEN {value} IS NULL THEN true
        WHEN jsonb_typeof({value})='array' THEN jsonb_array_length({value})<={maximum}
           AND NOT jsonb_path_exists({value}, '$[*] ? (@.type() != "string" ||
                !(@ like_regex "^.{{1,64}}$" flag "s"))') ELSE false END)"""


def scope_fields(scope):
    fields = ("workspace_id", "project_id", "collection_id")
    identities = " AND ".join(_identifier(f"({scope}->'{key}')") for key in fields)
    return f"""(jsonb_typeof({scope})='object'
        AND ({scope}-ARRAY['workspace_id','project_id','collection_id','asset_ids'])='{{}}'::jsonb
        AND {identities} AND ({scope}->'asset_ids'='null'::jsonb OR
                               {_ids(f"({scope}->'asset_ids')", 128)}))"""


def result_fields(payload):
    return f"""(jsonb_typeof({payload})='object'
        AND {_identifier(f"({payload}->'origin_token_id')")}
        AND {_ids(f"({payload}->'asset_ids')", 512)})"""


async def check_active_projection(session, tenant, run_ids):
    """Check the original selector's metadata and output budget before fetching its fields."""
    statement = text(f"""
        WITH wanted AS MATERIALIZED (
            SELECT r.id,r.scope,r.message_id FROM koinon_chat_runs r WHERE r.tenant_id=:tenant
              AND r.id IN (SELECT value FROM jsonb_array_elements_text(CAST(:runs AS jsonb)))
        ), metadata AS MATERIALIZED (
            SELECT r.id,r.run_id,r.payload::jsonb AS p FROM koinon_chat_tool_results r JOIN wanted w
                ON w.id=r.run_id
        ), selected_artifacts AS MATERIALIZED (
            SELECT a.value FROM wanted w JOIN koinon_chat_messages m ON m.id=w.message_id
            CROSS JOIN LATERAL jsonb_array_elements(m.artifacts::jsonb) a WHERE a.value->>'run_id'=w.id
            LIMIT 2001
        )
        SELECT NOT EXISTS(SELECT FROM wanted WHERE NOT {scope_fields("scope::jsonb")})
            AND NOT EXISTS(SELECT FROM metadata WHERE NOT {result_fields("p")}
                OR NOT {_identifier("(p->'generation_id')")}
                OR (p->>'seal_sha256' IS NOT NULL AND (p->>'seal_sha256')!~'^[0-9a-f]{{64}}$')
                OR (p->>'context_sha256' IS NOT NULL AND (p->>'context_sha256')!~'^[0-9a-f]{{64}}$')
                OR length(p#>>'{{generation,status}}')>32)
            AND (SELECT coalesce(sum(coalesce(octet_length((p->'asset_ids')::text),0)+512),0)<=4194304
                FROM metadata)
            AND NOT EXISTS(SELECT FROM selected_artifacts WHERE NOT {_identifier("(value->'id')")})
            AND (SELECT count(*)<=2000 FROM selected_artifacts)
    """)
    if not await session.scalar(statement, {"tenant": tenant, "runs": json.dumps(run_ids)}):
        raise unavailable()
