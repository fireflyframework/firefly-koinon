# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Original share comparisons use the ordinary writer's serializer and SQL-only read projections."""

import json

from sqlalchemy import text

from koinon.assistants.memory.egress_dtos import MemoryEgressBinding
from koinon.assistants.memory.mappers import digest
from koinon.evidence.recorded_identity import recorded_unavailable

_SELECTED = """
    WITH selected AS MATERIALIZED (
        SELECT u.id AS run, requested.generation, u.message_id AS message, u.thread_id
        FROM jsonb_to_recordset(CAST(:pairs AS jsonb)) AS requested(run text,generation text)
        JOIN public.koinon_chat_runs u ON u.id=requested.run AND u.tenant_id=:tenant
        JOIN public.koinon_chat_threads t ON t.id=u.thread_id AND t.id=:thread AND t.tenant_id=:tenant
            AND t.subject=:owner AND t.deleted_at IS NULL
        JOIN public.koinon_chat_messages m ON m.id=u.message_id AND m.thread_id=t.id
            AND m.role='assistant' AND m.id=ANY(:messages)
    )
"""

_MANIFESTS = (
    _SELECTED
    + """
    , manifests AS MATERIALIZED (
        SELECT s.*, m.id AS manifest_id, m.run_id AS manifest_run, m.thread_id AS manifest_thread,
            m.subject AS manifest_owner, m.tenant_id AS manifest_tenant, m.manifest_sha256,
            m.manifest_json::text AS body
        FROM selected s LEFT JOIN public.koinon_chat_memory_manifests m ON m.generation_id=s.generation
    ), budget AS (
        SELECT coalesce(sum(octet_length(body)),0)<=33554432 AS ok FROM manifests
    )
    SELECT run,generation,message,manifest_sha256,
        encode(sha256(convert_to(body,'UTF8')),'hex') AS native {body_column}
    FROM manifests WHERE (SELECT ok FROM budget)
        AND (manifest_id IS NOT NULL OR NOT
             pg_catalog.row_security_active('public.koinon_chat_memory_manifests'))
        AND (manifest_id IS NULL OR (
        manifest_run=run AND manifest_thread=thread_id AND manifest_owner=:owner AND manifest_tenant=:tenant))
"""
)

_RESULTS = (
    _SELECTED
    + """
    , members AS MATERIALIZED (
        SELECT s.run,s.generation,r.id,r.kind,r.payload::text AS body
        FROM selected s JOIN public.koinon_chat_tool_results r ON r.run_id=s.run AND (
            (r.kind='generation' AND r.id=s.generation) OR
            (r.kind<>'generation' AND r.payload->>'generation_id' IS NOT DISTINCT FROM s.generation))
        LIMIT 2001
    ), budget AS (
        SELECT count(*)<=2000 AND coalesce(sum(octet_length(body)),0)<=33554432
            AND NOT pg_catalog.row_security_active('public.koinon_chat_tool_results') AS ok FROM members
    )
    SELECT run,generation,id,kind,public.koinon_share_member_native(id,run,kind,body) AS native {body_column}
    FROM members WHERE (SELECT ok FROM budget)
    UNION ALL SELECT NULL,NULL,NULL,NULL,NULL {overflow_column} WHERE NOT (SELECT ok FROM budget)
    ORDER BY id
"""
)


def indexed(bindings):
    values = {(b.run_id, b.generation_id): b for b in bindings}
    if not 1 <= len(values) <= 200 or len(values) != len(bindings):
        raise recorded_unavailable()
    return values


async def _observe(session, *, owner, tenant, thread, messages, bindings, capture):
    """Hydrate original bodies only inside the admitted share writer; never return them from reads."""
    params = {
        "owner": owner,
        "tenant": tenant,
        "thread": thread,
        "messages": list(messages),
        "pairs": json.dumps([{"run": run, "generation": generation} for run, generation in bindings]),
    }
    column = ",body" if capture else ""
    manifests = (await session.execute(text(_MANIFESTS.format(body_column=column)), params)).all()
    groups = {}
    expected = {}
    for m in manifests:
        key = (m.run, m.generation)
        binding = bindings[key]
        if (
            m.manifest_sha256 != binding.manifest_sha256
            or capture
            and m.body is not None
            and digest(json.loads(m.body)) != binding.manifest_sha256
        ):
            raise recorded_unavailable()
        groups[key] = {
            "run": m.run,
            "generation": m.generation,
            "message": m.message,
            "manifest_sha256": m.manifest_sha256,
            "manifest_native": m.native,
            "results": [],
        }
        expected[key] = {pin.id: pin.sha256 for pin in binding.results}
        if len(expected[key]) != len(binding.results):
            raise recorded_unavailable()
    if groups.keys() != bindings.keys():
        raise recorded_unavailable()
    rows = (
        await session.execute(
            text(_RESULTS.format(body_column=column, overflow_column=",NULL" if capture else "")), params
        )
    ).all()
    for row in rows:
        key = (row.run, row.generation)
        if key not in expected or row.id not in expected[key]:
            raise recorded_unavailable()
        original = expected[key].pop(row.id)
        if capture and digest({"kind": row.kind, "payload": json.loads(row.body)}) != original:
            raise recorded_unavailable()
        groups[key]["results"].append([row.id, row.kind, original, row.native])
    if any(expected.values()) or any(
        generation is not None and not any(p[:2] == [generation, "generation"] for p in g["results"])
        for (_, generation), g in groups.items()
    ):
        raise recorded_unavailable()
    return groups


