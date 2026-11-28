# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL derived identity attestations and restricted writer boundaries.

SQL fingerprints preserve stored JSON text. They deliberately do not implement
the Python canonical verifier. EXECUTE possession is a trusted process boundary.
"""

OWNER = "koinon_release_proof_owner"
TABLE_NAMES = (
    "koinon_answer_release_proofs",
    "koinon_answer_release_proof_pins",
    "koinon_answer_release_proof_sources",
    "koinon_answer_release_projection_jobs",
)

HASH_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_release_native_hash(domain text, fields jsonb)
RETURNS text LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
SET search_path=pg_catalog,public AS $$
 SELECT
  encode(sha256(convert_to(jsonb_build_array('release-proof-v1',domain,fields)::text,'UTF8')),'hex')
$$
"""

SOURCE_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_release_source_identity(s jsonb)
RETURNS jsonb LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
SET search_path=pg_catalog,public AS $$
 SELECT jsonb_build_object(
  'source_reference_id',s->'id','kind',s->'kind','asset_id',s->'asset_id',
  'source_id',s->'source_id','source_version_id',s->'source_version_id',
  'extraction_id',s->'extraction_id','source_part_id',s->'source_part_id',
  'source_part_sha256',s->'source_part_sha256','used_revision',s->'used_revision',
  'recorded_page',s->'recorded_page','page_basis',s->'page_basis',
  'knowledge_item_id',s->'knowledge_item_id','knowledge_version_id',s->'knowledge_version_id',
  'knowledge_version',s->'knowledge_version','snapshot_id',s->'snapshot_id')
$$
"""

_CAPTURE_BODY = r"""
CREATE OR REPLACE FUNCTION public.koinon_capture_release_proof(release_id text)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE
 r public.koinon_chat_tool_results%ROWTYPE;
 u public.koinon_chat_runs%ROWTYPE;
 m public.koinon_chat_messages%ROWTYPE;
 t public.koinon_chat_threads%ROWTYPE;
 g record; p record; s record; occurrence record;
 receipt jsonb; pin jsonb; ref jsonb; manifest jsonb; identity jsonb;
 pins jsonb := '[]'; sources jsonb := '[]'; supports jsonb;
 selector jsonb; header jsonb; state jsonb; reset_at bigint; has_reset boolean;
 generation_id text; generation_seq bigint; generation_at timestamptz;
 complete boolean := true; n bigint; byte_count bigint; supported boolean;
BEGIN
 SELECT * INTO r FROM public.koinon_chat_tool_results WHERE id=release_id AND kind='answer_release';
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT * INTO u FROM public.koinon_chat_runs WHERE id=r.run_id;
 SELECT * INTO t FROM public.koinon_chat_threads WHERE id=u.thread_id;
 SELECT * INTO m FROM public.koinon_chat_messages WHERE id=u.message_id;
 IF t.tenant_id IS DISTINCT FROM u.tenant_id OR m.thread_id IS DISTINCT FROM t.id OR m.role<>'assistant'
 OR NOT EXISTS (SELECT FROM public.koinon_chat_messages WHERE id=u.user_message_id AND thread_id=t.id AND
  role='user')
 THEN RETURN NULL; END IF;
 SELECT count(*) INTO n FROM (SELECT id FROM public.koinon_chat_tool_results WHERE run_id=u.id LIMIT
  2001) bounded;
 IF n>2000 THEN RAISE EXCEPTION 'result identity bound' USING ERRCODE='P5501'; END IF;
 SELECT count(*) INTO n FROM (SELECT id FROM public.koinon_chat_events WHERE run_id=u.id LIMIT 10001)
  bounded;
 IF n>10000 THEN RAISE EXCEPTION 'event identity bound' USING ERRCODE='P5501'; END IF;
 -- Size is measured without transferring or parsing protected values in Python.
 SELECT coalesce(sum(octet_length(payload::text)),0) INTO byte_count
 FROM public.koinon_chat_tool_results WHERE run_id=u.id;
 byte_count := byte_count + octet_length(coalesce(m.text,''))
   + octet_length(coalesce(m.citations::text,'')) + octet_length(coalesce(m.artifacts::text,''))
   + octet_length(coalesce(m.answer_policy::text,''));
 IF byte_count>16777216 THEN RAISE EXCEPTION 'protected byte bound' USING ERRCODE='P5501'; END IF;
 receipt := r.payload::jsonb->'release';
 IF jsonb_typeof(receipt)<>'object' OR receipt->>'run_id' IS DISTINCT FROM u.id
 OR receipt->>'message_id' IS DISTINCT FROM m.id OR receipt->>'tenant_id' IS DISTINCT FROM t.tenant_id
 OR receipt->>'policy_version' NOT IN ('knowledge-only-v1','knowledge-only-v2')
 OR receipt->>'outcome' NOT IN ('grounded','refused','review_required','product_help')
 OR (r.payload->>'seal_sha256') !~ '^[a-f0-9]{64}$'
 OR jsonb_typeof(receipt->'result_pins')<>'array' OR jsonb_typeof(receipt->'source_refs')<>'array'
 THEN RETURN NULL; END IF;
 IF jsonb_array_length(receipt->'result_pins')>100 OR jsonb_array_length(receipt->'source_refs')>500
 THEN RAISE EXCEPTION 'receipt identity bound' USING ERRCODE='P5501'; END IF;
 SELECT max(sequence),count(*)>0 INTO reset_at,has_reset FROM public.koinon_chat_events
 WHERE run_id=u.id AND type='message_reset';
 reset_at:=coalesce(reset_at,0);
 IF (r.payload->>'reset_sequence')::bigint IS DISTINCT FROM reset_at
 OR (receipt->>'publication_sequence')::bigint<=reset_at THEN RETURN NULL; END IF;
 SELECT id,(payload->'generation'->>'start_sequence')::bigint AS seq,created_at INTO g
 FROM public.koinon_chat_tool_results WHERE run_id=u.id AND kind='generation'
 AND (NOT has_reset OR (payload->'generation'->>'start_sequence')::bigint>=reset_at)
 ORDER BY (payload->'generation'->>'start_sequence')::bigint DESC,created_at DESC LIMIT 1;
 IF FOUND THEN
  generation_id:=g.id; generation_seq:=g.seq; generation_at:=g.created_at;
  SELECT count(*) INTO n FROM public.koinon_chat_tool_results WHERE run_id=u.id AND kind='generation'
   AND (payload->'generation'->>'start_sequence')::bigint=g.seq AND created_at=g.created_at;
  IF n<>1 THEN RAISE EXCEPTION 'ambiguous generation selector' USING ERRCODE='P5502'; END IF;
 END IF;
 IF receipt->>'generation_id' IS DISTINCT FROM generation_id
 OR r.payload->>'generation_id' IS DISTINCT FROM generation_id THEN RETURN NULL; END IF;
 IF jsonb_typeof(coalesce(m.artifacts::jsonb,'[]'))<>'array' THEN RETURN NULL; END IF;
 SELECT jsonb_build_array(reset_at,generation_id,generation_seq,generation_at,
    coalesce((SELECT jsonb_agg(jsonb_build_array(a->>'id',a->>'run_id') ORDER BY a->>'id',a->>'run_id')
       FROM jsonb_array_elements(coalesce(m.artifacts::jsonb,'[]')) a),'[]'),
    coalesce(jsonb_agg(jsonb_build_array(id,kind,payload->>'generation_id',
      CASE WHEN kind='generation' THEN payload->'generation'->>'start_sequence' END,
      CASE WHEN kind='generation' THEN created_at END) ORDER BY id),'[]')) INTO selector
 FROM public.koinon_chat_tool_results WHERE run_id=u.id;
 FOR pin IN SELECT value FROM jsonb_array_elements(receipt->'result_pins') ORDER BY value->>'id' LOOP
  IF NOT (pin->>'sha256' ~ '^[a-f0-9]{64}$') OR length(pin->>'id') NOT BETWEEN 1 AND 64
   OR EXISTS (SELECT FROM jsonb_array_elements(pins) x WHERE x->>'result_id'=pin->>'id') THEN RETURN
  NULL; END IF;
  SELECT * INTO p FROM public.koinon_chat_tool_results WHERE id=pin->>'id' AND run_id=u.id;
  IF NOT FOUND OR p.kind='answer_release' THEN RETURN NULL; END IF;
  IF has_reset AND NOT (
    EXISTS(SELECT FROM jsonb_array_elements(coalesce(m.artifacts::jsonb,'[]')) a WHERE a->>'id'=p.id AND
  a->>'run_id'=u.id)
    OR generation_id IS NOT NULL AND (p.id=generation_id OR p.payload->>'generation_id'=generation_id)
  ) THEN RETURN NULL; END IF;
  /* pinned evidence scope check */
  pins:=pins||jsonb_build_array(jsonb_build_object('result_id',p.id,'result_kind',p.kind,
   'canonical_sha256',pin->>'sha256','native_sha256',public.koinon_release_native_hash('pin',
      jsonb_build_array(p.id,p.run_id,p.kind,p.payload::text))));
 END LOOP;
 FOR ref IN SELECT value FROM jsonb_array_elements(receipt->'source_refs') ORDER BY value->>'id' LOOP
  identity:=public.koinon_release_source_identity(ref); supports:='[]'; supported:=false;
  IF EXISTS(SELECT FROM jsonb_array_elements(sources) x WHERE x->>'source_reference_id'=ref->>'id')
   THEN RETURN NULL; END IF;
  FOR p IN SELECT tr.* FROM public.koinon_chat_tool_results tr
     JOIN jsonb_array_elements(pins) x ON x->>'result_id'=tr.id WHERE tr.kind<>'attachment' ORDER BY
  tr.id LOOP
   manifest:=p.payload::jsonb->'source_manifest';
   IF manifest->>'version'='1' AND manifest->'complete'='true'::jsonb
      AND jsonb_typeof(manifest->'sources')='array' THEN
    /* historical manifest check */
    FOR occurrence IN SELECT value FROM jsonb_array_elements(manifest->'sources')
       WHERE value->>'id'=ref->>'id' LOOP
     IF public.koinon_release_source_identity(occurrence.value) IS DISTINCT FROM identity THEN
      RAISE EXCEPTION 'conflicting source identity' USING ERRCODE='P5503'; END IF;
     supported:=true;
     IF NOT supports ? p.id THEN supports:=supports||jsonb_build_array(p.id); END IF;
    END LOOP;
   END IF;
  END LOOP;
  IF NOT supported THEN complete:=false; CONTINUE; END IF;
  IF ref->>'kind' NOT IN ('document','dataset','knowledge_version')
   OR length(ref->>'id') NOT BETWEEN 1 AND 64 OR length(ref->>'asset_id') NOT BETWEEN 1 AND 64
   THEN RETURN NULL; END IF;
  IF ref->>'kind'='document' AND (
    coalesce(ref->>'source_version_id','')='' OR coalesce(ref->>'extraction_id','')=''
    OR coalesce(ref->>'source_part_id','')='' OR NOT coalesce(ref->>'source_part_sha256','') ~
  '^[a-f0-9]{64}$'
    OR ref->>'page_basis' IS DISTINCT FROM 'recorded_loader'
    OR ref->>'used_revision' IS DISTINCT FROM 'source-part-sha256:'||(ref->>'source_part_sha256')
  ) THEN complete:=false; CONTINUE; END IF;
  sources:=sources||jsonb_build_array(identity||jsonb_build_object('supporting_result_ids',supports));
 END LOOP;
 header:=jsonb_build_object(
 'release_result_id',r.id,'projection_version',1,'tenant_id',t.tenant_id,'thread_id',t.id,
 'owner_subject',t.subject,'run_id',u.id,'message_id',m.id,'user_message_id',u.user_message_id,
 'generation_id',generation_id,'generation_start_sequence',generation_seq,'generation_created_at',generation_at,
 'reset_sequence',reset_at,'publication_sequence',(receipt->>'publication_sequence')::bigint,
 'policy_version',receipt->>'policy_version','outcome',receipt->>'outcome','canonical_seal_sha256',r.payload->>'seal_sha256',
 'release_native_sha256',public.koinon_release_native_hash('release',jsonb_build_array(r.id,r.run_id,r.kind,r.payload::text)),
 'message_native_sha256',public.koinon_release_native_hash('message',jsonb_build_array(m.id,m.thread_id,m.role,m.text,m.citations::text,m.artifacts::text,m.answer_policy::text)),
 'selection_native_sha256',public.koinon_release_native_hash('selection',jsonb_build_array(u.reader_source_selection::text)),
 'active_selector_sha256',public.koinon_release_native_hash('selector',selector),
 'pin_count',jsonb_array_length(pins),'source_count',jsonb_array_length(sources),'provenance_complete',complete);
 state:=jsonb_build_object('header',header,'pins',pins,'sources',sources);
 IF octet_length(state::text)>4194304 THEN RAISE EXCEPTION 'projection identity byte bound' USING
  ERRCODE='P5501'; END IF;
 RETURN state||jsonb_build_object('state_sha256',public.koinon_release_native_hash('state',state));
EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range OR invalid_parameter_value THEN
 RETURN NULL;
END $$
"""

# Revision 0056 checked scope while traversing source references. Keep its replay stable.
_CAPTURE_SCOPE_0056 = r"""
    IF jsonb_array_length(manifest->'sources')>500 THEN RAISE EXCEPTION 'manifest identity bound' USING
  ERRCODE='P5501'; END IF;
    IF jsonb_typeof(p.payload::jsonb->'asset_ids') IS DISTINCT FROM 'array' THEN
      RAISE EXCEPTION 'manifest scope is missing' USING ERRCODE='P5503'; END IF;
    IF (SELECT coalesce(jsonb_agg(a ORDER BY a),'[]') FROM
        (SELECT DISTINCT value AS a FROM jsonb_array_elements(p.payload::jsonb->'asset_ids')) assets)
      IS DISTINCT FROM
       (SELECT coalesce(jsonb_agg(a ORDER BY a),'[]') FROM
        (SELECT DISTINCT value->'asset_id' AS a FROM jsonb_array_elements(manifest->'sources')) assets)
    THEN RAISE EXCEPTION 'manifest source scope conflict' USING ERRCODE='P5503'; END IF;
"""
_CAPTURE_SCOPE_0101 = r"""
  manifest:=p.payload::jsonb->'source_manifest';
  IF p.kind<>'attachment' AND manifest->>'version'='1' AND manifest->'complete'='true'::jsonb
      AND jsonb_typeof(manifest->'sources')='array' THEN
   IF jsonb_typeof(p.payload::jsonb->'asset_ids') IS DISTINCT FROM 'array'
      OR jsonb_typeof(coalesce(p.payload::jsonb->'native_reads','[]'))<>'array' THEN
    RAISE EXCEPTION 'invalid evidence asset scope' USING ERRCODE='P5503'; END IF;
   IF jsonb_array_length(manifest->'sources')>500
      OR jsonb_array_length(coalesce(p.payload::jsonb->'native_reads','[]'))>512 THEN
    RAISE EXCEPTION 'manifest identity bound' USING ERRCODE='P5501'; END IF;
   IF jsonb_array_length(coalesce(p.payload::jsonb->'native_reads','[]'))>0 AND
      (coalesce(p.payload::jsonb->'origin_token_id','null') IS DISTINCT FROM
        coalesce(to_jsonb(u.access_token_id),'null')
       OR EXISTS (
        SELECT FROM jsonb_array_elements(p.payload::jsonb->'native_reads') AS reads(v)
        WHERE jsonb_typeof(v) IS DISTINCT FROM 'object'
        OR v->'result_id' IS DISTINCT FROM to_jsonb(p.id)
        OR coalesce(v->'generation_id','null') IS DISTINCT FROM
           coalesce(p.payload::jsonb->'generation_id','null')
        OR v->'tenant_id' IS DISTINCT FROM to_jsonb(u.tenant_id)
        OR jsonb_typeof(v->'entity_id') IS DISTINCT FROM 'string'
        OR length(v->>'entity_id') NOT BETWEEN 1 AND 64
        OR jsonb_typeof(v->'workspace_id') IS DISTINCT FROM 'string'
        OR length(v->>'workspace_id') NOT BETWEEN 1 AND 64
        OR (u.scope->>'workspace_id' IS NOT NULL
            AND v->>'workspace_id' IS DISTINCT FROM u.scope->>'workspace_id')
        OR coalesce(v->>'domain','') NOT IN ('documents','knowledge','structured')
        OR jsonb_typeof(v->'stage') IS DISTINCT FROM 'string'
        OR length(coalesce(v->>'stage','')) NOT BETWEEN 1 AND 64
        OR jsonb_typeof(v->'content_sha256') IS DISTINCT FROM 'string'
        OR NOT coalesce(v->>'content_sha256','') ~ '^[a-f0-9]{64}$'
       )) THEN RAISE EXCEPTION 'native read scope conflict' USING ERRCODE='P5503'; END IF;
   -- An observed asset controls visibility. Only a manifest source can support a citation.
   IF (SELECT coalesce(jsonb_agg(a ORDER BY a),'[]') FROM
       (SELECT DISTINCT value AS a FROM jsonb_array_elements(p.payload::jsonb->'asset_ids')) assets)
     IS DISTINCT FROM
      (SELECT coalesce(jsonb_agg(a ORDER BY a),'[]') FROM
       (SELECT value->'asset_id' AS a FROM jsonb_array_elements(manifest->'sources')
        UNION SELECT value->'entity_id' FROM jsonb_array_elements(p.payload::jsonb->'native_reads')) assets)
    THEN RAISE EXCEPTION 'manifest source scope conflict' USING ERRCODE='P5503'; END IF;
  END IF;
"""


def _capture_sql(*, pin_scope: str = "", source_scope: str = "") -> str:
    return _CAPTURE_BODY.replace("/* pinned evidence scope check */", pin_scope).replace(
        "/* historical manifest check */", source_scope
    )


CAPTURE_SQL = _capture_sql(source_scope=_CAPTURE_SCOPE_0056)
# CREATE OR REPLACE preserves the isolated owner, EXECUTE grants, and dependants.
NATIVE_READ_CAPTURE_SQL = _capture_sql(pin_scope=_CAPTURE_SCOPE_0101).replace(
    "SET search_path=pg_catalog,public", "SET search_path=pg_catalog,public SET TimeZone='UTC'"
)

INSERT_GUARD_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_release_proof_immutable()
RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER
SET search_path=pg_catalog,public AS $$
BEGIN
 IF TG_OP<>'INSERT' OR current_user<>'koinon_release_proof_owner' THEN
  RAISE EXCEPTION 'answer release proofs are immutable and privately published' USING ERRCODE='42501';
 END IF;
 IF TG_TABLE_NAME<>'koinon_answer_release_proofs' AND NOT EXISTS (
   SELECT FROM public.koinon_answer_release_proofs
   WHERE release_result_id=NEW.release_result_id AND projection_version=NEW.projection_version
    AND xmin::text=pg_current_xact_id()::text
 ) THEN RAISE EXCEPTION 'proof children must be inserted with their new header' USING ERRCODE='42501';
  END IF;
 RETURN NEW;
END $$
"""

