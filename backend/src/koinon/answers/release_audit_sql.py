# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Frozen SQL for revision 0073. Later changes require a forward migration."""

# The existing tables and their write guards belong to the isolated, non-login proof owner.
# Only these three functions are granted to the maintenance process.
ENTRYPOINTS = (
    "koinon_begin_release_audit(text,text,integer)",
    "koinon_page_release_audit(text,text,integer,integer)",
    "koinon_finish_release_audit(text,text,integer)",
)

CLAIM_VALUE = """
CREATE FUNCTION public.koinon_release_audit_claim_value(a public.koinon_release_coverage_audits)
RETURNS jsonb LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $$
 SELECT to_jsonb(a)-ARRAY['exhausted','processed','unresolved_count','issued_at']
$$
"""

BEGIN = """
CREATE FUNCTION public.koinon_begin_release_audit(job text, token text, expected integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET TimeZone='UTC' AS
 $$
DECLARE j public.koinon_answer_release_projection_jobs%ROWTYPE;
 a public.koinon_release_coverage_audits%ROWTYPE; epoch_key text; schema_key text; integrity bigint;
 high record;
BEGIN
 integrity:=public.koinon_lock_release_integrity(true);
 SELECT * INTO j FROM public.koinon_answer_release_projection_jobs WHERE job_id=job AND
  projection_version=1;
 IF NOT FOUND OR j.claim_token IS DISTINCT FROM token OR j.revision IS DISTINCT FROM expected THEN
  RAISE EXCEPTION 'stale projection claim' USING ERRCODE='P5504'; END IF;
 SELECT e.epoch,e.schema_identity INTO epoch_key,schema_key
 FROM public.koinon_answer_release_coverage_jobs c JOIN public.koinon_answer_release_coverage_epochs e
 ON e.projection_version=c.projection_version AND e.epoch=c.coverage_epoch AND e.proof_required
 WHERE c.job_id=job AND c.projection_version=1 FOR SHARE OF e NOWAIT;
 IF NOT FOUND OR j.state<>'complete' OR EXISTS(SELECT FROM
  public.koinon_answer_release_projection_retries
  WHERE job_id=job AND projection_version=1) THEN RETURN NULL; END IF;
 SELECT * INTO a FROM public.koinon_release_coverage_audits WHERE job_id=job FOR UPDATE NOWAIT;
 IF FOUND AND (a.coverage_epoch,a.schema_sha256,a.integrity_revision,a.tenant_id)
   IS NOT DISTINCT FROM (epoch_key,schema_key,integrity,j.tenant_id) THEN
  UPDATE public.koinon_release_coverage_audits SET audit_token=gen_random_uuid()::text,
   revision=revision+1,claim_until=clock_timestamp()+interval '30 seconds'
   WHERE job_id=job RETURNING * INTO a;
 ELSE
  DELETE FROM public.koinon_release_audit_unresolved WHERE job_id=job;
  DELETE FROM public.koinon_release_coverage_audits WHERE job_id=job;
  -- Scan one indexed global page before selecting the tenant.
  SELECT r.created_at,r.id INTO high FROM public.koinon_chat_tool_results r WHERE r.kind='answer_release'
   ORDER BY r.created_at DESC,r.id DESC LIMIT 1;
  INSERT INTO public.koinon_release_coverage_audits(job_id,audit_id,audit_token,revision,claim_until,
   tenant_id,coverage_epoch,schema_sha256,integrity_revision,high_water_created_at,high_water_release_id,
   cursor_created_at,cursor_release_id,exhausted,processed,unresolved_count)
   VALUES(job,gen_random_uuid()::text,gen_random_uuid()::text,1,clock_timestamp()+interval '30 seconds',
   j.tenant_id,epoch_key,schema_key,integrity,high.created_at,high.id,NULL,NULL,high.id IS NULL,0,0)
   RETURNING * INTO a;
 END IF;
 RETURN public.koinon_release_audit_claim_value(a);
END $$
"""

