# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Compare recorded answer and Memory identities within one bounded primary snapshot."""

from alembic import op
from koinon.answers.release_proof_guards import BATCH_CONTEXT_SQL

revision = "koinon_0077b_memory_context"
down_revision = "koinon_0077_memory_originals"


def private(signature, definition):
    op.execute(definition)
    op.execute(f"ALTER FUNCTION public.{signature} OWNER TO koinon_release_proof_owner")
    op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    private(
        "koinon_compare_answer_identities(jsonb)",
        BATCH_CONTEXT_SQL.replace(
            "koinon_compare_release_context(", "koinon_compare_answer_identities(", 1
        ),
    )
    private("koinon_exact_recorded_memory(text[])", EXACT_MEMORY)
    op.execute("""
        CREATE OR REPLACE FUNCTION public.koinon_audit_exact_memory(keys text[]) RETURNS SETOF text
        LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
            SELECT release_id FROM public.koinon_exact_recorded_memory(keys)
        $$
    """)
    op.execute(COMPARE)


def downgrade():
    raise RuntimeError("Repair forward to preserve recorded release evidence")


EXACT_MEMORY = """
CREATE FUNCTION public.koinon_exact_recorded_memory(keys text[]) RETURNS TABLE(release_id text, memory jsonb)
LANGUAGE sql STABLE SET search_path=pg_catalog,public SET TimeZone='UTC' AS $$
 WITH headers AS MATERIALIZED (
  SELECT h.*,p.generation_id FROM public.koinon_answer_memory_attestations h
  JOIN public.koinon_answer_release_proofs p ON p.release_result_id=h.release_result_id AND
   p.projection_version=1
  AND h.answer_state_sha256=p.state_sha256 WHERE h.release_result_id=ANY(keys)
  AND h.release_projection_version=1 AND h.memory_projection_version=1
 ), pin_sets AS MATERIALIZED (
  SELECT p.release_result_id,p.dependency_ordinal,
   jsonb_agg(to_jsonb(p)-ARRAY['release_result_id','release_projection_version',
    'memory_projection_version',
    'dependency_ordinal','ordinal'] ORDER BY p.ordinal) AS items,
   bool_and(r.id IS NOT NULL AND p.run_id=r.run_id AND p.kind=r.kind AND p.native_sha256=
    public.koinon_release_native_hash('memory-pin-v1',jsonb_build_array(p.id,r.id,r.run_id,r.kind,
     r.payload::text)))
    AS valid
  FROM headers h JOIN public.koinon_answer_memory_pins p
  USING(release_result_id,release_projection_version,memory_projection_version)
  LEFT JOIN public.koinon_chat_tool_results r ON r.id=p.id GROUP BY p.release_result_id,
   p.dependency_ordinal
 ), dependencies AS MATERIALIZED (
  SELECT d.release_result_id,jsonb_agg((to_jsonb(d)-ARRAY['release_result_id',
   'release_projection_version',
   'memory_projection_version'])||jsonb_build_object('result_pins',coalesce(p.items,'[]')) ORDER BY
    d.ordinal)
   AS items,bool_and(coalesce(p.valid,true) AND
    d.native_sha256=public.koinon_release_native_hash('memory-dependency-v1',
   jsonb_build_array(d.run_id,u.id,u.tenant_id,u.thread_id,u.user_message_id,u.message_id,u.scope::text,
    a.id,a.thread_id,a.role,a.text,b.id,b.thread_id,b.role,b.text,
    g.id,g.run_id,g.kind,g.payload::text,g.created_at,
    dm.id,dm.generation_id,dm.run_id,dm.tenant_id,dm.subject,dm.thread_id,dm.folder_id,
    dm.policy_version,dm.start_sequence,dm.scope_sha256,dm.manifest_sha256,dm.manifest_json::text))) AS
     valid
  FROM headers h JOIN public.koinon_answer_memory_dependencies d
  USING(release_result_id,release_projection_version,memory_projection_version)
  LEFT JOIN pin_sets p ON p.release_result_id=d.release_result_id AND p.dependency_ordinal=d.ordinal
  LEFT JOIN public.koinon_chat_runs u ON u.id=d.run_id
  LEFT JOIN public.koinon_chat_messages a ON a.id=d.user_message_id
  LEFT JOIN public.koinon_chat_messages b ON b.id=d.answer_message_id
  LEFT JOIN public.koinon_chat_tool_results g ON g.id=d.generation_id
  LEFT JOIN public.koinon_chat_memory_manifests dm ON dm.generation_id=d.generation_id GROUP BY
   d.release_result_id
 ), turns AS (
  SELECT t.release_result_id,jsonb_agg(t.dependency_ordinal ORDER BY t.ordinal) AS items
  FROM headers JOIN public.koinon_answer_memory_turns t USING(release_result_id,
   release_projection_version,
    memory_projection_version) GROUP BY t.release_result_id
 )
 SELECT h.release_result_id, material.identity || jsonb_build_object('native_state_sha256',encode(h.native_state_sha256,'hex')) FROM headers h
 LEFT JOIN public.koinon_answer_memory_manifests m USING(release_result_id,release_projection_version,
  memory_projection_version)
 LEFT JOIN public.koinon_chat_memory_manifests live ON live.generation_id=h.generation_id
 LEFT JOIN dependencies d ON d.release_result_id=h.release_result_id
 LEFT JOIN turns t ON t.release_result_id=h.release_result_id
 CROSS JOIN LATERAL (SELECT jsonb_build_object('release_id',h.release_result_id,'answer_state_sha256',encode(h.answer_state_sha256,
   'hex'),
   'memory_projection_version',1,'state',h.state,
   'manifest',to_jsonb(m)-ARRAY['release_result_id','release_projection_version',
    'memory_projection_version'],
   'dependencies',coalesce(d.items,'[]'),'turns',coalesce(t.items,'[]')) AS identity) material
 WHERE coalesce(d.valid,true) AND CASE h.state
  WHEN 'generation_free' THEN h.generation_id IS NULL AND m.id IS NULL AND live.id IS NULL
  WHEN 'manifest_absent' THEN h.generation_id IS NOT NULL AND m.id IS NULL AND live.id IS NULL
  WHEN 'manifest_present' THEN m.id=live.id AND
   m.native_sha256=public.koinon_release_native_hash('memory-manifest-v1',
    jsonb_build_array(live.id,live.generation_id,live.run_id,live.tenant_id,live.subject,live.thread_id,
     live.folder_id,
     live.policy_version,live.start_sequence,live.scope_sha256,live.manifest_sha256,
      live.manifest_json::text))
  ELSE false END AND encode(h.native_state_sha256,
   'hex')=public.koinon_release_native_hash('memory-state-v1',
  material.identity)
$$
"""