EXACT_SET_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_release_proof_exact_set()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE current_state jsonb; pins jsonb; sources jsonb; header jsonb; field text;
BEGIN
 current_state:=public.koinon_capture_release_proof(NEW.release_result_id);
 header:=to_jsonb(NEW)-ARRAY['state_sha256','verifier','writer_kind','worker_id','attempt','maintenance_claim_id','created_at'];
 FOREACH field IN ARRAY ARRAY['canonical_seal_sha256','release_native_sha256',
   'message_native_sha256','selection_native_sha256','active_selector_sha256'] LOOP
  header:=jsonb_set(header,ARRAY[field],to_jsonb(substring(header->>field FROM 3)));
 END LOOP;
 SELECT coalesce(jsonb_agg(jsonb_build_object('result_id',p.result_id,'result_kind',p.result_kind,
   'canonical_sha256',encode(p.canonical_sha256,'hex'),'native_sha256',encode(p.native_sha256,'hex'))
   ORDER BY p.result_id),'[]') INTO pins
 FROM public.koinon_answer_release_proof_pins p
 WHERE release_result_id=NEW.release_result_id AND projection_version=NEW.projection_version;
 SELECT coalesce(jsonb_agg((to_jsonb(s)-'release_result_id'-'projection_version'-'source_part_sha256')||
   jsonb_build_object('source_part_sha256',encode(s.source_part_sha256,'hex')) ORDER BY
  s.source_reference_id),'[]') INTO sources
 FROM public.koinon_answer_release_proof_sources s
 WHERE release_result_id=NEW.release_result_id AND projection_version=NEW.projection_version;
 IF current_state IS NULL OR current_state->>'state_sha256' IS DISTINCT FROM
  encode(NEW.state_sha256,'hex')
  OR header IS DISTINCT FROM current_state->'header'
  OR pins IS DISTINCT FROM current_state->'pins' OR sources IS DISTINCT FROM current_state->'sources'
  OR jsonb_array_length(pins)<>NEW.pin_count OR jsonb_array_length(sources)<>NEW.source_count THEN
  RAISE EXCEPTION 'proof must contain the complete exact derived child sets' USING ERRCODE='23514';
 END IF;
 RETURN NULL;
END $$
"""

STORE_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_store_release_proof(release_id text,expected text,writer
  text,worker text,attempt_no integer,claim text)
RETURNS jsonb LANGUAGE plpgsql SECURITY INVOKER
SET search_path=pg_catalog,public AS $$
DECLARE state jsonb; h jsonb; pin jsonb; source jsonb; existing bytea; field text;
BEGIN
 IF current_user<>'koinon_release_proof_owner' THEN RAISE EXCEPTION 'private writer only' USING
  ERRCODE='42501'; END IF;
 state:=public.koinon_capture_release_proof(release_id);
 IF state IS NULL OR state->>'state_sha256' IS DISTINCT FROM expected THEN
  RAISE EXCEPTION 'release projection changed or is unprojectable' USING ERRCODE='P5503'; END IF;
 SELECT state_sha256 INTO existing FROM public.koinon_answer_release_proofs
  WHERE release_result_id=release_id AND projection_version=1;
 IF FOUND THEN
  IF encode(existing,'hex')<>expected THEN RAISE EXCEPTION 'immutable proof conflict' USING
  ERRCODE='P5503'; END IF;
  RETURN jsonb_build_object('header',state->'header','state_sha256',expected,'source',NULL);
 END IF;
 h:=state->'header'||jsonb_build_object('state_sha256',expected,'verifier','python:active_results+verified_release:v1',
   'writer_kind',writer,'worker_id',worker,'attempt',attempt_no,'maintenance_claim_id',claim,'created_at',clock_timestamp());
 FOREACH field IN ARRAY ARRAY['state_sha256','canonical_seal_sha256','release_native_sha256',
   'message_native_sha256','selection_native_sha256','active_selector_sha256'] LOOP
  h:=jsonb_set(h,ARRAY[field],to_jsonb('\x'||(h->>field)));
 END LOOP;
 INSERT INTO public.koinon_answer_release_proofs SELECT
  (jsonb_populate_record(NULL::public.koinon_answer_release_proofs,h)).*;
 FOR pin IN SELECT value FROM jsonb_array_elements(state->'pins') LOOP
  pin:=pin||jsonb_build_object('release_result_id',release_id,'projection_version',1,
    'canonical_sha256','\x'||(pin->>'canonical_sha256'),'native_sha256','\x'||(pin->>'native_sha256'));
  INSERT INTO public.koinon_answer_release_proof_pins SELECT
  (jsonb_populate_record(NULL::public.koinon_answer_release_proof_pins,pin)).*;
 END LOOP;
 FOR source IN SELECT value FROM jsonb_array_elements(state->'sources') LOOP
  source:=source||jsonb_build_object('release_result_id',release_id,'projection_version',1,
    'source_part_sha256',CASE WHEN source->>'source_part_sha256' IS NOT NULL THEN
  '\x'||(source->>'source_part_sha256') END);
  INSERT INTO public.koinon_answer_release_proof_sources SELECT
  (jsonb_populate_record(NULL::public.koinon_answer_release_proof_sources,source)).*;
 END LOOP;
 RETURN jsonb_build_object('header',state->'header','state_sha256',expected,'source',NULL);
END $$
"""

LOCK_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_lock_release_proof(release_id text)
RETURNS void LANGUAGE plpgsql SECURITY INVOKER
SET search_path=pg_catalog,public AS $$
DECLARE run_key text; thread_key text; n integer;
BEGIN
 SELECT r.run_id,u.thread_id INTO run_key,thread_key FROM public.koinon_chat_tool_results r
 JOIN public.koinon_chat_runs u ON u.id=r.run_id WHERE r.id=release_id AND r.kind='answer_release';
 IF NOT FOUND THEN RAISE EXCEPTION 'release missing' USING ERRCODE='P5503'; END IF;
 SELECT count(*) INTO n FROM (SELECT id FROM public.koinon_chat_tool_results WHERE run_id=run_key LIMIT
  2001) bounded;
 IF n>2000 THEN RAISE EXCEPTION 'result lock bound' USING ERRCODE='P5501'; END IF;
 PERFORM id FROM public.koinon_chat_threads WHERE id=thread_key FOR UPDATE;
 PERFORM id FROM public.koinon_chat_runs WHERE id=run_key FOR UPDATE;
 IF NOT EXISTS (SELECT FROM public.koinon_chat_runs WHERE id=run_key AND thread_id=thread_key) THEN
  RAISE EXCEPTION 'run parent changed before locking' USING ERRCODE='P5503'; END IF;
 SELECT count(*) INTO n FROM (SELECT id FROM public.koinon_chat_tool_results
   WHERE run_id=run_key LIMIT 2001) bounded;
 IF n>2000 THEN RAISE EXCEPTION 'result lock bound' USING ERRCODE='P5501'; END IF;
 PERFORM m.id FROM public.koinon_chat_messages m JOIN public.koinon_chat_runs u
  ON m.id IN (u.message_id,u.user_message_id) WHERE u.id=run_key ORDER BY m.id FOR UPDATE OF m;
 PERFORM id FROM public.koinon_chat_tool_results WHERE run_id=run_key ORDER BY id FOR UPDATE;
END $$
"""

PUBLISH_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_publish_release_proof(release_id text,expected text,worker
  text,attempt_no integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
BEGIN
 PERFORM public.koinon_lock_release_proof(release_id);
 IF NOT EXISTS (SELECT FROM public.koinon_chat_tool_results r JOIN public.koinon_chat_runs u ON
  u.id=r.run_id
    WHERE r.id=release_id AND u.worker_id=worker AND u.attempts=attempt_no
    AND u.lease_until>clock_timestamp() AND u.status='running'
    AND r.xmin::text=pg_current_xact_id()::text) THEN
  RAISE EXCEPTION 'live publication attempt and new transactional release required' USING
  ERRCODE='P5504'; END IF;
 RETURN public.koinon_store_release_proof(release_id,expected,'publication',worker,attempt_no,NULL);
END $$
"""

CLAIM_CHECK_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_check_release_projection_claim(release_id text,job text,
 claim text,job_revision integer,lock_claim boolean)
RETURNS void LANGUAGE plpgsql SECURITY INVOKER
SET search_path=pg_catalog,public AS $$
DECLARE j public.koinon_answer_release_projection_jobs%ROWTYPE;
BEGIN
 IF EXISTS (SELECT FROM public.koinon_answer_release_projection_jobs
   WHERE job_id=job AND projection_version=1 AND xmin::text=pg_current_xact_id()::text) THEN
  RAISE EXCEPTION 'commit the claim before acquiring release locks' USING ERRCODE='P5504'; END IF;
 IF lock_claim THEN
  SELECT * INTO j FROM public.koinon_answer_release_projection_jobs
   WHERE job_id=job AND projection_version=1 FOR UPDATE;
 ELSE
  SELECT * INTO j FROM public.koinon_answer_release_projection_jobs
   WHERE job_id=job AND projection_version=1;
 END IF;
 IF j.claim_token IS DISTINCT FROM claim OR j.revision IS DISTINCT FROM job_revision
   OR j.claim_until IS NULL OR j.claim_until<=clock_timestamp() OR j.state<>'running'
   OR NOT EXISTS (SELECT FROM public.koinon_chat_tool_results r JOIN public.koinon_chat_runs u ON
  u.id=r.run_id
     WHERE r.id=release_id AND (j.tenant_id IS NULL OR j.tenant_id=u.tenant_id)
     AND (r.created_at,r.id)<=(j.high_water_created_at,j.high_water_release_id)
     AND (j.cursor_created_at IS NULL OR (r.created_at,r.id)>(j.cursor_created_at,j.cursor_release_id)))
  THEN
   RAISE EXCEPTION 'live exact maintenance claim required' USING ERRCODE='P5504'; END IF;
END $$
"""

PREPARE_BACKFILL_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_prepare_release_backfill(release_id text,job text,
 claim text,job_revision integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
BEGIN
 -- Caller source/canonical fences and transaction timeouts precede these locks.
 PERFORM public.koinon_check_release_projection_claim(release_id,job,claim,job_revision,false);
 PERFORM public.koinon_lock_release_proof(release_id);
 PERFORM public.koinon_check_release_projection_claim(release_id,job,claim,job_revision,true);
 RETURN public.koinon_capture_release_proof(release_id);
END $$
"""

