# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Compare each distinct remembered native identity once, preserving per-release membership."""

DEDUPLICATED_EXACT_MEMORY = """
CREATE OR REPLACE FUNCTION public.koinon_exact_recorded_memory(keys text[])
RETURNS TABLE(release_id text, memory jsonb)
LANGUAGE sql STABLE SET search_path=pg_catalog,public SET TimeZone='UTC' AS $$
 WITH headers AS MATERIALIZED (
  SELECT h.*,p.generation_id FROM public.koinon_answer_memory_attestations h
  JOIN public.koinon_answer_release_proofs p ON p.release_result_id=h.release_result_id AND
   p.projection_version=1
  AND h.answer_state_sha256=p.state_sha256 WHERE h.release_result_id=ANY(keys)
  AND h.release_projection_version=1 AND h.memory_projection_version=1

 ), pin_members AS MATERIALIZED (
  SELECT p.* FROM headers h JOIN public.koinon_answer_memory_pins p
    USING(release_result_id,release_projection_version,memory_projection_version)
 ), pin_hashes AS MATERIALIZED (
  SELECT r.id,r.run_id,r.kind,public.koinon_release_native_hash('memory-pin-v1',
    jsonb_build_array(r.id,r.id,r.run_id,r.kind,r.payload::text)) AS digest
  FROM (SELECT DISTINCT id FROM pin_members) selected
  JOIN public.koinon_chat_tool_results r USING(id)
 ), pin_sets AS MATERIALIZED (
  SELECT p.release_result_id,p.dependency_ordinal,
    jsonb_agg(to_jsonb(p)-ARRAY['release_result_id','release_projection_version',
      'memory_projection_version','dependency_ordinal','ordinal'] ORDER BY p.ordinal) AS items,
    bool_and(coalesce(p.run_id=v.run_id AND p.kind=v.kind AND p.native_sha256=v.digest,false)) AS valid
  FROM pin_members p LEFT JOIN pin_hashes v USING(id)
  GROUP BY p.release_result_id,p.dependency_ordinal
 ), dependency_members AS MATERIALIZED (
  SELECT d.* FROM headers h JOIN public.koinon_answer_memory_dependencies d
    USING(release_result_id,release_projection_version,memory_projection_version)
 ), dependency_hashes AS MATERIALIZED (
  SELECT k.*,public.koinon_release_native_hash('memory-dependency-v1',jsonb_build_array(
    k.run_id,u.id,u.tenant_id,u.thread_id,u.user_message_id,u.message_id,u.scope::text,
    a.id,a.thread_id,a.role,a.text,b.id,b.thread_id,b.role,b.text,
    g.id,g.run_id,g.kind,g.payload::text,g.created_at,
    dm.id,dm.generation_id,dm.run_id,dm.tenant_id,dm.subject,dm.thread_id,dm.folder_id,
    dm.policy_version,dm.start_sequence,dm.scope_sha256,dm.manifest_sha256,dm.manifest_json::text
  )) AS digest
  FROM (SELECT DISTINCT run_id,user_message_id,answer_message_id,generation_id FROM dependency_members) k
  LEFT JOIN public.koinon_chat_runs u ON u.id=k.run_id
  LEFT JOIN public.koinon_chat_messages a ON a.id=k.user_message_id
  LEFT JOIN public.koinon_chat_messages b ON b.id=k.answer_message_id
  LEFT JOIN public.koinon_chat_tool_results g ON g.id=k.generation_id
  LEFT JOIN public.koinon_chat_memory_manifests dm ON dm.generation_id=k.generation_id
 ), dependencies AS MATERIALIZED (
  SELECT d.release_result_id,
    jsonb_agg((to_jsonb(d)-ARRAY['release_result_id','release_projection_version',
      'memory_projection_version'])
      ||jsonb_build_object('result_pins',coalesce(p.items,'[]')) ORDER BY d.ordinal) AS items,
    bool_and(coalesce(p.valid,true) AND coalesce(d.native_sha256=v.digest,false)) AS valid
  FROM dependency_members d JOIN dependency_hashes v
    ON (v.run_id,v.user_message_id,v.answer_message_id)=(d.run_id,d.user_message_id,d.answer_message_id)
    AND v.generation_id IS NOT DISTINCT FROM d.generation_id
  LEFT JOIN pin_sets p ON p.release_result_id=d.release_result_id AND p.dependency_ordinal=d.ordinal
  GROUP BY d.release_result_id
 ), turns AS (
  SELECT t.release_result_id,jsonb_agg(t.dependency_ordinal ORDER BY t.ordinal) AS items
  FROM headers JOIN public.koinon_answer_memory_turns t USING(release_result_id,
   release_projection_version,
    memory_projection_version) GROUP BY t.release_result_id
 )
 SELECT h.release_result_id, material.identity || jsonb_build_object('native_state_sha256',
  encode(h.native_state_sha256,'hex')) FROM headers h
 LEFT JOIN public.koinon_answer_memory_manifests m USING(release_result_id,release_projection_version,
  memory_projection_version)
 LEFT JOIN public.koinon_chat_memory_manifests live ON live.generation_id=h.generation_id
 LEFT JOIN dependencies d ON d.release_result_id=h.release_result_id
 LEFT JOIN turns t ON t.release_result_id=h.release_result_id
 CROSS JOIN LATERAL (SELECT jsonb_build_object('release_id',h.release_result_id,
   'answer_state_sha256',encode(h.answer_state_sha256,'hex'),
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