_REVIEW_HASH = """encode(sha256(convert_to(jsonb_build_array(e.id,e.tenant_id,e.owner_subject,
    e.kind,e.title,e.revision,e.creator_token_id,e.request_json::text,e.snapshot_json::text,
    e.manifest_json::text)::text,'UTF8')),'hex')"""


async def save_with_originals(session, share, review, snapshot):
    bindings = indexed(snapshot.memory_bindings)
    groups = await _observe(
        session,
        owner=share.owner_subject,
        tenant=share.tenant_id,
        thread=snapshot.thread_id,
        messages=[m.id for m in snapshot.messages if m.role == "assistant"],
        bindings=bindings,
        capture=True,
    )
    # The column is private to recorded reads. Ordinary ORM queries never hydrate the companion.
    result = await session.execute(
        text(f"""
        INSERT INTO public.koinon_conversation_shares(
            id,review_id,tenant_id,owner_subject,created_at,expires_at,recorded_binding_originals)
        SELECT :share,e.id,e.tenant_id,e.owner_subject,:created,:expires,
            jsonb_build_object('v',1,'share',CAST(:share AS varchar),'review',{_REVIEW_HASH},
                'bindings',CAST(:groups AS jsonb))
        FROM public.koinon_evidence_reviews e WHERE e.id=:review AND e.revision=:revision
            AND e.tenant_id=:tenant AND e.owner_subject=:owner AND e.kind='share'
            AND e.consumed_at IS NOT NULL
        RETURNING id
    """),
        {
            "share": share.id,
            "review": review.id,
            "revision": review.revision,
            "tenant": share.tenant_id,
            "owner": share.owner_subject,
            "created": share.created_at,
            "expires": share.expires_at,
            "groups": json.dumps(list(groups.values())),
        },
    )
    if result.scalar_one_or_none() != share.id:
        raise recorded_unavailable()


async def selected_originals(session, row, message_ids, selected_generations):
    if not 1 <= len(selected_generations) <= 200 or len(set(selected_generations)) != len(
        selected_generations
    ):
        raise recorded_unavailable()
    if any(message.get("private_derived") is not False for message in row.messages):
        raise recorded_unavailable()
    pairs = set(selected_generations)
    retained = indexed(tuple(MemoryEgressBinding.model_validate(b) for b in row.memory_bindings or ()))
    if not pairs <= retained.keys():
        raise recorded_unavailable()
    groups = await _observe(
        session,
        owner=row.owner_subject,
        tenant=row.tenant_id,
        thread=row.thread_id,
        messages=message_ids,
        bindings={key: retained[key] for key in pairs},
        capture=False,
    )
    if {g["message"] for g in groups.values()} != {m["id"] for m in row.messages if m["role"] == "assistant"}:
        raise recorded_unavailable()
    if any(not any(p[1] == "answer_release" for p in g["results"]) for g in groups.values()):
        raise recorded_unavailable()
    # Select companions by the independent proof set. The database returns only the digest.
    result = await session.scalar(
        text(f"""
        WITH target AS MATERIALIZED (
            SELECT s.recorded_binding_originals AS original FROM public.koinon_conversation_shares s
            JOIN public.koinon_evidence_reviews e ON e.id=s.review_id AND e.tenant_id=s.tenant_id
                AND e.owner_subject=s.owner_subject
            WHERE s.id=:share AND s.owner_subject=:owner AND s.tenant_id=:tenant
                AND e.kind='share' AND e.revision=:revision AND e.snapshot_json->>'thread_id'=:thread
                AND s.recorded_binding_originals->'v' = '1'::jsonb AND s.recorded_binding_originals->>'v'='1'
                AND s.recorded_binding_originals->>'share'=s.id
                AND s.recorded_binding_originals->>'review'={_REVIEW_HASH}
        ), selected AS (
            SELECT b FROM target, jsonb_array_elements(original->'bindings') b
            JOIN jsonb_to_recordset(CAST(:groups AS jsonb)) AS x(run text,generation text)
                ON b->>'run'=x.run AND b->>'generation' IS NOT DISTINCT FROM x.generation
        ), matched AS (
            SELECT coalesce(jsonb_agg(b ORDER BY b->>'run',b->>'generation'),'[]') AS members FROM selected
        )
        SELECT encode(sha256(convert_to(jsonb_build_array('recorded-share-bindings-v1',
            CAST(:share AS varchar),
            original->'review',members)::text,'UTF8')),'hex') FROM target, matched
        WHERE members=(SELECT jsonb_agg(g ORDER BY g->>'run',g->>'generation')
                       FROM jsonb_array_elements(CAST(:groups AS jsonb)) g)
    """),
        {
            "share": row.id,
            "revision": row.revision,
            "tenant": row.tenant_id,
            "owner": row.owner_subject,
            "thread": row.thread_id,
            "groups": json.dumps(list(groups.values())),
        },
    )
    if result is None:
        raise recorded_unavailable()
    return result