BACKFILL_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_backfill_release_proof(release_id text,expected text,job text,
 claim text,job_revision integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
BEGIN
 PERFORM public.koinon_check_release_projection_claim(release_id,job,claim,job_revision,false);
 PERFORM public.koinon_lock_release_proof(release_id);
 PERFORM public.koinon_check_release_projection_claim(release_id,job,claim,job_revision,true);
 RETURN public.koinon_store_release_proof(release_id,expected,'backfill',NULL,NULL,claim);
END $$
"""


CLAIM_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_claim_release_projection(job text,claim text,tenant text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE j public.koinon_answer_release_projection_jobs%ROWTYPE; high record;
BEGIN
 IF length(job) NOT BETWEEN 1 AND 64 OR length(claim) NOT BETWEEN 1 AND 64
   OR job IS NULL OR claim IS NULL THEN RAISE EXCEPTION 'bounded claim identity required' USING
  ERRCODE='P5504'; END IF;
 SELECT r.created_at,r.id INTO high FROM public.koinon_chat_tool_results r JOIN public.koinon_chat_runs u
  ON u.id=r.run_id
  WHERE r.kind='answer_release' AND (tenant IS NULL OR u.tenant_id=tenant) ORDER BY r.created_at
  DESC,r.id DESC LIMIT 1;
 INSERT INTO
  public.koinon_answer_release_projection_jobs(job_id,projection_version,tenant_id,state,revision,
  high_water_created_at,high_water_release_id,scanned,projected,already_present,invalid,blocked,
  error_sample,created_at,updated_at)
 VALUES(job,1,tenant,'ready',1,high.created_at,high.id,0,0,0,0,0,'[]',clock_timestamp(),clock_timestamp())
 ON CONFLICT DO NOTHING;
 SELECT * INTO j FROM public.koinon_answer_release_projection_jobs WHERE job_id=job AND
  projection_version=1 FOR UPDATE;
 IF j.tenant_id IS DISTINCT FROM tenant OR j.state='complete' OR j.claim_until>clock_timestamp() THEN
  RAISE EXCEPTION 'job scope conflict or existing live claim' USING ERRCODE='P5504'; END IF;
 UPDATE public.koinon_answer_release_projection_jobs SET
  claim_token=claim,claim_until=clock_timestamp()+interval '30 seconds',
   revision=revision+1,state=CASE WHEN high_water_release_id IS NULL THEN 'complete' ELSE 'running' END,
   updated_at=clock_timestamp() WHERE job_id=job AND projection_version=1 RETURNING * INTO j;
 RETURN jsonb_build_object('job_id',j.job_id,'projection_version',1,'claim_token',j.claim_token,
   'revision',j.revision,'claim_until',j.claim_until,'tenant_id',j.tenant_id,'state',j.state);
END $$
"""

CANDIDATES_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_release_projection_candidates(job text,claim text,job_revision
  integer,batch_limit integer)
RETURNS SETOF jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE j public.koinon_answer_release_projection_jobs%ROWTYPE;
BEGIN
 SELECT * INTO j FROM public.koinon_answer_release_projection_jobs WHERE job_id=job AND
  projection_version=1;
 IF j.claim_token IS DISTINCT FROM claim OR j.revision IS DISTINCT FROM job_revision
  OR j.claim_until IS NULL OR j.claim_until<=clock_timestamp() OR j.state NOT IN ('running','complete')
  THEN
  RAISE EXCEPTION 'live exact maintenance claim required' USING ERRCODE='P5504'; END IF;
 IF batch_limit IS NULL OR batch_limit NOT BETWEEN 1 AND 25 THEN RAISE EXCEPTION
  'maintenance batch bound' USING ERRCODE='P5501'; END IF;
 RETURN QUERY SELECT jsonb_build_object('created_at',r.created_at,'release_result_id',r.id)
 FROM public.koinon_chat_tool_results r JOIN public.koinon_chat_runs u ON u.id=r.run_id
 WHERE r.kind='answer_release' AND (j.tenant_id IS NULL OR u.tenant_id=j.tenant_id)
  AND (r.created_at,r.id)<=(j.high_water_created_at,j.high_water_release_id)
  AND (j.cursor_created_at IS NULL OR (r.created_at,r.id)>(j.cursor_created_at,j.cursor_release_id))
 ORDER BY r.created_at,r.id LIMIT batch_limit;
END $$
"""

JOURNAL_GUARD_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_release_projection_journal_guard()
RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER
SET search_path=pg_catalog,public AS $$
BEGIN
 IF current_user<>'koinon_release_proof_owner' OR TG_OP IN ('DELETE','TRUNCATE') THEN
  RAISE EXCEPTION 'maintenance journal requires its restricted entrypoint' USING ERRCODE='42501'; END IF;
 IF TG_OP='UPDATE' AND (
  (NEW.job_id,NEW.projection_version,NEW.tenant_id,NEW.high_water_created_at,NEW.high_water_release_id)
   IS DISTINCT FROM
  (OLD.job_id,OLD.projection_version,OLD.tenant_id,OLD.high_water_created_at,OLD.high_water_release_id)
  OR NEW.revision<OLD.revision OR NEW.revision>OLD.revision+1
 ) THEN RAISE EXCEPTION 'maintenance identity and revision are fenced' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$
"""

CHECKPOINT_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_checkpoint_release_projection(job text,claim text,job_revision
  integer,
 release_id text,release_created_at timestamptz,outcome text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE j public.koinon_answer_release_projection_jobs%ROWTYPE; candidate jsonb; remaining boolean;
BEGIN
 SELECT * INTO j FROM public.koinon_answer_release_projection_jobs WHERE job_id=job AND
  projection_version=1 FOR UPDATE;
 SELECT value INTO candidate FROM public.koinon_release_projection_candidates(job,claim,job_revision,1)
  value;
 IF candidate IS NULL OR candidate->>'release_result_id' IS DISTINCT FROM release_id
  OR (candidate->>'created_at')::timestamptz IS DISTINCT FROM release_created_at
  OR outcome IS NULL OR outcome NOT IN ('projected','already_present','invalid','blocked') THEN
  RAISE EXCEPTION 'checkpoint must classify the first unresolved candidate' USING ERRCODE='P5504'; END
  IF;
 IF outcome IN ('projected','already_present') AND NOT EXISTS(
  SELECT FROM public.koinon_answer_release_proofs WHERE release_result_id=release_id AND
  projection_version=1)
 THEN RAISE EXCEPTION 'successful checkpoint requires retained proof' USING ERRCODE='P5504'; END IF;
 UPDATE public.koinon_answer_release_projection_jobs SET
  cursor_created_at=CASE WHEN outcome='blocked' THEN cursor_created_at ELSE release_created_at END,
  cursor_release_id=CASE WHEN outcome='blocked' THEN cursor_release_id ELSE release_id END,
  scanned=scanned+1,projected=projected+(outcome='projected')::int,
  already_present=already_present+(outcome='already_present')::int,
  invalid=invalid+(outcome='invalid')::int,blocked=blocked+(outcome='blocked')::int,
  error_sample=CASE WHEN outcome IN ('invalid','blocked') AND jsonb_array_length(error_sample::jsonb)<25
    THEN
  (error_sample::jsonb||jsonb_build_array(jsonb_build_object('release_result_id',release_id,'reason',outcome)))::json
    ELSE error_sample END,
  state=CASE WHEN outcome='blocked' THEN 'blocked' ELSE 'running' END,
  claim_until=CASE WHEN outcome='blocked' THEN clock_timestamp() ELSE claim_until END,
  revision=revision+1,updated_at=clock_timestamp() WHERE job_id=job AND projection_version=1 RETURNING *
  INTO j;
 IF outcome<>'blocked' THEN
  SELECT EXISTS(SELECT FROM public.koinon_release_projection_candidates(job,claim,j.revision,1)) INTO
  remaining;
  IF NOT remaining THEN UPDATE public.koinon_answer_release_projection_jobs SET state='complete'
    WHERE job_id=job AND projection_version=1 RETURNING * INTO j; END IF;
 END IF;
 RETURN jsonb_build_object('job_id',j.job_id,'projection_version',1,'claim_token',j.claim_token,
   'revision',j.revision,'claim_until',j.claim_until,'tenant_id',j.tenant_id,'state',j.state);
END $$
"""

BATCH_CONTEXT_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_compare_release_context(requests jsonb)
RETURNS SETOF jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE n bigint;
BEGIN
 IF jsonb_typeof(requests) IS DISTINCT FROM 'array' OR octet_length(requests::text)>4194304
   OR jsonb_array_length(requests)>200 THEN
  RAISE EXCEPTION 'request identity bound' USING ERRCODE='P5501'; END IF;
 IF (SELECT count(DISTINCT value->>'release_result_id') FROM jsonb_array_elements(requests))
   <>jsonb_array_length(requests) THEN
  RAISE EXCEPTION 'duplicate release request' USING ERRCODE='P5501'; END IF;
 SELECT count(*) INTO n FROM (SELECT r.id FROM public.koinon_chat_tool_results r
  WHERE r.run_id IN (SELECT value->>'run_id' FROM jsonb_array_elements(requests)) LIMIT 2001) bounded;
 IF n>2000 THEN RAISE EXCEPTION 'batch result bound' USING ERRCODE='P5501'; END IF;
 SELECT count(*) INTO n FROM (SELECT e.id FROM public.koinon_chat_events e
  WHERE e.run_id IN (SELECT value->>'run_id' FROM jsonb_array_elements(requests)) LIMIT 10001) bounded;
 IF n>10000 THEN RAISE EXCEPTION 'batch event bound' USING ERRCODE='P5501'; END IF;
 RETURN QUERY
 WITH req AS MATERIALIZED (
  SELECT value AS q FROM jsonb_array_elements(requests)
 ), runs AS MATERIALIZED (
  SELECT u.* FROM public.koinon_chat_runs u
  JOIN (SELECT DISTINCT q->>'run_id' AS id FROM req) ids ON ids.id=u.id
 ), results AS MATERIALIZED (
  SELECT r.* FROM public.koinon_chat_tool_results r
  WHERE r.run_id=ANY(ARRAY(SELECT id FROM runs))
 ), resets AS (
  SELECT u.id,coalesce(max(e.sequence),0) AS seq,count(e.id)>0 AS present
  FROM runs u LEFT JOIN public.koinon_chat_events e ON e.run_id=u.id AND e.type='message_reset'
  GROUP BY u.id
 ), ranked_generation AS (
  SELECT r.run_id,r.id,r.created_at,(r.payload->'generation'->>'start_sequence')::bigint AS seq,
   dense_rank() OVER(PARTITION BY r.run_id ORDER BY
    (r.payload->'generation'->>'start_sequence')::bigint DESC,r.created_at DESC) AS ranking
  FROM results r JOIN resets z ON z.id=r.run_id WHERE r.kind='generation'
   AND (NOT z.present OR (r.payload->'generation'->>'start_sequence')::bigint>=z.seq)
 ), generation AS (
  SELECT run_id,min(id) AS id,min(seq) AS seq,min(created_at) AS created_at,count(*) AS n
  FROM ranked_generation WHERE ranking=1 GROUP BY run_id
 ), result_sets AS (
  SELECT run_id,sum(octet_length(payload::text)) AS bytes,
   jsonb_agg(jsonb_build_array(id,kind,payload->>'generation_id',
    CASE WHEN kind='generation' THEN payload->'generation'->>'start_sequence' END,
    CASE WHEN kind='generation' THEN created_at END) ORDER BY id) AS selector
  FROM results GROUP BY run_id
 ), artifacts AS (
  SELECT u.id,jsonb_agg(jsonb_build_array(a->>'id',a->>'run_id') ORDER BY a->>'id',a->>'run_id')
   FILTER(WHERE a IS NOT NULL) AS selector
  FROM runs u JOIN public.koinon_chat_messages m ON m.id=u.message_id
  LEFT JOIN LATERAL jsonb_array_elements(coalesce(m.artifacts::jsonb,'[]')) a ON true GROUP BY u.id
 ), headers AS MATERIALIZED (
  SELECT p.*,q,
   (to_jsonb(p)-ARRAY['state_sha256','verifier','writer_kind','worker_id','attempt','maintenance_claim_id','created_at',
     'canonical_seal_sha256','release_native_sha256','message_native_sha256','selection_native_sha256','active_selector_sha256'])
   ||jsonb_build_object('canonical_seal_sha256',encode(p.canonical_seal_sha256,'hex'),
     'release_native_sha256',encode(p.release_native_sha256,'hex'),
     'message_native_sha256',encode(p.message_native_sha256,'hex'),
     'selection_native_sha256',encode(p.selection_native_sha256,'hex'),
     'active_selector_sha256',encode(p.active_selector_sha256,'hex')) AS header
  FROM req JOIN public.koinon_answer_release_proofs p ON p.release_result_id=q->>'release_result_id'
   AND p.projection_version=1 AND q->>'projection_version'='1'
   AND p.tenant_id=q->>'tenant_id' AND p.owner_subject=q->>'owner_subject'
   AND p.thread_id=q->>'thread_id' AND p.run_id=q->>'run_id' AND p.message_id=q->>'message_id'
  JOIN runs u ON u.id=p.run_id AND u.tenant_id=p.tenant_id AND u.thread_id=p.thread_id
   AND u.message_id=p.message_id AND u.user_message_id=p.user_message_id
  JOIN public.koinon_chat_threads t ON t.id=u.thread_id AND t.tenant_id=p.tenant_id AND
  t.subject=p.owner_subject
  JOIN public.koinon_chat_messages m ON m.id=u.message_id AND m.thread_id=t.id AND m.role='assistant'
  JOIN public.koinon_chat_messages um ON um.id=u.user_message_id AND um.thread_id=t.id AND um.role='user'
  JOIN results r ON r.id=p.release_result_id AND r.run_id=u.id AND r.kind='answer_release'
  JOIN resets z ON z.id=u.id JOIN result_sets rs ON rs.run_id=u.id JOIN artifacts a ON a.id=u.id
  LEFT JOIN generation g ON g.run_id=u.id
  WHERE coalesce(g.n,1)=1 AND p.reset_sequence=z.seq
   AND p.generation_id IS NOT DISTINCT FROM g.id
   AND p.generation_start_sequence IS NOT DISTINCT FROM g.seq
   AND p.generation_created_at IS NOT DISTINCT FROM g.created_at
   AND rs.bytes+octet_length(coalesce(m.text,''))+octet_length(coalesce(m.citations::text,''))
    +octet_length(coalesce(m.artifacts::text,''))+octet_length(coalesce(m.answer_policy::text,''))<=16777216
   AND encode(p.release_native_sha256,'hex')=public.koinon_release_native_hash('release',
    jsonb_build_array(r.id,r.run_id,r.kind,r.payload::text))
   AND encode(p.message_native_sha256,'hex')=public.koinon_release_native_hash('message',
    jsonb_build_array(m.id,m.thread_id,m.role,m.text,m.citations::text,m.artifacts::text,m.answer_policy::text))
   AND encode(p.selection_native_sha256,'hex')=public.koinon_release_native_hash('selection',
    jsonb_build_array(u.reader_source_selection::text))
   AND encode(p.active_selector_sha256,'hex')=public.koinon_release_native_hash('selector',
    jsonb_build_array(z.seq,g.id,g.seq,g.created_at,coalesce(a.selector,'[]'),rs.selector))
 ), pin_sizes AS MATERIALIZED (
  SELECT h.release_result_id,count(p.result_id) AS n,coalesce(sum(octet_length(to_jsonb(p)::text)),0) AS
  bytes
  FROM headers h LEFT JOIN public.koinon_answer_release_proof_pins p
   ON p.release_result_id=h.release_result_id AND p.projection_version=1 GROUP BY h.release_result_id
 ), source_sizes AS MATERIALIZED (
  SELECT h.release_result_id,count(s.source_reference_id) AS n,
   coalesce(sum(octet_length(to_jsonb(s)::text)),0) AS bytes
  FROM headers h LEFT JOIN public.koinon_answer_release_proof_sources s
   ON s.release_result_id=h.release_result_id AND s.projection_version=1 GROUP BY h.release_result_id
 ), bounded_headers AS MATERIALIZED (
  SELECT h.* FROM headers h JOIN pin_sizes p USING(release_result_id) JOIN source_sizes s
  USING(release_result_id)
  WHERE p.n=h.pin_count AND s.n=h.source_count AND p.n<=100 AND s.n<=500
   AND p.bytes+s.bytes+octet_length(h.header::text)<=4194304
 ), pins AS (
  SELECT h.release_result_id,
   coalesce(jsonb_agg(jsonb_build_object('result_id',p.result_id,'result_kind',p.result_kind,
    'canonical_sha256',encode(p.canonical_sha256,'hex'),'native_sha256',encode(p.native_sha256,'hex'))
    ORDER BY p.result_id) FILTER(WHERE p.result_id IS NOT NULL),'[]') AS value,
   coalesce(bool_and(r.id IS NOT NULL AND r.run_id=h.run_id AND r.kind=p.result_kind
     AND encode(p.native_sha256,'hex')=public.koinon_release_native_hash('pin',
       jsonb_build_array(r.id,r.run_id,r.kind,r.payload::text))) FILTER(WHERE p.result_id IS NOT
  NULL),true) AS valid
  FROM bounded_headers h LEFT JOIN public.koinon_answer_release_proof_pins p
   ON p.release_result_id=h.release_result_id AND p.projection_version=1
  LEFT JOIN results r ON r.id=p.result_id GROUP BY h.release_result_id
 ), sources AS (
  SELECT h.release_result_id,
   coalesce(jsonb_agg((to_jsonb(s)-'release_result_id'-'projection_version'-'source_part_sha256')||
    jsonb_build_object('source_part_sha256',encode(s.source_part_sha256,'hex')) ORDER BY
  s.source_reference_id)
    FILTER(WHERE s.source_reference_id IS NOT NULL),'[]') AS value,
   jsonb_agg((to_jsonb(s)-'release_result_id'-'projection_version'-'source_part_sha256')||
    jsonb_build_object('source_part_sha256',encode(s.source_part_sha256,'hex')))
    FILTER(WHERE s.source_reference_id=h.q->>'source_reference_id')->0 AS requested
  FROM bounded_headers h LEFT JOIN public.koinon_answer_release_proof_sources s
   ON s.release_result_id=h.release_result_id AND s.projection_version=1 GROUP BY h.release_result_id
 ), states AS (
  SELECT h.header,h.state_sha256,s.requested,
   jsonb_build_object('header',h.header,'pins',p.value,'sources',s.value) AS state
  FROM bounded_headers h JOIN pins p USING(release_result_id) JOIN sources s USING(release_result_id)
  WHERE p.valid
 )
 SELECT jsonb_build_object('header',header,'state_sha256',encode(state_sha256,'hex'),'source',requested)
 FROM states WHERE octet_length(state::text)<=4194304
  AND encode(state_sha256,'hex')=public.koinon_release_native_hash('state',state);
EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range OR invalid_parameter_value THEN
 RETURN;
END $$
"""

COMPARE_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_compare_release_proofs(requests jsonb)
RETURNS SETOF jsonb LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
 SELECT identity FROM public.koinon_compare_release_context(requests) identity
 JOIN jsonb_array_elements(requests) request
  ON request->>'release_result_id'=identity->'header'->>'release_result_id'
 WHERE request->>'source_reference_id' IS NULL OR identity->'source' IS DISTINCT FROM 'null'::jsonb
$$
"""

FUNCTIONS = (
    ("koinon_release_native_hash(text,jsonb)", HASH_SQL),
    ("koinon_release_source_identity(jsonb)", SOURCE_SQL),
    ("koinon_capture_release_proof(text)", CAPTURE_SQL),
    ("koinon_release_proof_immutable()", INSERT_GUARD_SQL),
    ("koinon_release_proof_exact_set()", EXACT_SET_SQL),
    ("koinon_store_release_proof(text,text,text,text,integer,text)", STORE_SQL),
    ("koinon_lock_release_proof(text)", LOCK_SQL),
    ("koinon_publish_release_proof(text,text,text,integer)", PUBLISH_SQL),
    ("koinon_check_release_projection_claim(text,text,text,integer,boolean)", CLAIM_CHECK_SQL),
    ("koinon_prepare_release_backfill(text,text,text,integer)", PREPARE_BACKFILL_SQL),
    ("koinon_backfill_release_proof(text,text,text,text,integer)", BACKFILL_SQL),
    ("koinon_compare_release_context(jsonb)", BATCH_CONTEXT_SQL),
    ("koinon_compare_release_proofs(jsonb)", COMPARE_SQL),
    ("koinon_claim_release_projection(text,text,text)", CLAIM_SQL),
    ("koinon_release_projection_journal_guard()", JOURNAL_GUARD_SQL),
    ("koinon_release_projection_candidates(text,text,integer,integer)", CANDIDATES_SQL),
    ("koinon_checkpoint_release_projection(text,text,integer,text,timestamptz,text)", CHECKPOINT_SQL),
)


def guard_statements():
    """The same installation sequence is used by migrations and fresh metadata."""
    yield f"""DO $$ BEGIN
      IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname='{OWNER}') THEN
        CREATE ROLE {OWNER} NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
      END IF;
      IF EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname='{OWNER}' AND
        (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls))
      OR EXISTS (SELECT FROM pg_catalog.pg_auth_members
        WHERE roleid=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='{OWNER}'))
      THEN RAISE EXCEPTION 'proof function owner must be an isolated nonlogin role'; END IF;
    END $$"""
    yield f"GRANT USAGE ON SCHEMA public TO {OWNER}"
    for table in (
        "koinon_chat_tool_results",
        "koinon_chat_runs",
        "koinon_chat_threads",
        "koinon_chat_messages",
    ):
        yield f"GRANT SELECT, UPDATE ON TABLE public.{table} TO {OWNER}"
    yield f"GRANT SELECT ON TABLE public.koinon_chat_events TO {OWNER}"
    for table in TABLE_NAMES:
        yield f"REVOKE ALL ON TABLE public.{table} FROM PUBLIC"
        rights = "SELECT, INSERT, UPDATE" if table.endswith("jobs") else "SELECT, INSERT"
        yield f"GRANT {rights} ON TABLE public.{table} TO {OWNER}"
    for signature, statement in FUNCTIONS:
        yield statement.replace(
            "SET search_path=pg_catalog,public", "SET search_path=pg_catalog,public SET TimeZone='UTC'"
        )
        yield f"ALTER FUNCTION public.{signature} OWNER TO {OWNER}"
        yield f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC"
    for table in TABLE_NAMES[:3]:
        yield (
            f"CREATE TRIGGER release_proof_row_guard BEFORE INSERT OR UPDATE OR DELETE ON public.{table} "
            "FOR EACH ROW EXECUTE FUNCTION public.koinon_release_proof_immutable()"
        )
        yield (
            f"CREATE TRIGGER release_proof_truncate_guard BEFORE TRUNCATE ON public.{table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_release_proof_immutable()"
        )
    yield """CREATE CONSTRAINT TRIGGER release_proof_exact_children
      AFTER INSERT ON public.koinon_answer_release_proofs
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION
  public.koinon_release_proof_exact_set()"""
    yield """CREATE TRIGGER release_projection_journal_row_guard BEFORE INSERT OR UPDATE OR DELETE
      ON public.koinon_answer_release_projection_jobs FOR EACH ROW
      EXECUTE FUNCTION public.koinon_release_projection_journal_guard()"""
    yield """CREATE TRIGGER release_projection_journal_truncate_guard BEFORE TRUNCATE
      ON public.koinon_answer_release_projection_jobs FOR EACH STATEMENT
      EXECUTE FUNCTION public.koinon_release_projection_journal_guard()"""


COVERAGE_TABLE_NAMES = (
    "koinon_answer_release_coverage_epochs",
    "koinon_answer_release_coverage_jobs",
    "koinon_answer_release_projection_retries",
    "koinon_answer_release_projection_classifications",
)

COVERAGE_JOB_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_release_projection_claim_value(job text)
RETURNS jsonb LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public AS $$
 SELECT jsonb_build_object('job_id',j.job_id,'projection_version',1,'claim_token',j.claim_token,
  'revision',j.revision,'claim_until',j.claim_until,'tenant_id',j.tenant_id,'state',j.state,
  'coverage_epoch',c.coverage_epoch)
 FROM public.koinon_answer_release_projection_jobs j
 LEFT JOIN public.koinon_answer_release_coverage_jobs c USING(job_id,projection_version)
 WHERE j.job_id=job AND j.projection_version=1
$$
"""