COMPARE = """
CREATE OR REPLACE FUNCTION public.koinon_compare_release_context(requests jsonb)
RETURNS SETOF jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog SET TimeZone='UTC' AS $$
DECLARE keys text[]; admitted jsonb; result jsonb; environment jsonb;
BEGIN
 IF jsonb_typeof(requests) IS DISTINCT FROM 'array' OR octet_length(requests::text)>4194304
    OR jsonb_array_length(requests)>200 THEN
    RAISE EXCEPTION 'request identity bound' USING ERRCODE='P5501'; END IF;
 IF (SELECT count(DISTINCT value->>'release_result_id') FROM jsonb_array_elements(requests))
    <>jsonb_array_length(requests) THEN
    RAISE EXCEPTION 'duplicate release request' USING ERRCODE='P5501'; END IF;
 SELECT array_agg(p.release_result_id),jsonb_agg(q) INTO keys,admitted
 FROM jsonb_array_elements(requests) q
 JOIN public.koinon_answer_release_proofs p ON (p.release_result_id,p.tenant_id,p.owner_subject,
   p.thread_id,p.run_id,p.message_id,p.projection_version::text)=(q->>'release_result_id',q->>'tenant_id',
   q->>'owner_subject',q->>'thread_id',q->>'run_id',q->>'message_id',q->>'projection_version')
 WHERE p.projection_version=1;
 IF keys IS NULL THEN RETURN; END IF;
 IF NOT public.koinon_release_audit_budget(keys) THEN
    RAISE EXCEPTION 'recorded memory batch bound' USING ERRCODE='P5501'; END IF;
 environment:=requests->0->'memory_environment';
 IF EXISTS(SELECT FROM jsonb_array_elements(requests) q
           WHERE q->'memory_environment' IS DISTINCT FROM environment) THEN
    RAISE EXCEPTION 'inconsistent memory environment' USING ERRCODE='P5501'; END IF;
 WITH answers AS MATERIALIZED (
    SELECT a AS proof,a->'header'->>'release_result_id' AS id FROM public.koinon_compare_answer_identities(admitted) a
 ), memories AS MATERIALIZED (
    SELECT * FROM public.koinon_exact_recorded_memory(ARRAY(SELECT id FROM answers))
 ), originals AS MATERIALIZED (
    SELECT o.* FROM public.koinon_matching_memory_originals(
      (SELECT coalesce(jsonb_agg(memory),'[]') FROM memories),
      environment->>'deployment',(environment->>'managed')::boolean,environment->>'issuer') o
 ), identities AS (
    SELECT a.proof || CASE WHEN m.release_id IS NULL THEN '{}'::jsonb ELSE
      jsonb_build_object('memory',m.memory,'memory_branch',b.branch,'memory_origin',
        CASE WHEN environment IS NOT NULL THEN o.memory_origin END,
        'memory_attachments',coalesce(o.memory_attachments,'[]'),
        'branch_native_sha256',public.koinon_release_native_hash('recorded-memory-branch-v1',
          jsonb_build_array(a.proof->'header'->'active_selector_sha256',g.id,
            g.payload#>>'{generation,status}',b.branch))) END AS identity
    FROM answers a LEFT JOIN memories m ON m.release_id=a.id
    LEFT JOIN originals o ON o.release_id=a.id
    LEFT JOIN public.koinon_chat_tool_results g ON g.id=a.proof->'header'->>'generation_id'
    CROSS JOIN LATERAL (SELECT CASE WHEN m.memory->>'state'<>'manifest_present' THEN 'none'
        WHEN g.payload#>>'{generation,status}'='started' THEN 'active' ELSE 'historical' END AS branch) b
 ), sized AS MATERIALIZED (SELECT identity,octet_length(identity::text) AS bytes FROM identities)
 SELECT CASE WHEN (SELECT coalesce(sum(bytes+2),0)+2 FROM sized)<=4194304
    THEN (SELECT coalesce(jsonb_agg(identity),'[]') FROM sized) END INTO result;
 IF result IS NULL THEN RAISE EXCEPTION 'recorded identity output bound' USING ERRCODE='P5501'; END IF;
 RETURN QUERY SELECT value FROM jsonb_array_elements(result);
END $$
"""