LOAD_CLAIM = """
CREATE FUNCTION public.koinon_lock_release_audit(job text, token text, expected integer)
RETURNS public.koinon_release_coverage_audits LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE a public.koinon_release_coverage_audits%ROWTYPE;
BEGIN
 SELECT * INTO a FROM public.koinon_release_coverage_audits WHERE job_id=job FOR UPDATE NOWAIT;
 IF NOT FOUND OR a.audit_token IS DISTINCT FROM token OR a.revision IS DISTINCT FROM expected
  OR a.claim_until<=clock_timestamp() THEN RAISE EXCEPTION 'stale audit claim' USING ERRCODE='P5504';
   END IF;
 IF NOT EXISTS(SELECT FROM public.koinon_answer_release_coverage_epochs e
  JOIN public.koinon_answer_release_coverage_jobs c ON c.coverage_epoch=e.epoch AND
   c.projection_version=1
  JOIN public.koinon_answer_release_projection_jobs j ON j.job_id=c.job_id AND j.projection_version=1
  WHERE e.projection_version=1 AND e.proof_required AND e.epoch=a.coverage_epoch
  AND e.schema_identity=a.schema_sha256 AND c.job_id=job AND j.state='complete'
  AND j.tenant_id IS NOT DISTINCT FROM a.tenant_id FOR SHARE OF e NOWAIT) THEN
  RAISE EXCEPTION 'cutover or scope changed' USING ERRCODE='P5504'; END IF;
 RETURN a;
END $$
"""

# Audit protected material in one set per page. An immutable memory attestation was
# verified at publication. Rebuild its stored child seal and match every mutable
# input to the native fingerprints produced by that original verifier.
VERIFY_MEMORY = """
CREATE FUNCTION public.koinon_audit_exact_memory(keys text[]) RETURNS SETOF text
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
 SELECT h.release_result_id FROM headers h
 LEFT JOIN public.koinon_answer_memory_manifests m USING(release_result_id,release_projection_version,
  memory_projection_version)
 LEFT JOIN public.koinon_chat_memory_manifests live ON live.generation_id=h.generation_id
 LEFT JOIN dependencies d ON d.release_result_id=h.release_result_id
 LEFT JOIN turns t ON t.release_result_id=h.release_result_id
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
  jsonb_build_object('release_id',h.release_result_id,'answer_state_sha256',encode(h.answer_state_sha256,
   'hex'),
   'memory_projection_version',1,'state',h.state,
   'manifest',to_jsonb(m)-ARRAY['release_result_id','release_projection_version',
    'memory_projection_version'],
   'dependencies',coalesce(d.items,'[]'),'turns',coalesce(t.items,'[]')))
$$
"""

# Bound both identity fan-out and the total material before comparisons/hash aggregation.
BUDGET = """
CREATE FUNCTION public.koinon_release_audit_budget(keys text[]) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 WITH answers AS MATERIALIZED (
  SELECT r.id,r.run_id FROM public.koinon_chat_tool_results r WHERE r.id=ANY(keys)
 ), dependencies AS MATERIALIZED (
  SELECT d.* FROM public.koinon_answer_memory_dependencies d WHERE d.release_result_id=ANY(keys)
  AND d.release_projection_version=1 AND d.memory_projection_version=1 LIMIT 201
 ), pin_ids AS MATERIALIZED (
  SELECT DISTINCT p.id FROM public.koinon_answer_memory_pins p WHERE p.release_result_id=ANY(keys)
  AND p.release_projection_version=1 AND p.memory_projection_version=1 LIMIT 2001
 ), runs AS MATERIALIZED (
  SELECT run_id FROM answers UNION SELECT run_id FROM dependencies
 ), result_ids AS MATERIALIZED (
  SELECT id FROM (SELECT r.id FROM public.koinon_chat_tool_results r
   JOIN (SELECT DISTINCT run_id FROM answers) a USING(run_id) LIMIT 2001) bounded
  UNION SELECT id FROM pin_ids UNION SELECT generation_id FROM dependencies WHERE generation_id IS NOT
   NULL
 ), generation_ids AS MATERIALIZED (
  SELECT generation_id FROM dependencies UNION SELECT generation_id FROM
   public.koinon_answer_release_proofs
  WHERE release_result_id=ANY(keys) AND projection_version=1
 ), messages AS MATERIALIZED (
  SELECT unnest(ARRAY[u.message_id,u.user_message_id]) AS id FROM public.koinon_chat_runs u JOIN runs ON
   u.id=runs.run_id
  UNION SELECT unnest(ARRAY[d.answer_message_id,d.user_message_id]) FROM dependencies d
 ), events AS MATERIALIZED (
  SELECT e.id FROM public.koinon_chat_events e JOIN (SELECT DISTINCT run_id FROM answers) a
   USING(run_id) LIMIT 10001
 ), sources AS MATERIALIZED (
  SELECT s.source_reference_id FROM public.koinon_answer_release_proof_sources s
  WHERE s.release_result_id=ANY(keys) AND s.projection_version=1 LIMIT 501
 )
 SELECT CASE WHEN (SELECT count(*) FROM dependencies)>200 OR (SELECT count(*) FROM runs)>200
  OR (SELECT count(*) FROM messages)>400 OR (SELECT count(*) FROM sources)>500
  OR (SELECT count(*) FROM events)>10000 OR (SELECT count(*) FROM result_ids)>2000 THEN false
 ELSE (SELECT coalesce(sum(octet_length(r.payload::text)),0) FROM result_ids i JOIN
  public.koinon_chat_tool_results r USING(id))
  +(SELECT coalesce(sum(octet_length(to_jsonb(m)::text)),0) FROM messages i JOIN
   public.koinon_chat_messages m USING(id))
  +(SELECT coalesce(sum(octet_length(m.manifest_json::text)),0) FROM generation_ids i JOIN
   public.koinon_chat_memory_manifests m USING(generation_id))
  +(SELECT coalesce(sum(coalesce(octet_length(u.scope::text),
   0)+coalesce(octet_length(u.reader_source_selection::text),0)),0)
    FROM runs JOIN public.koinon_chat_runs u ON u.id=runs.run_id)
  +(SELECT coalesce(sum(octet_length(e.data::text)),0) FROM events i JOIN public.koinon_chat_events e
   USING(id))
  <=33554432 END
$$
"""