COVERAGE_CLAIM_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_claim_release_coverage(job text,claim text,tenant
  text,requested_epoch text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE j public.koinon_answer_release_projection_jobs%ROWTYPE; stored_epoch text;
BEGIN
 IF requested_epoch IS NOT NULL AND NOT EXISTS(SELECT FROM public.koinon_answer_release_coverage_epochs e
   WHERE e.projection_version=1 AND e.proof_required AND e.epoch=requested_epoch) THEN
  RAISE EXCEPTION 'current cutover epoch required' USING ERRCODE='P5504'; END IF;
 SELECT * INTO j FROM public.koinon_answer_release_projection_jobs WHERE job_id=job AND
  projection_version=1;
 IF FOUND THEN
  SELECT coverage_epoch INTO stored_epoch FROM public.koinon_answer_release_coverage_jobs
   WHERE job_id=job AND projection_version=1;
  IF stored_epoch IS DISTINCT FROM requested_epoch OR j.tenant_id IS DISTINCT FROM tenant THEN
   RAISE EXCEPTION 'coverage job scope is immutable' USING ERRCODE='P5504'; END IF;
  IF j.state='complete' THEN RETURN public.koinon_release_projection_claim_value(job); END IF;
 END IF;
 PERFORM public.koinon_claim_release_projection(job,claim,tenant);
 INSERT INTO public.koinon_answer_release_coverage_jobs VALUES(job,1,requested_epoch) ON CONFLICT DO
  NOTHING;
 RETURN public.koinon_release_projection_claim_value(job);
END $$
"""

COVERAGE_CANDIDATES_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_release_coverage_candidates(job text,claim text,job_revision
  integer,
 batch_limit integer,prefer_retry boolean)
RETURNS SETOF jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE j public.koinon_answer_release_projection_jobs%ROWTYPE; epoch_key text; retries integer;
BEGIN
 SELECT * INTO j FROM public.koinon_answer_release_projection_jobs WHERE job_id=job AND
  projection_version=1;
 SELECT coverage_epoch INTO epoch_key FROM public.koinon_answer_release_coverage_jobs WHERE job_id=job AND
  projection_version=1;
 IF j.claim_token IS DISTINCT FROM claim OR j.revision IS DISTINCT FROM job_revision
  OR j.claim_until IS NULL OR (j.state<>'complete' AND j.claim_until<=clock_timestamp())
  OR j.state NOT IN ('running','complete') THEN
  RAISE EXCEPTION 'live exact maintenance claim required' USING ERRCODE='P5504'; END IF;
 IF epoch_key IS NOT NULL AND NOT EXISTS(SELECT FROM public.koinon_answer_release_coverage_epochs e
  WHERE e.projection_version=1 AND e.epoch=epoch_key AND e.proof_required) THEN
  RAISE EXCEPTION 'coverage epoch changed' USING ERRCODE='P5504'; END IF;
 IF batch_limit IS NULL OR batch_limit NOT BETWEEN 1 AND 25 THEN
  RAISE EXCEPTION 'maintenance batch bound' USING ERRCODE='P5501'; END IF;
 IF j.state='complete' THEN RETURN; END IF;
 SELECT count(*) INTO retries FROM public.koinon_answer_release_projection_retries WHERE job_id=job AND
  projection_version=1;
 RETURN QUERY WITH pending AS (
  SELECT r.created_at,r.release_result_id,r.tenant_id,r.run_id,true AS retry,
   r.next_retry_at AS eligible FROM public.koinon_answer_release_projection_retries r
  WHERE r.job_id=job AND r.projection_version=1 AND r.next_retry_at<=clock_timestamp()
  ORDER BY r.next_retry_at,r.created_at,r.release_result_id LIMIT batch_limit
 ), fresh AS (
  SELECT r.created_at,r.id AS release_result_id,u.tenant_id,r.run_id,false AS retry,
   r.created_at AS eligible FROM public.koinon_chat_tool_results r JOIN public.koinon_chat_runs u ON
  u.id=r.run_id
  WHERE retries<1000 AND r.kind='answer_release' AND (j.tenant_id IS NULL OR u.tenant_id=j.tenant_id)
   AND (r.created_at,r.id)<=(j.high_water_created_at,j.high_water_release_id)
   AND (j.cursor_created_at IS NULL OR (r.created_at,r.id)>(j.cursor_created_at,j.cursor_release_id))
  ORDER BY r.created_at,r.id LIMIT batch_limit
 ), choices AS (SELECT * FROM pending UNION ALL SELECT * FROM fresh)
 SELECT jsonb_build_object('created_at',created_at,'release_result_id',release_result_id,
  'tenant_id',tenant_id,'run_id',run_id,'is_retry',retry,'coverage_epoch',epoch_key)
 FROM choices ORDER BY (retry=prefer_retry) DESC,eligible,created_at,release_result_id LIMIT batch_limit;
END $$
"""

COVERAGE_CHECK_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_check_release_projection_claim(release_id text,job text,
 claim text,job_revision integer,lock_claim boolean)
RETURNS void LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE j public.koinon_answer_release_projection_jobs%ROWTYPE; epoch_key text;
BEGIN
 IF EXISTS(SELECT FROM public.koinon_answer_release_projection_jobs
  WHERE job_id=job AND projection_version=1 AND xmin::text=pg_current_xact_id()::text) THEN
  RAISE EXCEPTION 'commit the claim before acquiring release locks' USING ERRCODE='P5504'; END IF;
 IF lock_claim THEN
  SELECT * INTO j FROM public.koinon_answer_release_projection_jobs WHERE job_id=job AND
  projection_version=1 FOR UPDATE NOWAIT;
 ELSE SELECT * INTO j FROM public.koinon_answer_release_projection_jobs WHERE job_id=job AND
  projection_version=1; END IF;
 SELECT coverage_epoch INTO epoch_key FROM public.koinon_answer_release_coverage_jobs WHERE job_id=job AND
  projection_version=1;
 IF j.claim_token IS DISTINCT FROM claim OR j.revision IS DISTINCT FROM job_revision OR j.claim_until IS
  NULL
  OR j.claim_until<=clock_timestamp() OR j.state<>'running' OR
  (epoch_key IS NOT NULL AND NOT EXISTS(SELECT FROM public.koinon_answer_release_coverage_epochs e
   WHERE e.projection_version=1 AND e.epoch=epoch_key AND e.proof_required)) OR NOT EXISTS(
   SELECT FROM public.koinon_chat_tool_results r JOIN public.koinon_chat_runs u ON u.id=r.run_id
   WHERE r.id=release_id AND r.kind='answer_release' AND (j.tenant_id IS NULL OR j.tenant_id=u.tenant_id)
   AND ((r.created_at,r.id)<=(j.high_water_created_at,j.high_water_release_id)
    AND (j.cursor_created_at IS NULL OR (r.created_at,r.id)>(j.cursor_created_at,j.cursor_release_id))
    OR EXISTS(SELECT FROM public.koinon_answer_release_projection_retries retry
     WHERE retry.job_id=job AND retry.projection_version=1 AND retry.release_result_id=r.id
     AND retry.created_at=r.created_at AND retry.run_id=r.run_id AND retry.tenant_id=u.tenant_id
     AND retry.coverage_epoch IS NOT DISTINCT FROM epoch_key))) THEN
  RAISE EXCEPTION 'live exact maintenance claim required' USING ERRCODE='P5504'; END IF;
END $$
"""

MAINTENANCE_FENCE_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_lock_release_maintenance(release_id text)
RETURNS void LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE tenant_key text; run_key text; thread_key text; refs jsonb; imports text[]; mappings text[];
 objects text[]; connections text[]; folders text[]; n integer; before_identity jsonb; after_identity jsonb;
 selected_connections jsonb;
BEGIN
 SELECT u.tenant_id,u.id,u.thread_id,r.payload::jsonb->'release'->'source_refs',
  u.reader_source_selection::jsonb->'connections'
  INTO tenant_key,run_key,thread_key,refs,selected_connections FROM public.koinon_chat_tool_results r
  JOIN public.koinon_chat_runs u ON u.id=r.run_id WHERE r.id=release_id AND r.kind='answer_release';
 IF NOT FOUND THEN RAISE EXCEPTION 'release missing' USING ERRCODE='P5503'; END IF;
 IF jsonb_typeof(refs) IS DISTINCT FROM 'array' OR jsonb_array_length(refs)>500 THEN
  RAISE EXCEPTION 'source identity bound' USING ERRCODE='P5501'; END IF;
 PERFORM id FROM public.lattice_tenants WHERE id=tenant_key FOR UPDATE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION 'tenant missing' USING ERRCODE='P5503'; END IF;
 WITH RECURSIVE ancestry AS (
  SELECT c.id,c.parent_id,ARRAY[c.id::text] AS path FROM public.lattice_catalog c
   WHERE c.tenant_id=tenant_key AND c.id IN(SELECT value->>'asset_id' FROM jsonb_array_elements(refs))
  UNION ALL SELECT c.id,c.parent_id,a.path||c.id FROM ancestry a JOIN public.lattice_catalog c
   ON c.id=a.parent_id AND c.tenant_id=tenant_key WHERE NOT c.id=ANY(a.path) AND cardinality(a.path)<32
 ), bounded AS (SELECT DISTINCT id FROM ancestry LIMIT 10001)
 SELECT coalesce(array_agg(id ORDER BY id),'{}') INTO folders FROM bounded;
 IF cardinality(folders)>10000 THEN RAISE EXCEPTION 'folder ancestry bound' USING ERRCODE='P5501'; END IF;
 SELECT coalesce(array_agg(DISTINCT i.id ORDER BY i.id),'{}'),
  coalesce(array_agg(DISTINCT i.mapping_id ORDER BY i.mapping_id),'{}'),
  coalesce(array_agg(DISTINCT i.object_id ORDER BY i.object_id),'{}')
 INTO imports,mappings,objects
 FROM jsonb_array_elements(refs) ref JOIN public.koinon_content_imported_versions v
  ON v.tenant_id=tenant_key AND v.asset_id=ref->>'asset_id'
   AND v.native_version_id=coalesce(ref->>'source_version_id',ref->>'snapshot_id')
 JOIN public.koinon_content_imports i ON i.id=v.attempt_id AND i.tenant_id=tenant_key;
 IF cardinality(imports)>500 THEN RAISE EXCEPTION 'retained association bound' USING ERRCODE='P5501'; END
  IF;
 SELECT coalesce(array_agg(DISTINCT id ORDER BY id),'{}') INTO mappings FROM (
  SELECT unnest(mappings) AS id UNION SELECT f.mapping_id FROM public.koinon_content_folder_bindings f
  WHERE f.tenant_id=tenant_key AND f.local_folder_id=ANY(folders)) retained;
 IF EXISTS(SELECT FROM jsonb_array_elements(refs) ref JOIN public.koinon_content_imported_assets a
   ON a.tenant_id=tenant_key AND a.asset_id=ref->>'asset_id' WHERE NOT EXISTS(
    SELECT FROM public.koinon_content_imported_versions v WHERE v.tenant_id=tenant_key AND
  v.asset_id=a.asset_id
     AND v.native_version_id=coalesce(ref->>'source_version_id',ref->>'snapshot_id'))) THEN
  RAISE EXCEPTION 'retained source association unavailable' USING ERRCODE='P5503'; END IF;
 IF selected_connections IS NOT NULL AND (jsonb_typeof(selected_connections)<>'array'
  OR jsonb_array_length(selected_connections)>500) THEN
  RAISE EXCEPTION 'retained connection bound' USING ERRCODE='P5501'; END IF;
 SELECT coalesce(array_agg(DISTINCT id ORDER BY id),'{}') INTO connections FROM (
  SELECT m.connection_id AS id FROM public.koinon_content_mappings m WHERE m.tenant_id=tenant_key AND
  m.id=ANY(mappings)
  UNION SELECT value->>'connection_id' FROM jsonb_array_elements(coalesce(selected_connections,'[]'))
 ) retained WHERE id IS NOT NULL;
 SELECT jsonb_agg(jsonb_build_array(i.id,i.mapping_id,i.object_id,i.generation,m.revision,o.generation)
  ORDER BY i.id) INTO before_identity FROM public.koinon_content_imports i
  JOIN public.koinon_content_mappings m ON m.id=i.mapping_id JOIN public.koinon_content_objects o ON
  o.id=i.object_id
  WHERE i.id=ANY(imports);
 PERFORM id FROM public.koinon_content_connections WHERE tenant_id=tenant_key AND id=ANY(connections) ORDER
  BY id FOR UPDATE NOWAIT;
 GET DIAGNOSTICS n=ROW_COUNT;
 IF n<>cardinality(connections) THEN RAISE EXCEPTION 'connection association changed' USING
  ERRCODE='P5503'; END IF;
 PERFORM id FROM public.koinon_content_mappings WHERE tenant_id=tenant_key AND id=ANY(mappings) ORDER BY id
  FOR UPDATE NOWAIT;
 GET DIAGNOSTICS n=ROW_COUNT;
 IF n<>cardinality(mappings) THEN RAISE EXCEPTION 'mapping association changed' USING ERRCODE='P5503'; END
  IF;
 PERFORM mapping_id FROM public.koinon_content_sync_states WHERE tenant_id=tenant_key AND
  mapping_id=ANY(mappings)
  ORDER BY mapping_id FOR UPDATE NOWAIT;
 PERFORM id FROM public.koinon_content_objects WHERE tenant_id=tenant_key AND id=ANY(objects) ORDER BY id
  FOR UPDATE NOWAIT;
 GET DIAGNOSTICS n=ROW_COUNT;
 IF n<>cardinality(objects) THEN RAISE EXCEPTION 'object association changed' USING ERRCODE='P5503'; END IF;
 PERFORM id FROM public.koinon_content_imports WHERE tenant_id=tenant_key AND id=ANY(imports) ORDER BY id
  FOR UPDATE NOWAIT;
 GET DIAGNOSTICS n=ROW_COUNT;
 IF n<>cardinality(imports) THEN RAISE EXCEPTION 'import association changed' USING ERRCODE='P5503'; END IF;
 SELECT jsonb_agg(jsonb_build_array(i.id,i.mapping_id,i.object_id,i.generation,m.revision,o.generation)
  ORDER BY i.id) INTO after_identity FROM public.koinon_content_imports i
  JOIN public.koinon_content_mappings m ON m.id=i.mapping_id JOIN public.koinon_content_objects o ON
  o.id=i.object_id
  WHERE i.id=ANY(imports);
 IF before_identity IS DISTINCT FROM after_identity THEN RAISE EXCEPTION 'source generation changed' USING
  ERRCODE='P5503'; END IF;
 PERFORM id FROM public.lattice_catalog WHERE tenant_id=tenant_key AND id=ANY(folders) ORDER BY id FOR
  UPDATE NOWAIT;
 GET DIAGNOSTICS n=ROW_COUNT;
 IF n<>cardinality(folders) THEN RAISE EXCEPTION 'folder association changed' USING ERRCODE='P5503'; END IF;
 PERFORM local_folder_id FROM public.koinon_content_folder_bindings
  WHERE tenant_id=tenant_key AND local_folder_id=ANY(folders)
  ORDER BY mapping_id,remote_folder_id FOR UPDATE NOWAIT;
 PERFORM id FROM public.koinon_chat_threads WHERE id=thread_key AND tenant_id=tenant_key FOR UPDATE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION 'thread changed' USING ERRCODE='P5503'; END IF;
 PERFORM id FROM public.koinon_chat_runs WHERE id=run_key AND tenant_id=tenant_key AND thread_id=thread_key
  FOR UPDATE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION 'run changed' USING ERRCODE='P5503'; END IF;
 SELECT count(*) INTO n FROM (SELECT id FROM public.koinon_chat_tool_results WHERE run_id=run_key LIMIT
  2001) bounded;
 IF n>2000 THEN RAISE EXCEPTION 'result lock bound' USING ERRCODE='P5501'; END IF;
 PERFORM m.id FROM public.koinon_chat_messages m JOIN public.koinon_chat_runs u
  ON m.id IN(u.message_id,u.user_message_id) WHERE u.id=run_key ORDER BY m.id FOR UPDATE OF m NOWAIT;
 PERFORM id FROM public.koinon_chat_tool_results WHERE run_id=run_key ORDER BY id FOR UPDATE NOWAIT;
 IF NOT EXISTS(SELECT FROM public.koinon_chat_tool_results WHERE id=release_id AND run_id=run_key AND
  kind='answer_release') THEN
  RAISE EXCEPTION 'release changed' USING ERRCODE='P5503'; END IF;
END $$
"""

MAINTENANCE_PREPARE_SQL = PREPARE_BACKFILL_SQL.replace(
    "-- Caller source/canonical fences and transaction timeouts precede these locks.",
    "-- This entrypoint acquires its own canonical/source fence before chat parents.",
).replace(
    "public.koinon_lock_release_proof(release_id)", "public.koinon_lock_release_maintenance(release_id)"
)
MAINTENANCE_BACKFILL_SQL = BACKFILL_SQL.replace(
    "public.koinon_lock_release_proof(release_id)", "public.koinon_lock_release_maintenance(release_id)"
)

RETRY_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_defer_release_projection(job text,claim text,job_revision integer,
 release_id text,release_created_at timestamptz,reason_code text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE j public.koinon_answer_release_projection_jobs%ROWTYPE; next_key record; old_retry record;
 epoch text; tenant_key text; run_key text; attempts integer; retries integer;
BEGIN
 PERFORM public.koinon_check_release_projection_claim(release_id,job,claim,job_revision,true);
 SELECT * INTO j FROM public.koinon_answer_release_projection_jobs WHERE job_id=job AND
  projection_version=1;
 SELECT coverage_epoch INTO epoch FROM public.koinon_answer_release_coverage_jobs WHERE job_id=job AND
  projection_version=1;
 IF reason_code IS NULL OR reason_code NOT
  IN('contention','stale_state','oversize','ambiguous','infrastructure',
   'unprojectable','database_unavailable','projection_unavailable') THEN
  RAISE EXCEPTION 'bounded retry reason required' USING ERRCODE='P5504'; END IF;
 SELECT * INTO old_retry FROM public.koinon_answer_release_projection_retries
  WHERE job_id=job AND projection_version=1 AND release_result_id=release_id;
 SELECT r.created_at,r.id INTO next_key FROM public.koinon_chat_tool_results r
  JOIN public.koinon_chat_runs u ON u.id=r.run_id WHERE r.kind='answer_release'
   AND (j.tenant_id IS NULL OR j.tenant_id=u.tenant_id)
   AND (r.created_at,r.id)<=(j.high_water_created_at,j.high_water_release_id)
   AND (j.cursor_created_at IS NULL OR (r.created_at,r.id)>(j.cursor_created_at,j.cursor_release_id))
  ORDER BY r.created_at,r.id LIMIT 1;
 IF old_retry IS NULL AND (next_key.id IS DISTINCT FROM release_id OR next_key.created_at IS DISTINCT FROM
  release_created_at) THEN
  RAISE EXCEPTION 'retry must account the next discovery key' USING ERRCODE='P5504'; END IF;
 SELECT u.tenant_id,r.run_id INTO tenant_key,run_key FROM public.koinon_chat_tool_results r
  JOIN public.koinon_chat_runs u ON u.id=r.run_id WHERE r.id=release_id AND r.created_at=release_created_at;
 IF NOT FOUND THEN RAISE EXCEPTION 'retry identity changed' USING ERRCODE='P5504'; END IF;
 SELECT count(*) INTO retries FROM public.koinon_answer_release_projection_retries WHERE job_id=job AND
  projection_version=1;
 IF old_retry IS NULL AND retries>=1000 THEN RAISE EXCEPTION 'retry capacity reached' USING
  ERRCODE='P5505'; END IF;
 attempts:=coalesce(old_retry.attempt_count,0)+1;
 INSERT INTO public.koinon_answer_release_projection_retries
  VALUES(job,1,release_id,tenant_key,run_key,release_created_at,epoch,reason_code,attempts,
   clock_timestamp()+make_interval(secs=>CASE WHEN attempts>=6 THEN 30 ELSE power(2,attempts-1)::integer
  END))
 ON CONFLICT(job_id,projection_version,release_result_id) DO UPDATE SET
  reason=EXCLUDED.reason,attempt_count=EXCLUDED.attempt_count,next_retry_at=EXCLUDED.next_retry_at;
 UPDATE public.koinon_answer_release_projection_jobs SET
  cursor_created_at=CASE WHEN old_retry IS NULL THEN release_created_at ELSE cursor_created_at END,
  cursor_release_id=CASE WHEN old_retry IS NULL THEN release_id ELSE cursor_release_id END,
  blocked=blocked+1,scanned=scanned+1,revision=revision+1,updated_at=clock_timestamp(),state='running'
 WHERE job_id=job AND projection_version=1;
 RETURN public.koinon_release_projection_claim_value(job);
END $$
"""

RETAINED_FINGERPRINT_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_release_retained_fingerprint(release_id text)
RETURNS text LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public AS $$
 WITH context AS (
  SELECT u.*,t.subject,t.tenant_id AS thread_tenant FROM public.koinon_chat_tool_results r
  JOIN public.koinon_chat_runs u ON u.id=r.run_id JOIN public.koinon_chat_threads t ON t.id=u.thread_id
  WHERE r.id=release_id AND r.kind='answer_release'
 ), results AS (
  SELECT jsonb_agg(jsonb_build_array(r.id,r.kind,public.koinon_release_native_hash('pin',
    jsonb_build_array(r.id,r.run_id,r.kind,r.payload::text))) ORDER BY r.id) AS value
  FROM context c JOIN public.koinon_chat_tool_results r ON r.run_id=c.id
 ), messages AS (
  SELECT jsonb_agg(jsonb_build_array(m.id,m.thread_id,m.role,public.koinon_release_native_hash('message',
    jsonb_build_array(m.id,m.thread_id,m.role,m.text,m.citations::text,
      m.artifacts::text,m.answer_policy::text))) ORDER BY m.id) AS value
  FROM context c JOIN public.koinon_chat_messages m ON m.id IN(c.message_id,c.user_message_id)
 ), events AS (
  SELECT jsonb_agg(jsonb_build_array(e.id,e.sequence,e.type,e.data::text) ORDER BY e.sequence,e.id) AS value
  FROM context c JOIN public.koinon_chat_events e ON e.run_id=c.id
 )
 SELECT public.koinon_release_native_hash('classification',jsonb_build_array(c.id,c.tenant_id,c.thread_id,
  c.subject,c.thread_tenant,c.message_id,c.user_message_id,c.reader_source_selection::text,r.value,m.value,e.value))
 FROM context c CROSS JOIN results r CROSS JOIN messages m CROSS JOIN events e
$$
"""

COVERAGE_CHECKPOINT_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_checkpoint_release_coverage(job text,claim text,job_revision
  integer,
 release_id text,release_created_at timestamptz,outcome text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE j public.koinon_answer_release_projection_jobs%ROWTYPE; next_key record; retry boolean;
 tenant_key text; run_key text; epoch text; fingerprint text;
BEGIN
 IF outcome='blocked' THEN RETURN public.koinon_defer_release_projection(job,claim,job_revision,release_id,
   release_created_at,'unprojectable'); END IF;
 IF outcome IS NULL OR outcome NOT IN('projected','already_present','invalid','provenance_incomplete') THEN
  RAISE EXCEPTION 'unknown terminal classification' USING ERRCODE='P5504'; END IF;
 PERFORM public.koinon_check_release_projection_claim(release_id,job,claim,job_revision,false);
 PERFORM public.koinon_lock_release_maintenance(release_id);
 PERFORM public.koinon_check_release_projection_claim(release_id,job,claim,job_revision,true);
 SELECT * INTO j FROM public.koinon_answer_release_projection_jobs WHERE job_id=job AND
  projection_version=1;
 SELECT coverage_epoch INTO epoch FROM public.koinon_answer_release_coverage_jobs WHERE job_id=job AND
  projection_version=1;
 SELECT EXISTS(SELECT FROM public.koinon_answer_release_projection_retries
  WHERE job_id=job AND projection_version=1 AND release_result_id=release_id AND
  created_at=release_created_at) INTO retry;
 SELECT r.created_at,r.id INTO next_key FROM public.koinon_chat_tool_results r
  JOIN public.koinon_chat_runs u ON u.id=r.run_id WHERE r.kind='answer_release'
   AND (j.tenant_id IS NULL OR j.tenant_id=u.tenant_id)
   AND (r.created_at,r.id)<=(j.high_water_created_at,j.high_water_release_id)
   AND (j.cursor_created_at IS NULL OR (r.created_at,r.id)>(j.cursor_created_at,j.cursor_release_id))
  ORDER BY r.created_at,r.id LIMIT 1;
 IF NOT retry AND (next_key.id IS DISTINCT FROM release_id OR next_key.created_at IS DISTINCT FROM
  release_created_at) THEN
  RAISE EXCEPTION 'checkpoint must account the next discovery key' USING ERRCODE='P5504'; END IF;
 SELECT u.tenant_id,r.run_id INTO tenant_key,run_key FROM public.koinon_chat_tool_results r
  JOIN public.koinon_chat_runs u ON u.id=r.run_id WHERE r.id=release_id AND r.created_at=release_created_at;
 IF NOT FOUND THEN RAISE EXCEPTION 'classification identity changed' USING ERRCODE='P5504'; END IF;
 IF outcome IN('projected','already_present') AND NOT EXISTS(SELECT FROM
  public.koinon_answer_release_proofs p
  WHERE p.release_result_id=release_id AND p.projection_version=1
   AND encode(p.state_sha256,'hex')=public.koinon_capture_release_proof(release_id)->>'state_sha256') THEN
  RAISE EXCEPTION 'successful checkpoint requires current proof' USING ERRCODE='P5504'; END IF;
 IF outcome IN('invalid','provenance_incomplete') THEN
  fingerprint:=public.koinon_release_retained_fingerprint(release_id);
  IF fingerprint IS NULL THEN RAISE EXCEPTION 'classification identity unavailable' USING ERRCODE='P5503';
  END IF;
  INSERT INTO public.koinon_answer_release_projection_classifications
   VALUES(job,1,release_id,tenant_key,run_key,release_created_at,epoch,outcome,decode(fingerprint,'hex'))
  ON CONFLICT(job_id,projection_version,release_result_id) DO UPDATE SET
   tenant_id=EXCLUDED.tenant_id,run_id=EXCLUDED.run_id,created_at=EXCLUDED.created_at,
   coverage_epoch=EXCLUDED.coverage_epoch,outcome=EXCLUDED.outcome,native_sha256=EXCLUDED.native_sha256;
 END IF;
 DELETE FROM public.koinon_answer_release_projection_retries WHERE job_id=job AND projection_version=1
  AND release_result_id=release_id;
 UPDATE public.koinon_answer_release_projection_jobs SET
  cursor_created_at=CASE WHEN NOT retry THEN release_created_at ELSE cursor_created_at END,
  cursor_release_id=CASE WHEN NOT retry THEN release_id ELSE cursor_release_id END,
  scanned=scanned+1,projected=projected+(outcome='projected')::int,
  already_present=already_present+(outcome='already_present')::int,
  invalid=invalid+(outcome='invalid')::int,revision=revision+1,updated_at=clock_timestamp()
 WHERE job_id=job AND projection_version=1 RETURNING * INTO j;
 IF NOT EXISTS(SELECT FROM public.koinon_answer_release_projection_retries WHERE job_id=job AND
  projection_version=1)
  AND NOT EXISTS(SELECT FROM public.koinon_chat_tool_results r JOIN public.koinon_chat_runs u ON
  u.id=r.run_id
   WHERE r.kind='answer_release' AND (j.tenant_id IS NULL OR u.tenant_id=j.tenant_id)
   AND (r.created_at,r.id)<=(j.high_water_created_at,j.high_water_release_id)
   AND (j.cursor_created_at IS NULL OR (r.created_at,r.id)>(j.cursor_created_at,j.cursor_release_id))) THEN
  UPDATE public.koinon_answer_release_projection_jobs SET state='complete' WHERE job_id=job AND
  projection_version=1;
 END IF;
 RETURN public.koinon_release_projection_claim_value(job);
END $$
"""

CUTOVER_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_cutover_release_proofs(schema_key text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE epoch_key text; enabled boolean; stored_schema text;
BEGIN
 IF schema_key IS NULL OR schema_key !~ '^[a-f0-9]{64}$' THEN
  RAISE EXCEPTION 'schema/source identity required' USING ERRCODE='P5504'; END IF;
 LOCK TABLE public.koinon_chat_tool_results IN SHARE ROW EXCLUSIVE MODE NOWAIT;
 SELECT epoch,proof_required,schema_identity INTO epoch_key,enabled,stored_schema
  FROM public.koinon_answer_release_coverage_epochs WHERE projection_version=1 FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'cutover sentinel missing' USING ERRCODE='P5504'; END IF;
 IF enabled THEN
  IF stored_schema<>schema_key THEN RAISE EXCEPTION 'cutover identity already fixed' USING ERRCODE='P5504';
  END IF;
  RETURN epoch_key;
 END IF;
 epoch_key:=gen_random_uuid()::text;
 UPDATE public.koinon_answer_release_coverage_epochs SET epoch=epoch_key,schema_identity=schema_key,
  proof_required=true,created_at=clock_timestamp() WHERE projection_version=1;
 RETURN epoch_key;
END $$
"""

CUTOVER_GUARD_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_release_requires_proof()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE required boolean; current_state jsonb;
BEGIN
 IF NEW.kind<>'answer_release' THEN RETURN NULL; END IF;
 -- Locking reads detect old repeatable-read snapshots through serialization failure.
 SELECT proof_required INTO required FROM public.koinon_answer_release_coverage_epochs
  WHERE projection_version=1 FOR SHARE;
 IF coalesce(required,false) THEN
  current_state:=public.koinon_capture_release_proof(NEW.id);
  IF current_state IS NULL OR NOT EXISTS(SELECT FROM public.koinon_answer_release_proofs
   WHERE release_result_id=NEW.id AND projection_version=1
    AND encode(state_sha256,'hex')=current_state->>'state_sha256') THEN
   RAISE EXCEPTION 'publisher cutover requires an exact transactional proof' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NULL;
END $$
"""

COVERAGE_STATUS_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_release_projection_coverage(job text)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE j public.koinon_answer_release_projection_jobs%ROWTYPE; epoch text; current_epoch text;
 pending integer; next_at timestamptz; missing text[]; exhausted boolean;
BEGIN
 SELECT * INTO j FROM public.koinon_answer_release_projection_jobs WHERE job_id=job AND
  projection_version=1;
 IF NOT FOUND THEN RAISE EXCEPTION 'unknown coverage job' USING ERRCODE='P5504'; END IF;
 SELECT coverage_epoch INTO epoch FROM public.koinon_answer_release_coverage_jobs WHERE job_id=job AND
  projection_version=1;
 SELECT e.epoch INTO current_epoch FROM public.koinon_answer_release_coverage_epochs e WHERE
  projection_version=1 AND proof_required;
 SELECT count(*),min(next_retry_at) INTO pending,next_at FROM
  public.koinon_answer_release_projection_retries
  WHERE job_id=job AND projection_version=1;
 SELECT NOT EXISTS(SELECT FROM public.koinon_chat_tool_results r JOIN public.koinon_chat_runs u ON
  u.id=r.run_id
  WHERE r.kind='answer_release' AND (j.tenant_id IS NULL OR u.tenant_id=j.tenant_id)
   AND (r.created_at,r.id)<=(j.high_water_created_at,j.high_water_release_id)
   AND (j.cursor_created_at IS NULL OR (r.created_at,r.id)>(j.cursor_created_at,j.cursor_release_id))) INTO
  exhausted;
 SELECT coalesce(array_agg(id ORDER BY created_at,id),'{}') INTO missing FROM (
  SELECT r.id,r.created_at FROM public.koinon_chat_tool_results r JOIN public.koinon_chat_runs u ON
  u.id=r.run_id
  LEFT JOIN public.koinon_answer_release_proofs p ON p.release_result_id=r.id AND p.projection_version=1
  LEFT JOIN public.koinon_answer_release_projection_classifications c ON c.job_id=job
   AND c.projection_version=1 AND c.release_result_id=r.id AND c.coverage_epoch IS NOT DISTINCT FROM epoch
  WHERE r.kind='answer_release' AND (j.tenant_id IS NULL OR u.tenant_id=j.tenant_id)
   AND NOT (coalesce(p.release_result_id IS NOT NULL
    AND encode(p.state_sha256,'hex')=public.koinon_capture_release_proof(r.id)->>'state_sha256',false)
    OR coalesce(c.release_result_id IS NOT NULL AND c.tenant_id=u.tenant_id AND c.run_id=r.run_id AND
  c.created_at=r.created_at
     AND encode(c.native_sha256,'hex')=public.koinon_release_retained_fingerprint(r.id),false))
  ORDER BY r.created_at,r.id LIMIT 26
 ) absent;
 RETURN jsonb_build_object('job_id',job,'coverage_epoch',epoch,'discovery_complete',exhausted,
  'unresolved_count',pending,'capacity_reached',pending>=1000,'next_retry_at',next_at,
  'ready',epoch IS NOT NULL AND epoch=current_epoch AND j.state='complete' AND exhausted AND pending=0 AND
  cardinality(missing)=0,
  'missing_release_ids',to_jsonb(missing[1:25]),'more',cardinality(missing)>25);
END $$
"""

COVERAGE_MUTATION_GUARD_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_release_coverage_mutation_guard()
RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
BEGIN
 IF current_user<>'koinon_release_proof_owner' OR TG_OP='TRUNCATE'
  OR (TG_TABLE_NAME='koinon_answer_release_coverage_jobs' AND TG_OP<>'INSERT') THEN
  RAISE EXCEPTION 'coverage state requires its restricted entrypoint' USING ERRCODE='42501'; END IF;
 IF TG_TABLE_NAME='koinon_answer_release_coverage_epochs' AND TG_OP<>'INSERT' THEN
  IF TG_OP<>'UPDATE' OR OLD.proof_required OR NOT NEW.proof_required
   OR NEW.projection_version<>OLD.projection_version OR NEW.epoch=OLD.epoch THEN
   RAISE EXCEPTION 'cutover transition is irreversible' USING ERRCODE='42501'; END IF;
 END IF;
 RETURN CASE WHEN TG_OP='DELETE' THEN OLD ELSE NEW END;
END $$
"""

COVERAGE_FUNCTIONS = (
    ("koinon_release_projection_claim_value(text)", COVERAGE_JOB_SQL),
    ("koinon_claim_release_coverage(text,text,text,text)", COVERAGE_CLAIM_SQL),
    ("koinon_release_coverage_candidates(text,text,integer,integer,boolean)", COVERAGE_CANDIDATES_SQL),
    ("koinon_check_release_projection_claim(text,text,text,integer,boolean)", COVERAGE_CHECK_SQL),
    ("koinon_lock_release_maintenance(text)", MAINTENANCE_FENCE_SQL),
    ("koinon_prepare_release_backfill(text,text,text,integer)", MAINTENANCE_PREPARE_SQL),
    ("koinon_backfill_release_proof(text,text,text,text,integer)", MAINTENANCE_BACKFILL_SQL),
    ("koinon_defer_release_projection(text,text,integer,text,timestamptz,text)", RETRY_SQL),
    ("koinon_release_retained_fingerprint(text)", RETAINED_FINGERPRINT_SQL),
    ("koinon_checkpoint_release_coverage(text,text,integer,text,timestamptz,text)", COVERAGE_CHECKPOINT_SQL),
    ("koinon_cutover_release_proofs(text)", CUTOVER_SQL),
    ("koinon_release_requires_proof()", CUTOVER_GUARD_SQL),
    ("koinon_release_projection_coverage(text)", COVERAGE_STATUS_SQL),
    ("koinon_release_coverage_mutation_guard()", COVERAGE_MUTATION_GUARD_SQL),
    (
        "koinon_release_projection_candidates(text,text,integer,integer)",
        r"""
CREATE OR REPLACE FUNCTION public.koinon_release_projection_candidates(
 job text,claim text,job_revision integer,batch_limit integer)
RETURNS SETOF jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT * FROM public.koinon_release_coverage_candidates(job,claim,job_revision,batch_limit,false)
$$
""",
    ),
    (
        "koinon_checkpoint_release_projection(text,text,integer,text,timestamptz,text)",
        r"""
CREATE OR REPLACE FUNCTION public.koinon_checkpoint_release_projection(
 job text,claim text,job_revision integer,release_id text,release_created_at timestamptz,outcome text)
RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT public.koinon_checkpoint_release_coverage(
  job,claim,job_revision,release_id,release_created_at,outcome)
$$
""",
    ),
)

# Installed by the next forward migration; native0060 retains its original fence.
COMPLETE_MAINTENANCE_FENCE_SQL = (
    MAINTENANCE_FENCE_SQL.replace(
        "selected_connections jsonb;",
        "selected_connections jsonb; invalid_ancestry boolean; oversized_ancestry boolean;",
    )
    .replace(
        "WITH RECURSIVE ancestry AS (",
        """IF EXISTS(SELECT FROM jsonb_array_elements(refs) ref WHERE NOT EXISTS(
  SELECT FROM public.lattice_catalog c WHERE c.id=ref->>'asset_id' AND c.tenant_id=tenant_key)) THEN
  RAISE EXCEPTION 'retained asset missing' USING ERRCODE='P5503'; END IF;
 WITH RECURSIVE ancestry AS (""",
    )
    .replace(
        "SELECT coalesce(array_agg(id ORDER BY id),'{}') INTO folders FROM bounded;",
        """SELECT coalesce(array_agg(id ORDER BY id),'{}'),
  EXISTS(SELECT FROM ancestry a WHERE a.parent_id IS NOT NULL AND
    (a.parent_id=ANY(a.path) OR NOT EXISTS(SELECT FROM public.lattice_catalog p
      WHERE p.id=a.parent_id AND p.tenant_id=tenant_key))),
  EXISTS(SELECT FROM ancestry a WHERE cardinality(a.path)=32 AND a.parent_id IS NOT NULL)
 INTO folders,invalid_ancestry,oversized_ancestry FROM bounded;
 IF invalid_ancestry THEN
  RAISE EXCEPTION 'incomplete or cyclic catalog ancestry' USING ERRCODE='P5503'; END IF;
 IF oversized_ancestry THEN RAISE EXCEPTION 'catalog ancestry exceeds32' USING ERRCODE='P5501'; END IF;""",
    )
    .replace(
        "ORDER BY mapping_id FOR UPDATE NOWAIT;",
        """ORDER BY mapping_id FOR UPDATE NOWAIT;
 GET DIAGNOSTICS n=ROW_COUNT;
 IF n<>cardinality(mappings) THEN
  RAISE EXCEPTION 'mapping sync-state association changed' USING ERRCODE='P5503'; END IF;""",
    )
)


MEMORY_CAPTURE_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_capture_release_memory(release_id text)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE answer jsonb; h jsonb; m public.koinon_chat_memory_manifests%ROWTYPE;
 body jsonb; dependencies jsonb; turns jsonb; manifest jsonb; observed jsonb; bytes bigint; n integer;
BEGIN
 answer:=public.koinon_capture_release_proof(release_id);
 IF answer IS NULL THEN RETURN NULL; END IF;
 h:=answer->'header';
 SELECT * INTO m FROM public.koinon_chat_memory_manifests WHERE generation_id=h->>'generation_id';
 IF NOT FOUND THEN
  observed:=jsonb_build_object('release_id',release_id,'answer_state_sha256',answer->>'state_sha256',
   'memory_projection_version',1,'state',CASE WHEN h->>'generation_id' IS NULL THEN 'generation_free'
     ELSE 'manifest_absent' END,'manifest',NULL,'dependencies','[]'::jsonb,'turns','[]'::jsonb);
 ELSE
  IF (m.run_id,m.tenant_id,m.subject,m.thread_id,m.generation_id,m.start_sequence) IS DISTINCT FROM
    (h->>'run_id',h->>'tenant_id',h->>'owner_subject',h->>'thread_id',h->>'generation_id',
     (h->>'generation_start_sequence')::integer) THEN
   RAISE EXCEPTION 'memory manifest parent mismatch' USING ERRCODE='P5503'; END IF;
  bytes:=octet_length(m.manifest_json::text);
  IF bytes>16777216 THEN RAISE EXCEPTION 'memory capture byte bound' USING ERRCODE='P5501'; END IF;
  body:=m.manifest_json::jsonb;
  IF jsonb_typeof(body->'dependencies') IS DISTINCT FROM 'array'
   OR jsonb_typeof(body->'turns') IS DISTINCT FROM 'array'
   OR jsonb_array_length(body->'dependencies')>128 OR jsonb_array_length(body->'turns')>20
   OR jsonb_typeof(body->'asset_ids') IS DISTINCT FROM 'array'
   OR jsonb_array_length(body->'asset_ids')>128
   OR jsonb_typeof(body->'knowledge_scope') IS DISTINCT FROM 'object'
   OR (body->'knowledge_scope')-ARRAY['workspace_id','project_id','collection_id','asset_ids']<>'{}'
   OR jsonb_typeof(body->'effective_policy') IS DISTINCT FROM 'object'
   OR (body->'effective_policy')-ARRAY['allow_project_memory','max_history_messages',
      'max_history_tokens','max_project_memory_messages']<>'{}' THEN
   RAISE EXCEPTION 'memory identity shape or count bound' USING ERRCODE='P5501'; END IF;
  IF EXISTS(SELECT FROM jsonb_array_elements(body->'dependencies') d
    WHERE jsonb_typeof(d->'result_pins') IS DISTINCT FROM 'array'
      OR jsonb_array_length(d->'result_pins')>128) THEN
   RAISE EXCEPTION 'memory pin membership bound' USING ERRCODE='P5501'; END IF;
  WITH deps AS MATERIALIZED (SELECT d FROM jsonb_array_elements(body->'dependencies') d),
  pins AS MATERIALIZED (SELECT DISTINCT p->>'id' AS id FROM deps,
    LATERAL jsonb_array_elements(d->'result_pins') p)
  SELECT count(*),bytes+coalesce(sum(octet_length(r.payload::text)),0) INTO n,bytes FROM pins
   LEFT JOIN public.koinon_chat_tool_results r ON r.id=pins.id;
  IF n>1024 OR bytes>16777216 THEN
   RAISE EXCEPTION 'memory remembered material bound' USING ERRCODE='P5501'; END IF;
  IF EXISTS(SELECT FROM jsonb_array_elements(body->'dependencies') d,
    LATERAL jsonb_array_elements(d->'result_pins') p
    LEFT JOIN public.koinon_chat_tool_results r ON r.id=p->>'id'
    WHERE r.id IS NULL OR r.run_id IS DISTINCT FROM d->>'run_id') THEN
   RAISE EXCEPTION 'memory result association missing' USING ERRCODE='P5503'; END IF;
  WITH deps AS MATERIALIZED (SELECT DISTINCT d->>'generation_id' AS generation_id,d->>'run_id' AS run_id
    FROM jsonb_array_elements(body->'dependencies') d)
  SELECT bytes+coalesce(sum(coalesce(octet_length(g.payload::text),0)
   +coalesce(octet_length(dm.manifest_json::text),0)+coalesce(octet_length(u.scope::text),0)),0)
   INTO bytes FROM deps
   LEFT JOIN public.koinon_chat_tool_results g ON g.id=deps.generation_id
   LEFT JOIN public.koinon_chat_memory_manifests dm ON dm.generation_id=deps.generation_id
   LEFT JOIN public.koinon_chat_runs u ON u.id=deps.run_id;
  IF bytes>16777216 THEN RAISE EXCEPTION 'memory dependency material bound' USING ERRCODE='P5501'; END IF;
  WITH deps AS MATERIALIZED (SELECT d,ordinality-1 AS ordinal
    FROM jsonb_array_elements(body->'dependencies') WITH ORDINALITY x(d,ordinality)),
  named AS MATERIALIZED (
   SELECT DISTINCT id FROM deps,LATERAL unnest(ARRAY[d->>'user_message_id',d->>'answer_message_id']) id
  ) SELECT bytes+coalesce(sum(octet_length(message.text)),0) INTO bytes FROM named
    JOIN public.koinon_chat_messages message ON message.id=named.id;
  IF bytes>16777216 THEN RAISE EXCEPTION 'memory message material bound' USING ERRCODE='P5501'; END IF;
  WITH deps AS MATERIALIZED (SELECT d,ordinality-1 AS ordinal
    FROM jsonb_array_elements(body->'dependencies') WITH ORDINALITY x(d,ordinality)),
  pins AS (
   SELECT d.ordinal,coalesce(jsonb_agg(jsonb_build_object('id',p->>'id','run_id',r.run_id,'kind',r.kind,
    'sha256',p->>'sha256','native_sha256',public.koinon_release_native_hash('memory-pin-v1',
      jsonb_build_array(p->>'id',r.id,r.run_id,r.kind,r.payload::text))) ORDER BY position)
     FILTER(WHERE p IS NOT NULL),'[]') AS values
   FROM deps d LEFT JOIN LATERAL jsonb_array_elements(d.d->'result_pins')
    WITH ORDINALITY x(p,position) ON true
   LEFT JOIN public.koinon_chat_tool_results r ON r.id=p->>'id'
   GROUP BY d.ordinal
  ) SELECT coalesce(jsonb_agg(jsonb_build_object(
    'ordinal',d.ordinal,'run_id',d.d->>'run_id','thread_id',d.d->>'thread_id',
    'generation_id',d.d->'generation_id','user_message_id',d.d->>'user_message_id',
    'answer_message_id',d.d->>'answer_message_id','user_sha256',d.d->>'user_sha256',
    'answer_sha256',d.d->>'answer_sha256','answer_included',d.d->'answer_included',
    'scope_sha256',d.d->>'scope_sha256','source_manifest_sha256',d.d->'source_manifest_sha256',
    'attachment_sha256',d.d->>'attachment_sha256','origin_token_id',d.d->'origin_token_id',
    'result_pins',pins.values,'native_sha256',public.koinon_release_native_hash('memory-dependency-v1',
     jsonb_build_array(d.d->>'run_id',u.id,u.tenant_id,u.thread_id,u.user_message_id,u.message_id,u.scope::text,
      a.id,a.thread_id,a.role,a.text,b.id,b.thread_id,b.role,b.text,
      g.id,g.run_id,g.kind,g.payload::text,g.created_at,
      dm.id,dm.generation_id,dm.run_id,dm.tenant_id,dm.subject,dm.thread_id,dm.folder_id,
      dm.policy_version,dm.start_sequence,dm.scope_sha256,dm.manifest_sha256,dm.manifest_json::text))
   ) ORDER BY d.ordinal),'[]') INTO dependencies FROM deps d JOIN pins ON pins.ordinal=d.ordinal
   LEFT JOIN public.koinon_chat_runs u ON u.id=d.d->>'run_id'
   LEFT JOIN public.koinon_chat_messages a ON a.id=d.d->>'user_message_id'
   LEFT JOIN public.koinon_chat_messages b ON b.id=d.d->>'answer_message_id'
   LEFT JOIN public.koinon_chat_tool_results g ON g.id=d.d->>'generation_id'
   LEFT JOIN public.koinon_chat_memory_manifests dm ON dm.generation_id=d.d->>'generation_id';
  IF EXISTS(SELECT FROM jsonb_array_elements(body->'turns') t WHERE
    (SELECT count(*) FROM jsonb_array_elements(body->'dependencies') d WHERE d=t)<>1) THEN
   RAISE EXCEPTION 'memory turn membership mismatch' USING ERRCODE='P5503'; END IF;
  SELECT coalesce(jsonb_agg(d.ordinality-1 ORDER BY t.ordinality),'[]') INTO turns
   FROM jsonb_array_elements(body->'turns') WITH ORDINALITY t(value,ordinality)
   JOIN jsonb_array_elements(body->'dependencies') WITH ORDINALITY d(value,ordinality) ON d.value=t.value;
  manifest:=jsonb_build_object('id',m.id,'generation_id',m.generation_id,'run_id',m.run_id,
   'tenant_id',m.tenant_id,'subject',m.subject,'thread_id',m.thread_id,'folder_id',m.folder_id,
   'policy_version',m.policy_version,'start_sequence',m.start_sequence,'scope_sha256',m.scope_sha256,
   'manifest_sha256',m.manifest_sha256,'native_sha256',public.koinon_release_native_hash('memory-manifest-v1',
    jsonb_build_array(m.id,m.generation_id,m.run_id,m.tenant_id,m.subject,m.thread_id,m.folder_id,
     m.policy_version,m.start_sequence,m.scope_sha256,m.manifest_sha256,m.manifest_json::text)),
   'mode',body->'mode','folder_revision',body->'folder_revision',
   'organization_policy_revision',body->'organization_policy_revision','effective_policy',body->'effective_policy',
   'knowledge_scope',body->'knowledge_scope','asset_ids',body->'asset_ids','origin_token_id',body->'origin_token_id',
   'has_turns',jsonb_array_length(turns)>0,'authority_sha256',body->'authority_sha256');
  observed:=jsonb_build_object('release_id',release_id,'answer_state_sha256',answer->>'state_sha256',
   'memory_projection_version',1,'state','manifest_present','manifest',manifest,
   'dependencies',dependencies,'turns',turns);
 END IF;
 IF octet_length(observed::text)>4194304 THEN
  RAISE EXCEPTION 'memory identity byte bound' USING ERRCODE='P5501'; END IF;
 RETURN observed||jsonb_build_object('native_state_sha256',
   public.koinon_release_native_hash('memory-state-v1',observed));
END $$
"""


MEMORY_STORED_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_stored_release_memory(release_id text)
RETURNS jsonb LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public AS $$
 WITH pins AS (
  SELECT dependency_ordinal,jsonb_agg(to_jsonb(p)-ARRAY['release_result_id','release_projection_version',
    'memory_projection_version','dependency_ordinal','ordinal'] ORDER BY ordinal) AS values
  FROM public.koinon_answer_memory_pins p WHERE release_result_id=release_id
   AND release_projection_version=1 AND memory_projection_version=1 GROUP BY dependency_ordinal
 ), dependencies AS (
  SELECT jsonb_agg((to_jsonb(d)-ARRAY['release_result_id','release_projection_version',
   'memory_projection_version'])||jsonb_build_object('result_pins',coalesce(p.values,'[]'))
   ORDER BY d.ordinal) AS values FROM public.koinon_answer_memory_dependencies d
  LEFT JOIN pins p ON p.dependency_ordinal=d.ordinal WHERE d.release_result_id=release_id
   AND d.release_projection_version=1 AND d.memory_projection_version=1
 ) SELECT jsonb_build_object('release_id',h.release_result_id,'memory_projection_version',1,
  'answer_state_sha256',encode(h.answer_state_sha256,'hex'),'state',h.state,
  'manifest',to_jsonb(m)-ARRAY['release_result_id','release_projection_version','memory_projection_version'],
  'dependencies',coalesce(d.values,'[]'),'turns',coalesce((
    SELECT jsonb_agg(dependency_ordinal ORDER BY ordinal)
    FROM public.koinon_answer_memory_turns WHERE release_result_id=release_id
     AND release_projection_version=1 AND memory_projection_version=1),'[]'),
  'native_state_sha256',encode(h.native_state_sha256,'hex'))
 FROM public.koinon_answer_memory_attestations h
 LEFT JOIN public.koinon_answer_memory_manifests m USING
  (release_result_id,release_projection_version,memory_projection_version) CROSS JOIN dependencies d
 WHERE h.release_result_id=release_id AND h.release_projection_version=1 AND h.memory_projection_version=1
$$
"""

MEMORY_STORE_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_store_release_memory(expected jsonb,writer text,worker text,
 attempt_no integer,claim text)
RETURNS jsonb LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE observed jsonb; existing jsonb; header jsonb; keys jsonb; dep jsonb; pin jsonb; pos integer;
BEGIN
 IF current_user<>'koinon_release_proof_owner' THEN
  RAISE EXCEPTION 'private memory writer required' USING ERRCODE='42501'; END IF;
 IF octet_length(expected::text)>4194304 THEN
  RAISE EXCEPTION 'memory identity byte bound' USING ERRCODE='P5501'; END IF;
 observed:=public.koinon_capture_release_memory(expected->>'release_id');
 IF observed IS NULL OR observed IS DISTINCT FROM expected OR NOT EXISTS(
  SELECT FROM public.koinon_answer_release_proofs WHERE release_result_id=expected->>'release_id'
   AND projection_version=1 AND encode(state_sha256,'hex')=expected->>'answer_state_sha256') THEN
  RAISE EXCEPTION 'memory state or parent proof changed' USING ERRCODE='P5503'; END IF;
 existing:=public.koinon_stored_release_memory(expected->>'release_id');
 IF existing IS NOT NULL THEN
  IF existing IS DISTINCT FROM observed THEN
   RAISE EXCEPTION 'immutable memory attestation conflict' USING ERRCODE='P5503'; END IF;
  RETURN existing;
 END IF;
 keys:=jsonb_build_object('release_result_id',expected->>'release_id',
  'release_projection_version',1,'memory_projection_version',1);
 header:=keys||jsonb_build_object('answer_state_sha256','\x'||(expected->>'answer_state_sha256'),
  'native_state_sha256','\x'||(expected->>'native_state_sha256'),'state',expected->>'state',
  'verifier','python:memory-decode+remembered-pins:v1','writer_kind',writer,'worker_id',worker,
  'attempt',attempt_no,'maintenance_claim_id',claim,'created_at',clock_timestamp());
 INSERT INTO public.koinon_answer_memory_attestations SELECT
  (jsonb_populate_record(NULL::public.koinon_answer_memory_attestations,header)).*;
 IF expected->>'state'='manifest_present' THEN
  INSERT INTO public.koinon_answer_memory_manifests SELECT
   (jsonb_populate_record(NULL::public.koinon_answer_memory_manifests,keys||(expected->'manifest'))).*;
  FOR dep IN SELECT value FROM jsonb_array_elements(expected->'dependencies') LOOP
   INSERT INTO public.koinon_answer_memory_dependencies SELECT
    (jsonb_populate_record(NULL::public.koinon_answer_memory_dependencies,keys||(dep-'result_pins'))).*;
   FOR pin,pos IN SELECT value,ordinality::integer-1
     FROM jsonb_array_elements(dep->'result_pins') WITH ORDINALITY LOOP
    INSERT INTO public.koinon_answer_memory_pins SELECT
     (jsonb_populate_record(NULL::public.koinon_answer_memory_pins,
      keys||pin||jsonb_build_object('dependency_ordinal',dep->'ordinal','ordinal',pos))).*;
   END LOOP;
  END LOOP;
  INSERT INTO public.koinon_answer_memory_turns
   SELECT expected->>'release_id',1,1,ordinality::integer-1,value::integer
    FROM jsonb_array_elements(expected->'turns') WITH ORDINALITY;
 END IF;
 RETURN public.koinon_stored_release_memory(expected->>'release_id');
END $$
"""

MEMORY_IMMUTABLE_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_memory_attestation_immutable()
RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
BEGIN
 IF TG_OP<>'INSERT' OR current_user<>'koinon_release_proof_owner' THEN
  RAISE EXCEPTION 'memory attestations are immutable and privately published' USING ERRCODE='42501'; END IF;
 IF TG_TABLE_NAME NOT IN ('koinon_answer_memory_attestations','koinon_memory_origin_attestations')
  AND NOT EXISTS(SELECT FROM public.koinon_answer_memory_attestations
   WHERE release_result_id=NEW.release_result_id AND release_projection_version=NEW.release_projection_version
    AND memory_projection_version=NEW.memory_projection_version
    AND xmin::text=pg_current_xact_id()::text) THEN
  RAISE EXCEPTION 'memory children require new exact parent' USING ERRCODE='42501'; END IF;
 RETURN NEW;
END $$
"""

MEMORY_EXACT_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_memory_attestation_exact()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE expected jsonb; observed jsonb;
BEGIN
 expected:=public.koinon_stored_release_memory(NEW.release_result_id);
 observed:=public.koinon_capture_release_memory(NEW.release_result_id);
 IF expected IS NULL OR observed IS NULL OR expected IS DISTINCT FROM observed THEN
  RAISE EXCEPTION 'complete exact memory child set required' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END $$
"""

MEMORY_FUNCTIONS = (
    ("koinon_capture_release_memory(text)", MEMORY_CAPTURE_SQL),
    ("koinon_stored_release_memory(text)", MEMORY_STORED_SQL),
    ("koinon_store_release_memory(jsonb,text,text,integer,text)", MEMORY_STORE_SQL),
    ("koinon_memory_attestation_immutable()", MEMORY_IMMUTABLE_SQL),
    ("koinon_memory_attestation_exact()", MEMORY_EXACT_SQL),
)

INTEGRITY_LOCK_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_lock_release_integrity(require_fresh boolean)
RETURNS bigint LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE current_revision bigint;
BEGIN
 IF current_user<>'koinon_release_proof_owner' THEN
  RAISE EXCEPTION 'private integrity fence required' USING ERRCODE='42501'; END IF;
 IF require_fresh AND current_setting('transaction_isolation')<>'read committed' THEN
  RAISE EXCEPTION 'fresh READ COMMITTED integrity registration required' USING ERRCODE='P5504'; END IF;
 SELECT revision INTO current_revision FROM public.koinon_release_integrity_revision
  WHERE id=1 FOR UPDATE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION 'integrity revision sentinel missing' USING ERRCODE='P5504'; END IF;
 RETURN current_revision;
END $$
"""

INTEGRITY_MUTATION_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_release_integrity_mutation()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 PERFORM public.koinon_lock_release_integrity(false);
 UPDATE public.koinon_release_integrity_revision SET revision=revision+1 WHERE id=1;
 RETURN NULL;
END $$
"""

INTEGRITY_OPERATIONAL_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_release_integrity_operational_guard()
RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
BEGIN
 IF current_user<>'koinon_release_proof_owner' OR TG_OP='TRUNCATE' THEN
  RAISE EXCEPTION 'private integrity operation required' USING ERRCODE='42501'; END IF;
 IF TG_TABLE_NAME='koinon_release_integrity_revision' AND TG_OP='DELETE' THEN
  RAISE EXCEPTION 'integrity sentinel cannot be removed' USING ERRCODE='42501'; END IF;
 RETURN CASE WHEN TG_OP='DELETE' THEN OLD ELSE NEW END;
END $$
"""

INTEGRITY_FUNCTIONS = (
    ("koinon_lock_release_integrity(boolean)", INTEGRITY_LOCK_SQL),
    ("koinon_release_integrity_mutation()", INTEGRITY_MUTATION_SQL),
    ("koinon_release_integrity_operational_guard()", INTEGRITY_OPERATIONAL_SQL),
)

# Conservative until indexed dependency registration proves insert disjointness.
# Optional current authority (membership, grants, tokens, consent) is excluded.
INTEGRITY_MUTATION_TABLES = (
    "koinon_chat_threads",
    "koinon_chat_runs",
    "koinon_chat_messages",
    "koinon_chat_tool_results",
    "koinon_chat_events",
    "koinon_chat_memory_manifests",
    "koinon_chat_attachment_links",
    "lattice_catalog",
    "lattice_bindings",
    "koinon_content_mappings",
    "koinon_content_sync_states",
    "koinon_content_objects",
    "koinon_content_imports",
    "koinon_content_imported_assets",
    "koinon_content_imported_versions",
    "koinon_content_folder_bindings",
    "koinon_answer_release_proofs",
    "koinon_answer_release_proof_pins",
    "koinon_answer_release_proof_sources",
    "koinon_answer_release_projection_classifications",
)

MEMORY_KEYS_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_memory_fence_keys(run_key text)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE target public.koinon_chat_runs%ROWTYPE; owner_subject_key text; generation_key text; reset_at bigint;
 manifest public.koinon_chat_memory_manifests%ROWTYPE; body jsonb; deps jsonb; refs jsonb; connections jsonb;
 runs text[]; threads text[]; messages text[]; results text[]; manifests text[]; assets text[]; n integer;
 observation jsonb;
BEGIN
 SELECT * INTO target FROM public.koinon_chat_runs WHERE id=run_key;
 IF NOT FOUND THEN RAISE EXCEPTION 'memory target run missing' USING ERRCODE='P5503'; END IF;
 SELECT t.subject INTO owner_subject_key FROM public.koinon_chat_threads t
  WHERE t.id=target.thread_id AND t.tenant_id=target.tenant_id;
 IF NOT FOUND THEN RAISE EXCEPTION 'memory target thread missing' USING ERRCODE='P5503'; END IF;
 SELECT count(*) INTO n FROM (SELECT id FROM public.koinon_chat_tool_results
  WHERE run_id=run_key LIMIT 2001) bounded;
 IF n>2000 THEN RAISE EXCEPTION 'memory result lock bound' USING ERRCODE='P5501'; END IF;
 SELECT count(*) INTO n FROM (SELECT id FROM public.koinon_chat_events
  WHERE run_id=run_key LIMIT 10001) bounded;
 IF n>10000 THEN RAISE EXCEPTION 'memory event lock bound' USING ERRCODE='P5501'; END IF;
 SELECT coalesce(max(sequence),0) INTO reset_at FROM public.koinon_chat_events
  WHERE run_id=run_key AND type='message_reset';
 SELECT id INTO generation_key FROM public.koinon_chat_tool_results WHERE run_id=run_key
  AND kind='generation' AND (payload->'generation'->>'start_sequence')::bigint>=reset_at
  ORDER BY (payload->'generation'->>'start_sequence')::bigint DESC,created_at DESC,id DESC LIMIT 1;
 IF generation_key IS NOT NULL AND (SELECT count(*) FROM public.koinon_chat_tool_results r
  WHERE r.run_id=run_key AND r.kind='generation'
   AND (r.payload->'generation'->>'start_sequence')::bigint=(
    SELECT (selected.payload->'generation'->>'start_sequence')::bigint
    FROM public.koinon_chat_tool_results selected WHERE selected.id=generation_key))<>1 THEN
  RAISE EXCEPTION 'ambiguous memory generation' USING ERRCODE='P5501'; END IF;
 SELECT * INTO manifest FROM public.koinon_chat_memory_manifests WHERE generation_id=generation_key;
 IF FOUND THEN
  IF octet_length(manifest.manifest_json::text)>16777216 THEN
   RAISE EXCEPTION 'memory structural byte bound' USING ERRCODE='P5501'; END IF;
  body:=manifest.manifest_json::jsonb;
  IF jsonb_typeof(body->'dependencies') IS DISTINCT FROM 'array'
   OR jsonb_array_length(body->'dependencies')>128 THEN
   RAISE EXCEPTION 'memory structural dependency bound' USING ERRCODE='P5501'; END IF;
  deps:=body->'dependencies';
 ELSE body:='{}'; deps:='[]'; END IF;
 IF EXISTS(SELECT FROM jsonb_array_elements(deps) d
   WHERE jsonb_typeof(d->'result_pins') IS DISTINCT FROM 'array'
    OR jsonb_array_length(d->'result_pins')>128) THEN
  RAISE EXCEPTION 'memory structural pin bound' USING ERRCODE='P5501'; END IF;
 SELECT array_agg(id ORDER BY id) INTO runs FROM (
  SELECT run_key AS id UNION SELECT d->>'run_id' FROM jsonb_array_elements(deps) d) ids;
 IF cardinality(runs)>200 OR array_position(runs,NULL) IS NOT NULL THEN
  RAISE EXCEPTION 'memory run identity bound' USING ERRCODE='P5501'; END IF;
 IF (SELECT count(*) FROM public.koinon_chat_runs r JOIN public.koinon_chat_threads t ON t.id=r.thread_id
   WHERE r.id=ANY(runs) AND r.tenant_id=target.tenant_id AND t.tenant_id=target.tenant_id
    AND t.subject=owner_subject_key)<>cardinality(runs) THEN
  RAISE EXCEPTION 'memory dependency parent unavailable' USING ERRCODE='P5503'; END IF;
 IF EXISTS(SELECT FROM jsonb_array_elements(deps) d JOIN public.koinon_chat_runs r ON r.id=d->>'run_id'
  WHERE r.thread_id IS DISTINCT FROM d->>'thread_id'
   OR r.user_message_id IS DISTINCT FROM d->>'user_message_id'
   OR r.message_id IS DISTINCT FROM d->>'answer_message_id') THEN
  RAISE EXCEPTION 'memory dependency association changed' USING ERRCODE='P5503'; END IF;
 SELECT array_agg(DISTINCT r.thread_id ORDER BY r.thread_id) INTO threads
  FROM public.koinon_chat_runs r WHERE r.id=ANY(runs);
 SELECT array_agg(id ORDER BY id) INTO messages FROM (
  SELECT target.message_id AS id UNION SELECT target.user_message_id
  UNION SELECT d->>'user_message_id' FROM jsonb_array_elements(deps) d
  UNION SELECT d->>'answer_message_id' FROM jsonb_array_elements(deps) d) ids;
 IF cardinality(messages)>400 OR array_position(messages,NULL) IS NOT NULL THEN
  RAISE EXCEPTION 'memory message lock bound' USING ERRCODE='P5501'; END IF;
 SELECT coalesce(array_agg(id ORDER BY id),'{}') INTO results FROM (
  SELECT id FROM public.koinon_chat_tool_results WHERE run_id=run_key
  UNION SELECT p->>'id' FROM jsonb_array_elements(deps) d,
   LATERAL jsonb_array_elements(d->'result_pins') p
  UNION SELECT d->>'generation_id' FROM jsonb_array_elements(deps) d
   WHERE d->>'generation_id' IS NOT NULL) ids;
 IF cardinality(results)>2000 OR array_position(results,NULL) IS NOT NULL THEN
  RAISE EXCEPTION 'memory combined result lock bound' USING ERRCODE='P5501'; END IF;
 SELECT coalesce(array_agg(id ORDER BY id),'{}') INTO manifests
  FROM public.koinon_chat_memory_manifests m WHERE m.generation_id=ANY(results);
 IF cardinality(manifests)>200 THEN
  RAISE EXCEPTION 'memory manifest lock bound' USING ERRCODE='P5501'; END IF;
 IF EXISTS(SELECT FROM public.koinon_chat_tool_results r WHERE r.id=ANY(results)
   AND r.payload::jsonb->'source_manifest'->'sources' IS NOT NULL
   AND (jsonb_typeof(r.payload::jsonb->'source_manifest'->'sources')<>'array'
    OR jsonb_array_length(r.payload::jsonb->'source_manifest'->'sources')>500)) THEN
  RAISE EXCEPTION 'memory structural source bound' USING ERRCODE='P5501'; END IF;
 SELECT coalesce(jsonb_agg(ref ORDER BY ref::text),'[]') INTO refs FROM (
  SELECT DISTINCT jsonb_build_object('asset_id',s->>'asset_id',
   'source_version_id',s->>'source_version_id','snapshot_id',s->>'snapshot_id') AS ref
  FROM public.koinon_chat_tool_results r,
   LATERAL jsonb_array_elements(coalesce(r.payload::jsonb->'source_manifest'->'sources','[]')) s
  WHERE r.id=ANY(results) AND s->>'asset_id' IS NOT NULL LIMIT 501) bounded;
 IF jsonb_array_length(refs)>500 THEN
  RAISE EXCEPTION 'memory source identity bound' USING ERRCODE='P5501'; END IF;
 IF jsonb_typeof(coalesce(body->'asset_ids','[]'))<>'array'
  OR jsonb_array_length(coalesce(body->'asset_ids','[]'))>500
  OR EXISTS(SELECT FROM public.koinon_chat_runs r WHERE r.id=ANY(runs)
   AND (jsonb_typeof(coalesce(r.scope::jsonb->'asset_ids','[]'))<>'array'
    OR jsonb_array_length(coalesce(r.scope::jsonb->'asset_ids','[]'))>500)) THEN
  RAISE EXCEPTION 'memory asset set bound' USING ERRCODE='P5501'; END IF;
 SELECT coalesce(array_agg(id ORDER BY id),'{}') INTO assets FROM (
  SELECT s->>'asset_id' AS id FROM jsonb_array_elements(refs) s
  UNION SELECT jsonb_array_elements_text(coalesce(body->'asset_ids','[]'))
  UNION SELECT jsonb_array_elements_text(coalesce(r.scope::jsonb->'asset_ids','[]'))
   FROM public.koinon_chat_runs r WHERE r.id=ANY(runs)) ids;
 IF cardinality(assets)>500 OR array_position(assets,NULL) IS NOT NULL THEN
  RAISE EXCEPTION 'memory asset identity bound' USING ERRCODE='P5501'; END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('connection_id',id) ORDER BY id),'[]') INTO connections FROM (
  SELECT DISTINCT c->>'connection_id' AS id FROM public.koinon_chat_runs r,
    LATERAL jsonb_array_elements(coalesce(r.reader_source_selection::jsonb->'connections','[]')) c
   WHERE r.id=ANY(runs) LIMIT 501) bounded;
 IF jsonb_array_length(connections)>500 THEN
  RAISE EXCEPTION 'memory retained connection bound' USING ERRCODE='P5501'; END IF;
 observation:=jsonb_build_object('tenant_id',target.tenant_id,'run_id',run_key,'thread_id',target.thread_id,
  'runs',to_jsonb(runs),'threads',to_jsonb(threads),'messages',to_jsonb(messages),
  'results',to_jsonb(results),'manifests',to_jsonb(manifests),'assets',to_jsonb(assets),
  'refs',refs,'connections',connections,'generation_id',generation_key,'reset_sequence',reset_at,
  'manifest_sha256',CASE WHEN manifest.id IS NOT NULL THEN
   public.koinon_release_native_hash('memory-fence-manifest-v1',to_jsonb(manifest)) END);
 IF octet_length(observation::text)>4194304 THEN
  RAISE EXCEPTION 'memory fence identity byte bound' USING ERRCODE='P5501'; END IF;
 RETURN observation;
END $$
"""

MEMORY_SOURCE_LOCK_SQL = (
    r"""
CREATE OR REPLACE FUNCTION public.koinon_lock_memory_sources(observation jsonb)
RETURNS void LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE tenant_key text:=observation->>'tenant_id'; refs jsonb:=observation->'refs';
 selected_connections jsonb:=observation->'connections'; imports text[]; mappings text[];
 objects text[]; connections text[]; folders text[]; n integer; before_identity jsonb; after_identity jsonb;
 invalid_ancestry boolean; oversized_ancestry boolean;
BEGIN
 IF EXISTS(SELECT FROM jsonb_array_elements_text(observation->'assets') asset WHERE NOT EXISTS(
  SELECT FROM public.lattice_catalog c WHERE c.id=asset AND c.tenant_id=tenant_key)) THEN
  RAISE EXCEPTION 'memory structural asset missing' USING ERRCODE='P5503'; END IF;
"""
    + " IF jsonb_typeof(refs)"
    + COMPLETE_MAINTENANCE_FENCE_SQL.split(" IF jsonb_typeof(refs)", 1)[1]
    .split(" PERFORM id FROM public.koinon_chat_threads", 1)[0]
    .replace(
        "c.id IN(SELECT value->>'asset_id' FROM jsonb_array_elements(refs))",
        "c.id IN(SELECT value FROM jsonb_array_elements_text(observation->'assets'))",
    )
    + "END $$"
)

MEMORY_LOCK_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_lock_memory_unit(run_key text)
RETURNS text LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE observation jsonb; after_observation jsonb; expected text[]; n integer;
BEGIN
 PERFORM public.koinon_lock_release_integrity(true);
 observation:=public.koinon_memory_fence_keys(run_key);
 PERFORM public.koinon_lock_memory_sources(observation);
 SELECT coalesce(array_agg(value),'{}') INTO expected FROM jsonb_array_elements_text(observation->'threads');
 PERFORM id FROM public.koinon_chat_threads WHERE id=ANY(expected) ORDER BY id FOR UPDATE NOWAIT;
 GET DIAGNOSTICS n=ROW_COUNT;
 IF n<>cardinality(expected) THEN RAISE EXCEPTION 'memory thread set changed' USING ERRCODE='P5503'; END IF;
 SELECT coalesce(array_agg(value),'{}') INTO expected FROM jsonb_array_elements_text(observation->'runs');
 PERFORM id FROM public.koinon_chat_runs WHERE id=ANY(expected) ORDER BY id FOR UPDATE NOWAIT;
 GET DIAGNOSTICS n=ROW_COUNT;
 IF n<>cardinality(expected) THEN RAISE EXCEPTION 'memory run set changed' USING ERRCODE='P5503'; END IF;
 SELECT coalesce(array_agg(value),'{}') INTO expected FROM jsonb_array_elements_text(observation->'messages');
 PERFORM id FROM public.koinon_chat_messages WHERE id=ANY(expected) ORDER BY id FOR UPDATE NOWAIT;
 GET DIAGNOSTICS n=ROW_COUNT;
 IF n<>cardinality(expected) THEN RAISE EXCEPTION 'memory message set changed' USING ERRCODE='P5503'; END IF;
 SELECT coalesce(array_agg(value),'{}') INTO expected FROM jsonb_array_elements_text(observation->'results');
 PERFORM id FROM public.koinon_chat_tool_results WHERE id=ANY(expected) ORDER BY id FOR UPDATE NOWAIT;
 GET DIAGNOSTICS n=ROW_COUNT;
 IF n<>cardinality(expected) THEN RAISE EXCEPTION 'memory result set changed' USING ERRCODE='P5503'; END IF;
 SELECT coalesce(array_agg(value),'{}') INTO expected
  FROM jsonb_array_elements_text(observation->'manifests');
 PERFORM id FROM public.koinon_chat_memory_manifests WHERE id=ANY(expected) ORDER BY id FOR UPDATE NOWAIT;
 GET DIAGNOSTICS n=ROW_COUNT;
 IF n<>cardinality(expected) THEN RAISE EXCEPTION 'memory manifest set changed' USING ERRCODE='P5503'; END IF;
 after_observation:=public.koinon_memory_fence_keys(run_key);
 IF after_observation IS DISTINCT FROM observation THEN
  RAISE EXCEPTION 'memory structural observation changed' USING ERRCODE='P5503'; END IF;
 RETURN public.koinon_release_native_hash('memory-fence-v1',observation);
END $$
"""

MEMORY_PREPARE_PUBLICATION_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_prepare_memory_publication(
 run_key text,worker text,attempt_no integer)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE observed text;
BEGIN
 PERFORM public.koinon_lock_release_integrity(true);
 IF NOT EXISTS(SELECT FROM public.koinon_chat_runs WHERE id=run_key AND worker_id=worker
  AND attempts=attempt_no AND status='running' AND lease_until>clock_timestamp()) THEN
  RAISE EXCEPTION 'live publication capability required' USING ERRCODE='P5504'; END IF;
 observed:=public.koinon_lock_memory_unit(run_key);
 IF NOT EXISTS(SELECT FROM public.koinon_chat_runs WHERE id=run_key AND worker_id=worker
  AND attempts=attempt_no AND status='running' AND lease_until>clock_timestamp()) THEN
  RAISE EXCEPTION 'publication capability changed' USING ERRCODE='P5504'; END IF;
 INSERT INTO public.koinon_memory_preparations(run_id,transaction_id,observation_sha256,worker_id,attempt)
  VALUES(run_key,pg_current_xact_id()::text,observed,worker,attempt_no)
 ON CONFLICT(run_id) DO UPDATE SET transaction_id=excluded.transaction_id,
  observation_sha256=excluded.observation_sha256,worker_id=excluded.worker_id,attempt=excluded.attempt,
  release_id=NULL,job_id=NULL,claim_token=NULL,job_revision=NULL;
END $$
"""

MEMORY_PREPARE_CAPTURE_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_prepare_release_memory(release_key text,job text,claim text,
 job_revision integer,worker text,attempt_no integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE run_key text; observed text;
BEGIN
 IF job IS NULL AND NOT EXISTS(SELECT FROM public.koinon_memory_preparations p
  JOIN public.koinon_chat_tool_results r ON r.run_id=p.run_id AND r.id=release_key
  WHERE p.transaction_id=pg_current_xact_id()::text AND p.worker_id=worker AND p.attempt=attempt_no) THEN
  RAISE EXCEPTION 'memory publication must prepare before source locks' USING ERRCODE='P5504'; END IF;
 PERFORM public.koinon_lock_release_integrity(true);
 SELECT run_id INTO run_key FROM public.koinon_chat_tool_results
  WHERE id=release_key AND kind='answer_release';
 IF NOT FOUND THEN RAISE EXCEPTION 'release missing' USING ERRCODE='P5503'; END IF;
 IF job IS NOT NULL THEN
  IF worker IS NOT NULL OR attempt_no IS NOT NULL THEN
   RAISE EXCEPTION 'ambiguous memory capability' USING ERRCODE='P5504'; END IF;
  PERFORM public.koinon_check_release_projection_claim(release_key,job,claim,job_revision,false);
  observed:=public.koinon_lock_memory_unit(run_key);
  PERFORM public.koinon_check_release_projection_claim(release_key,job,claim,job_revision,true);
  INSERT INTO public.koinon_memory_preparations(run_id,transaction_id,observation_sha256,
   release_id,job_id,claim_token,job_revision)
   VALUES(run_key,pg_current_xact_id()::text,observed,release_key,job,claim,job_revision)
  ON CONFLICT(run_id) DO UPDATE SET transaction_id=excluded.transaction_id,
   observation_sha256=excluded.observation_sha256,release_id=excluded.release_id,job_id=excluded.job_id,
   claim_token=excluded.claim_token,job_revision=excluded.job_revision,worker_id=NULL,attempt=NULL;
 ELSE
  IF NOT EXISTS(SELECT FROM public.koinon_memory_preparations p
   JOIN public.koinon_chat_runs r ON r.id=p.run_id
   JOIN public.koinon_chat_tool_results result ON result.run_id=r.id AND result.id=release_key
   WHERE p.run_id=run_key AND p.transaction_id=pg_current_xact_id()::text AND p.worker_id=worker
    AND p.attempt=attempt_no AND r.worker_id=worker AND r.attempts=attempt_no
    AND r.status='running' AND r.lease_until>clock_timestamp()
    AND result.xmin::text=pg_current_xact_id()::text
    AND p.cmin::text::bigint<result.cmin::text::bigint) THEN
   RAISE EXCEPTION 'pre-publication memory fence required' USING ERRCODE='P5504'; END IF;
 END IF;
 RETURN public.koinon_capture_release_memory(release_key);
END $$
"""

MEMORY_PUBLISH_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_publish_release_memory(expected jsonb,job text,claim text,
 job_revision integer,worker text,attempt_no integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE prepared public.koinon_memory_preparations%ROWTYPE; run_key text; observed jsonb;
 release_key text:=expected->>'release_id';
BEGIN
 SELECT run_id INTO run_key FROM public.koinon_chat_tool_results
  WHERE id=release_key AND kind='answer_release';
 SELECT * INTO prepared FROM public.koinon_memory_preparations p
  WHERE p.run_id=run_key AND p.transaction_id=pg_current_xact_id()::text;
 IF NOT FOUND THEN
  RAISE EXCEPTION 'same-transaction memory preparation required' USING ERRCODE='P5504'; END IF;
 IF job IS NULL THEN
  IF prepared.worker_id IS DISTINCT FROM worker OR prepared.attempt IS DISTINCT FROM attempt_no
   OR prepared.job_id IS NOT NULL OR NOT EXISTS(
    SELECT FROM public.koinon_chat_runs r JOIN public.koinon_chat_tool_results result ON result.run_id=r.id
     JOIN public.koinon_memory_preparations p ON p.run_id=r.id
    WHERE r.id=run_key AND result.id=release_key AND r.worker_id=worker AND r.attempts=attempt_no
     AND r.status='running' AND r.lease_until>clock_timestamp()
     AND result.xmin::text=pg_current_xact_id()::text
     AND p.cmin::text::bigint<result.cmin::text::bigint) THEN
   RAISE EXCEPTION 'live prepared publication capability required' USING ERRCODE='P5504'; END IF;
 ELSE
  IF (prepared.release_id,prepared.job_id,prepared.claim_token,prepared.job_revision) IS DISTINCT FROM
    (release_key,job,claim,job_revision) OR worker IS NOT NULL OR attempt_no IS NOT NULL THEN
   RAISE EXCEPTION 'exact prepared maintenance capability required' USING ERRCODE='P5504'; END IF;
  PERFORM public.koinon_check_release_projection_claim(release_key,job,claim,job_revision,true);
 END IF;
 observed:=public.koinon_memory_fence_keys(run_key);
 IF job IS NULL THEN
  observed:=jsonb_set(observed,'{results}',coalesce((SELECT jsonb_agg(value ORDER BY ordinality)
   FROM jsonb_array_elements(observed->'results') WITH ORDINALITY
   WHERE value#>>'{}'<>release_key),'[]'));
 END IF;
 IF public.koinon_release_native_hash('memory-fence-v1',observed)<>prepared.observation_sha256 THEN
  RAISE EXCEPTION 'prepared memory dependencies changed' USING ERRCODE='P5503'; END IF;
 RETURN public.koinon_store_release_memory(expected,
  CASE WHEN job IS NULL THEN 'publication' ELSE 'backfill' END,worker,attempt_no,claim);
END $$
"""

MEMORY_FENCE_FUNCTIONS = (
    ("koinon_memory_fence_keys(text)", MEMORY_KEYS_SQL),
    ("koinon_lock_memory_sources(jsonb)", MEMORY_SOURCE_LOCK_SQL),
    ("koinon_lock_memory_unit(text)", MEMORY_LOCK_SQL),
    ("koinon_prepare_memory_publication(text,text,integer)", MEMORY_PREPARE_PUBLICATION_SQL),
    ("koinon_prepare_release_memory(text,text,text,integer,text,integer)", MEMORY_PREPARE_CAPTURE_SQL),
    ("koinon_publish_release_memory(jsonb,text,text,integer,text,integer)", MEMORY_PUBLISH_SQL),
)

CERTIFICATE_COVERAGE_STATUS_SQL = r"""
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
   AND (audit.high_water_created_at,audit.high_water_release_id) IS NOT DISTINCT FROM
    (j.high_water_created_at,j.high_water_release_id)
   AND (audit.cursor_created_at,audit.cursor_release_id) IS NOT DISTINCT FROM
    (audit.high_water_created_at,audit.high_water_release_id),false),
  'missing_release_ids',to_jsonb(missing[1:25]),'more',cardinality(missing)>25);
END $$
"""


def integrity_statements():
    """Forward replacements preserving proof-v1 and pre-cutover behavior."""
    yield COMPLETE_MAINTENANCE_FENCE_SQL.replace(
        "SET search_path=pg_catalog,public", "SET search_path=pg_catalog,public SET TimeZone='UTC'"
    )
    yield f"ALTER FUNCTION public.koinon_lock_release_maintenance(text) OWNER TO {OWNER}"
    yield "REVOKE ALL ON FUNCTION public.koinon_lock_release_maintenance(text) FROM PUBLIC"
    yield f"GRANT SELECT, UPDATE ON public.koinon_chat_memory_manifests TO {OWNER}"
    from koinon.answers.release_proof_entities import INTEGRITY_TABLES, MEMORY_TABLES

    for table in MEMORY_TABLES:
        yield f"ALTER TABLE public.{table.name} OWNER TO {OWNER}"
        yield f"REVOKE ALL ON TABLE public.{table.name} FROM PUBLIC"
    for signature, statement in MEMORY_FUNCTIONS:
        yield statement.replace(
            "SET search_path=pg_catalog,public", "SET search_path=pg_catalog,public SET TimeZone='UTC'"
        )
        yield f"ALTER FUNCTION public.{signature} OWNER TO {OWNER}"
        yield f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC"
    for table in MEMORY_TABLES:
        yield f"""CREATE TRIGGER memory_immutable BEFORE INSERT OR UPDATE OR DELETE ON public.{table.name}
         FOR EACH ROW EXECUTE FUNCTION public.koinon_memory_attestation_immutable()"""
        yield f"""CREATE TRIGGER memory_no_truncate BEFORE TRUNCATE ON public.{table.name}
         FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_memory_attestation_immutable()"""
    yield """CREATE CONSTRAINT TRIGGER memory_exact AFTER INSERT ON public.koinon_answer_memory_attestations
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.koinon_memory_attestation_exact()"""
    for table in INTEGRITY_TABLES:
        yield f"ALTER TABLE public.{table.name} OWNER TO {OWNER}"
        yield f"REVOKE ALL ON TABLE public.{table.name} FROM PUBLIC"
    yield "INSERT INTO public.koinon_release_integrity_revision(id,revision) VALUES(1,0)"
    for signature, statement in (*INTEGRITY_FUNCTIONS, *MEMORY_FENCE_FUNCTIONS):
        yield statement
        yield f"ALTER FUNCTION public.{signature} OWNER TO {OWNER}"
        yield f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC"
    yield CERTIFICATE_COVERAGE_STATUS_SQL
    yield f"ALTER FUNCTION public.koinon_release_projection_coverage(text) OWNER TO {OWNER}"
    yield "REVOKE ALL ON FUNCTION public.koinon_release_projection_coverage(text) FROM PUBLIC"
    for table in INTEGRITY_TABLES:
        yield f"""CREATE TRIGGER integrity_private BEFORE INSERT OR UPDATE OR DELETE ON public.{table.name}
          FOR EACH ROW EXECUTE FUNCTION public.koinon_release_integrity_operational_guard()"""
        yield f"""CREATE TRIGGER integrity_no_truncate BEFORE TRUNCATE ON public.{table.name}
          FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_release_integrity_operational_guard()"""
    for table in (*INTEGRITY_MUTATION_TABLES, *(table.name for table in MEMORY_TABLES)):
        yield f"""DO $$ BEGIN IF to_regclass('public.{table}') IS NOT NULL THEN
          CREATE TRIGGER integrity_revision_fence BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE
          ON public.{table} FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_release_integrity_mutation();
          END IF; END $$"""


MEMORY_WRITER_ROLE_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_check_memory_writer_role(
 job text,claim text,job_revision integer,worker text,attempt_no integer)
RETURNS void LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
DECLARE required_function text;
BEGIN
 IF job IS NULL THEN
  IF claim IS NOT NULL OR job_revision IS NOT NULL OR worker IS NULL OR worker=''
   OR attempt_no IS NULL OR attempt_no<1 THEN
   RAISE EXCEPTION 'one complete publication capability required' USING ERRCODE='P5504'; END IF;
  required_function:='public.koinon_publish_release_proof(text,text,text,integer)';
 ELSE
  IF job='' OR claim IS NULL OR claim='' OR job_revision IS NULL OR job_revision<1
   OR worker IS NOT NULL OR attempt_no IS NOT NULL THEN
   RAISE EXCEPTION 'one complete maintenance capability required' USING ERRCODE='P5504'; END IF;
  required_function:='public.koinon_backfill_release_proof(text,text,text,text,integer)';
 END IF;
 -- Provisioned process logins are NOINHERIT and have no role memberships.
 -- session_user survives SECURITY DEFINER and cannot be selected by an ordinary caller.
 IF NOT has_function_privilege(session_user,required_function,'EXECUTE') THEN
  RAISE EXCEPTION 'memory writer process role does not match capability' USING ERRCODE='42501'; END IF;
END $$
"""

MEMORY_WRITER_CLAIM_SQL = r"""
CREATE OR REPLACE FUNCTION public.koinon_check_memory_writer_claim(run_key text,release_key text,
 job text,claim text,job_revision integer,worker text,attempt_no integer)
RETURNS void LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
BEGIN
 PERFORM public.koinon_check_memory_writer_role(job,claim,job_revision,worker,attempt_no);
 IF job IS NOT NULL THEN
  PERFORM public.koinon_check_release_projection_claim(release_key,job,claim,job_revision,false);
 ELSE
  IF release_key IS NOT NULL THEN
   SELECT run_id INTO run_key FROM public.koinon_chat_tool_results
    WHERE id=release_key AND kind='answer_release';
  END IF;
  IF NOT EXISTS(SELECT FROM public.koinon_chat_runs WHERE id=run_key AND worker_id=worker
   AND attempts=attempt_no AND status='running' AND lease_until>clock_timestamp()) THEN
   RAISE EXCEPTION 'live publication capability required before locks' USING ERRCODE='P5504'; END IF;
 END IF;
END $$
"""

MEMORY_WRITER_ROLE_FUNCTIONS = (
    ("koinon_check_memory_writer_role(text,text,integer,text,integer)", MEMORY_WRITER_ROLE_SQL),
    ("koinon_check_memory_writer_claim(text,text,text,text,integer,text,integer)", MEMORY_WRITER_CLAIM_SQL),
    (
        "koinon_prepare_memory_publication(text,text,integer)",
        MEMORY_PREPARE_PUBLICATION_SQL.replace(
            "BEGIN\n",
            "BEGIN\n PERFORM public.koinon_check_memory_writer_claim"
            "(run_key,NULL,NULL,NULL,NULL,worker,attempt_no);\n",
            1,
        ),
    ),
    *tuple(
        (
            signature,
            statement.replace(
                "BEGIN\n",
                "BEGIN\n PERFORM public.koinon_check_memory_writer_claim"
                "(NULL,release_key,job,claim,job_revision,worker,attempt_no);\n",
                1,
            ),
        )
        for signature, statement in (
            (
                "koinon_prepare_release_memory(text,text,text,integer,text,integer)",
                MEMORY_PREPARE_CAPTURE_SQL,
            ),
            ("koinon_publish_release_memory(jsonb,text,text,integer,text,integer)", MEMORY_PUBLISH_SQL),
        )
    ),
)


def memory_writer_role_statements():
    """Correct shared-entrypoint role dispatch without rewriting the earlier migration."""
    for signature, statement in MEMORY_WRITER_ROLE_FUNCTIONS:
        yield statement
        yield f"ALTER FUNCTION public.{signature} OWNER TO {OWNER}"
        yield f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC"


def coverage_statements():
    """Forward replacements and additive state; cutover requires a separate explicit call."""
    yield """INSERT INTO public.koinon_answer_release_coverage_epochs
      VALUES(1,gen_random_uuid()::text,repeat('0',64),false,clock_timestamp())"""
    for table in COVERAGE_TABLE_NAMES:
        yield f"REVOKE ALL ON TABLE public.{table} FROM PUBLIC"
        yield f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.{table} TO {OWNER}"
    for table in (
        "lattice_tenants",
        "lattice_catalog",
        "koinon_content_connections",
        "koinon_content_mappings",
        "koinon_content_sync_states",
        "koinon_content_objects",
        "koinon_content_imports",
        "koinon_content_imported_assets",
        "koinon_content_imported_versions",
        "koinon_content_folder_bindings",
    ):
        yield f"""DO $$ BEGIN IF to_regclass('public.{table}') IS NOT NULL THEN
          GRANT SELECT, UPDATE ON TABLE public.{table} TO {OWNER}; END IF; END $$"""
    for signature, statement in (
        ("koinon_compare_release_context(jsonb)", BATCH_CONTEXT_SQL),
        ("koinon_compare_release_proofs(jsonb)", COMPARE_SQL),
        *COVERAGE_FUNCTIONS,
    ):
        yield statement.replace(
            "SET search_path=pg_catalog,public", "SET search_path=pg_catalog,public SET TimeZone='UTC'"
        )
        yield f"ALTER FUNCTION public.{signature} OWNER TO {OWNER}"
        yield f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC"
    for table in COVERAGE_TABLE_NAMES:
        yield (
            f"CREATE TRIGGER release_coverage_row_guard BEFORE INSERT OR UPDATE OR DELETE ON public.{table} "
            "FOR EACH ROW EXECUTE FUNCTION public.koinon_release_coverage_mutation_guard()"
        )
        yield (
            f"CREATE TRIGGER release_coverage_truncate_guard BEFORE TRUNCATE ON public.{table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_release_coverage_mutation_guard()"
        )
    yield """CREATE CONSTRAINT TRIGGER release_requires_proof AFTER INSERT OR UPDATE
      ON public.koinon_chat_tool_results DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
      EXECUTE FUNCTION public.koinon_release_requires_proof()"""