PAGE = """
CREATE FUNCTION public.koinon_page_release_audit(job text, token text, expected integer, batch_limit
 integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET TimeZone='UTC' AS
 $$
DECLARE a public.koinon_release_coverage_audits%ROWTYPE; integrity bigint; page_keys text[]; keys text[];
 last_at timestamptz; last_id text; missing text[]:='{}'; inspected integer:=0; reason text:='pending';
 safe boolean;
BEGIN
 IF batch_limit IS NULL OR batch_limit NOT BETWEEN 1 AND 25 THEN
  RAISE EXCEPTION 'audit page bound' USING ERRCODE='P5501'; END IF;
 integrity:=public.koinon_lock_release_integrity(true);
 a:=public.koinon_lock_release_audit(job,token,expected);
 IF a.integrity_revision<>integrity THEN reason:='integrity_changed';
 ELSIF a.unresolved_count>0 THEN
  SELECT array_agg(release_id ORDER BY release_id) INTO missing FROM
   (SELECT release_id FROM public.koinon_release_audit_unresolved WHERE job_id=job ORDER BY release_id
    LIMIT 25) sample;
  reason:='unresolved';
 ELSIF NOT a.exhausted THEN
  LOOP
   -- Bounds match the partial release index, including its tie-breaking identifier.
   SELECT array_agg(id ORDER BY created_at,id) INTO page_keys FROM (
    SELECT id,created_at FROM public.koinon_chat_tool_results WHERE kind='answer_release'
     AND (created_at,id)>(coalesce(a.cursor_created_at,'-infinity'::timestamptz),
      coalesce(a.cursor_release_id,''))
     AND (created_at,id)<=(a.high_water_created_at,a.high_water_release_id)
     ORDER BY created_at,id LIMIT batch_limit) page;
   IF page_keys IS NULL THEN RAISE EXCEPTION 'audit high water disappeared' USING ERRCODE='P5504'; END
    IF;
   SELECT coalesce(array_agg(r.id ORDER BY r.created_at,r.id),'{}') INTO keys
   FROM unnest(page_keys) k JOIN public.koinon_chat_tool_results r ON r.id=k
   JOIN public.koinon_chat_runs u ON u.id=r.run_id WHERE a.tenant_id IS NULL OR u.tenant_id=a.tenant_id;
   safe:=public.koinon_release_audit_budget(keys);
   EXIT WHEN safe OR batch_limit=1;
   batch_limit:=greatest(batch_limit/2,1);
  END LOOP;
  inspected:=cardinality(keys);
  IF safe THEN
   WITH page AS MATERIALIZED (
    SELECT r.id,r.created_at,r.run_id,u.tenant_id,u.message_id,u.thread_id,t.subject
    FROM unnest(keys) k JOIN public.koinon_chat_tool_results r ON r.id=k
    JOIN public.koinon_chat_runs u ON u.id=r.run_id JOIN public.koinon_chat_threads t ON t.id=u.thread_id
   ), requests AS (
    SELECT coalesce(jsonb_agg(jsonb_build_object('release_result_id',id,'tenant_id',tenant_id,'run_id',
     run_id,
     'thread_id',thread_id,'message_id',message_id,'owner_subject',subject,'projection_version',1)),
      '[]') AS body
    FROM page
   ), exact AS MATERIALIZED (
    SELECT v->'header'->>'release_result_id' AS id FROM requests,
     LATERAL public.koinon_compare_release_context(requests.body) v
   ), proven AS (
    SELECT id FROM exact JOIN public.koinon_audit_exact_memory(keys) m ON m=exact.id
   ), classified AS MATERIALIZED (
    SELECT p.*,c.native_sha256 FROM page p JOIN public.koinon_answer_release_projection_classifications c
     ON c.release_result_id=p.id AND c.projection_version=1 AND c.job_id=job AND
      c.coverage_epoch=a.coverage_epoch
     AND c.tenant_id=p.tenant_id AND c.run_id=p.run_id AND c.created_at=p.created_at AND
      c.outcome='invalid'
   ), classification_runs AS MATERIALIZED (
    SELECT DISTINCT u.id,u.tenant_id,u.thread_id,t.subject,t.tenant_id AS thread_tenant,
     u.message_id,u.user_message_id,u.reader_source_selection::text AS selection
    FROM classified c JOIN public.koinon_chat_runs u ON u.id=c.run_id JOIN public.koinon_chat_threads t
     ON t.id=u.thread_id
   ), result_hashes AS (
    SELECT c.id,jsonb_agg(jsonb_build_array(r.id,r.kind,public.koinon_release_native_hash('pin',
     jsonb_build_array(r.id,r.run_id,r.kind,r.payload::text))) ORDER BY r.id) AS items
    FROM classification_runs c JOIN public.koinon_chat_tool_results r ON r.run_id=c.id GROUP BY c.id
   ), message_hashes AS (
    SELECT c.id,jsonb_agg(jsonb_build_array(m.id,m.thread_id,m.role,
     public.koinon_release_native_hash('message',
     jsonb_build_array(m.id,m.thread_id,m.role,m.text,m.citations::text,m.artifacts::text,
      m.answer_policy::text)))
     ORDER BY m.id) AS items FROM classification_runs c JOIN public.koinon_chat_messages m
     ON m.id IN(c.user_message_id,c.message_id) GROUP BY c.id
   ), event_data AS (
    SELECT c.id,jsonb_agg(jsonb_build_array(e.id,e.sequence,e.type,e.data::text) ORDER BY e.sequence,
     e.id) AS items
     FROM classification_runs c JOIN public.koinon_chat_events e ON e.run_id=c.id GROUP BY c.id
   ), terminal AS (
    SELECT p.id FROM classified p JOIN classification_runs c ON c.id=p.run_id
     LEFT JOIN result_hashes r ON r.id=c.id LEFT JOIN message_hashes m ON m.id=c.id LEFT JOIN event_data
      e ON e.id=c.id
     WHERE encode(p.native_sha256,'hex')=public.koinon_release_native_hash('classification',
      jsonb_build_array(c.id,c.tenant_id,c.thread_id,c.subject,c.thread_tenant,c.message_id,
       c.user_message_id,
       c.selection,r.items,m.items,e.items))
   )
   SELECT coalesce(array_agg(k ORDER BY k),'{}') INTO missing FROM unnest(keys) k
    WHERE NOT EXISTS(SELECT FROM proven WHERE id=k) AND NOT EXISTS(SELECT FROM terminal WHERE id=k);
  ELSE missing:=keys; END IF;
  IF cardinality(missing)>0 THEN
   INSERT INTO public.koinon_release_audit_unresolved(job_id,release_id,created_at,reason)
    SELECT job,r.id,r.created_at,CASE WHEN safe THEN 'unverified' ELSE 'oversize' END
    FROM unnest(missing) k JOIN public.koinon_chat_tool_results r ON r.id=k;
   UPDATE public.koinon_release_coverage_audits SET unresolved_count=cardinality(missing),
    revision=revision+1
    WHERE job_id=job RETURNING * INTO a;
   reason:='unresolved';
  ELSE
   SELECT r.created_at,r.id INTO STRICT last_at,last_id FROM public.koinon_chat_tool_results r
     WHERE r.id=page_keys[cardinality(page_keys)];
   UPDATE public.koinon_release_coverage_audits SET cursor_created_at=last_at,cursor_release_id=last_id,
    processed=processed+inspected,exhausted=(last_at,last_id)=(high_water_created_at,
     high_water_release_id),
    revision=revision+1 WHERE job_id=job RETURNING * INTO a;
  END IF;
 END IF;
 IF a.exhausted AND reason='pending' THEN reason:='ready'; END IF;
 RETURN jsonb_build_object('claim',public.koinon_release_audit_claim_value(a),'processed',inspected,
  'exhausted',a.exhausted AND reason='ready','unresolved_count',a.unresolved_count,
  'restart_required',reason='integrity_changed','reason',reason,'missing_release_ids',to_jsonb(missing));
END $$
"""

FINISH = """
CREATE FUNCTION public.koinon_finish_release_audit(job text, token text, expected integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET TimeZone='UTC' AS
 $$
DECLARE a public.koinon_release_coverage_audits%ROWTYPE; integrity bigint; tail record;
BEGIN
 integrity:=public.koinon_lock_release_integrity(true);
 a:=public.koinon_lock_release_audit(job,token,expected);
 SELECT r.created_at,r.id INTO tail FROM public.koinon_chat_tool_results r WHERE r.kind='answer_release'
  ORDER BY r.created_at DESC,r.id DESC LIMIT 1;
 IF NOT a.exhausted OR a.integrity_revision<>integrity OR a.unresolved_count<>0 OR
  (a.cursor_created_at,a.cursor_release_id) IS DISTINCT FROM (a.high_water_created_at,
   a.high_water_release_id)
  OR (tail.created_at,tail.id) IS DISTINCT FROM (a.high_water_created_at,a.high_water_release_id)
  OR EXISTS(SELECT FROM public.koinon_release_audit_unresolved WHERE job_id=job)
  OR EXISTS(SELECT FROM public.koinon_answer_release_projection_retries WHERE job_id=job AND
   projection_version=1)
  THEN RETURN NULL; END IF;
 UPDATE public.koinon_release_coverage_audits SET issued_at=coalesce(issued_at,clock_timestamp())
  WHERE job_id=job RETURNING * INTO a;
 RETURN (public.koinon_release_audit_claim_value(a)-ARRAY['audit_token','revision','claim_until'])
  ||jsonb_build_object('issued_at',a.issued_at);
END $$
"""

# The independent audit captures its own physical high water after discovery.
STATUS = """
CREATE OR REPLACE FUNCTION public.koinon_release_projection_coverage(job text)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE j public.koinon_answer_release_projection_jobs%ROWTYPE;
 audit public.koinon_release_coverage_audits%ROWTYPE; epoch text; current_epoch text;
 schema_key text; integrity bigint; pending integer; next_at timestamptz; missing text[];
BEGIN
 SELECT * INTO j FROM public.koinon_answer_release_projection_jobs
  WHERE job_id=job AND projection_version=1;
 IF NOT FOUND THEN RAISE EXCEPTION 'unknown coverage job' USING ERRCODE='P5504'; END IF;
 SELECT coverage_epoch INTO epoch FROM public.koinon_answer_release_coverage_jobs
  WHERE job_id=job AND projection_version=1;
 SELECT e.epoch,e.schema_identity INTO current_epoch,schema_key
  FROM public.koinon_answer_release_coverage_epochs e WHERE projection_version=1 AND proof_required;
 SELECT revision INTO integrity FROM public.koinon_release_integrity_revision WHERE id=1;
 SELECT * INTO audit FROM public.koinon_release_coverage_audits WHERE job_id=job;
 SELECT count(*),min(next_retry_at) INTO pending,next_at FROM (
  SELECT next_retry_at FROM public.koinon_answer_release_projection_retries
   WHERE job_id=job AND projection_version=1 LIMIT 1001) bounded;
 SELECT coalesce(array_agg(release_id ORDER BY release_id),'{}') INTO missing FROM (
  SELECT release_id FROM public.koinon_release_audit_unresolved
   WHERE job_id=job ORDER BY release_id LIMIT 26) bounded;
 RETURN jsonb_build_object('job_id',job,'coverage_epoch',epoch,
  'discovery_complete',j.state='complete','unresolved_count',least(pending,1000),
  'capacity_reached',pending>=1000,'next_retry_at',next_at,
  'ready',coalesce(epoch IS NOT NULL AND epoch=current_epoch AND j.state='complete' AND pending=0
   AND audit.issued_at IS NOT NULL AND audit.exhausted AND audit.unresolved_count=0
   AND cardinality(missing)=0 AND audit.coverage_epoch=epoch AND audit.schema_sha256=schema_key
   AND audit.integrity_revision=integrity AND audit.tenant_id IS NOT DISTINCT FROM j.tenant_id
   AND (audit.cursor_created_at,audit.cursor_release_id) IS NOT DISTINCT FROM
    (audit.high_water_created_at,audit.high_water_release_id),false),
  'missing_release_ids',to_jsonb(missing[1:25]),'more',cardinality(missing)>25);
END $$
"""
