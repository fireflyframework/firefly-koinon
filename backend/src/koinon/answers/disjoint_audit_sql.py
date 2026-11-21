# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Frozen PostgreSQL definitions for retained publication audit revision 0078."""

# Query the typed capture and classification relations themselves. Their inverse indexes
# include pre-upgrade evidence immediately, including an attested absent manifest.
# An unclassified legacy release also owns its entire run selector.
REFERENCES = {
    "run": [
        "SELECT id FROM public.koinon_chat_tool_results WHERE kind='answer_release' AND run_id=key",
        "SELECT release_result_id FROM public.koinon_answer_memory_dependencies WHERE run_id=key",
        """SELECT release_result_id FROM public.koinon_answer_release_projection_classifications
           WHERE run_id=key""",
    ],
    "message": [
        """SELECT r.id FROM public.koinon_chat_runs u JOIN public.koinon_chat_tool_results r
           ON r.run_id=u.id AND r.kind='answer_release' WHERE u.message_id=key OR u.user_message_id=key""",
        "SELECT release_result_id FROM public.koinon_answer_memory_dependencies WHERE user_message_id=key",
        "SELECT release_result_id FROM public.koinon_answer_memory_dependencies WHERE answer_message_id=key",
    ],
    "result": [
        "SELECT release_result_id FROM public.koinon_answer_release_proof_pins WHERE result_id=key",
        "SELECT release_result_id FROM public.koinon_answer_memory_pins WHERE id=key",
        "SELECT release_result_id FROM public.koinon_answer_memory_dependencies WHERE generation_id=key",
        # A terminally invalid receipt can still name a result that does not exist.
        """SELECT id FROM public.koinon_chat_tool_results WHERE kind='answer_release'
           AND (payload::jsonb#>'{release,result_pins}')
             @> jsonb_build_array(jsonb_build_object('id',key))""",
        """SELECT id FROM public.koinon_chat_tool_results WHERE kind='answer_release'
           AND payload#>>'{release,generation_id}'=key""",
    ],
    "attachment": [
        """SELECT a.release_result_id FROM public.koinon_memory_attachment_attestations a
           WHERE a.links @> jsonb_build_array(jsonb_build_object('attachment_id',key))""",
        """SELECT d.release_result_id FROM public.koinon_chat_attachment_links l
           JOIN public.koinon_answer_memory_dependencies d USING(run_id) WHERE l.attachment_id=key""",
        """SELECT r.id FROM public.koinon_chat_attachment_links l JOIN public.koinon_chat_tool_results r
           USING(run_id) WHERE l.attachment_id=key AND r.kind='answer_release'""",
    ],
    "generation": [
        "SELECT release_result_id FROM public.koinon_answer_release_proofs WHERE generation_id=key",
        "SELECT release_result_id FROM public.koinon_answer_memory_dependencies WHERE generation_id=key",
        """SELECT id FROM public.koinon_chat_tool_results WHERE kind='answer_release'
           AND payload#>>'{release,generation_id}'=key""",
    ],
}


def reference_check(kind, queries):
    # An active row exists only between a real prepared INSERT and its deferred exact validator.
    # Other transactions never observe these markers, including after a process crash.
    union = " UNION ALL ".join(queries)
    return f"""
        CREATE FUNCTION public.koinon_audit_uses_{kind}(key text) RETURNS boolean
        LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
        SELECT EXISTS (SELECT FROM ({union}) AS deps(release_id)
            WHERE NOT EXISTS (SELECT FROM koinon_release_audit_private.pending_publications p
                              WHERE p.release_id=deps.release_id AND p.xact=pg_current_xact_id()))
        $$
    """


LOCK = """
CREATE FUNCTION public.koinon_audit_lock_statement() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    PERFORM public.koinon_lock_release_integrity(true);
    RETURN NULL;
END $$
"""

BUMP = """
CREATE FUNCTION public.koinon_audit_advance() RETURNS void
LANGUAGE sql VOLATILE SET search_path=pg_catalog AS $$
    UPDATE public.koinon_release_integrity_revision SET revision=revision+1 WHERE id=1
$$
"""

CHAT = """
CREATE FUNCTION public.koinon_audit_chat_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE affected boolean:=true; prepared boolean;
BEGIN
    CASE TG_TABLE_NAME
    WHEN 'koinon_chat_tool_results' THEN
        IF TG_OP='INSERT' THEN
            IF NEW.kind='answer_release' THEN
                SELECT EXISTS(SELECT FROM public.koinon_memory_preparations p
                    JOIN public.koinon_answer_release_coverage_epochs e ON e.projection_version=1
                    WHERE p.run_id=NEW.run_id AND p.transaction_id=pg_current_xact_id()::text
                    AND p.worker_id IS NOT NULL AND p.job_id IS NULL AND e.proof_required
                    AND has_function_privilege(session_user,
                        'public.koinon_publish_release_proof(text,text,text,integer)','EXECUTE')
                ) INTO prepared;
                IF prepared THEN
                    INSERT INTO koinon_release_audit_private.pending_publications
                        VALUES(NEW.id,pg_current_xact_id());
                END IF;
            END IF;
            affected:= public.koinon_audit_uses_run(NEW.run_id) OR public.koinon_audit_uses_result(NEW.id);
        END IF;
    WHEN 'koinon_chat_messages' THEN
        affected:=(TG_OP<>'INSERT' AND public.koinon_audit_uses_message(OLD.id))
               OR (TG_OP<>'DELETE' AND public.koinon_audit_uses_message(NEW.id));
    WHEN 'koinon_chat_runs' THEN
        IF TG_OP='INSERT' THEN
            affected:=public.koinon_audit_uses_run(NEW.id);
        ELSIF TG_OP='UPDATE' THEN
            -- Publishing appends events and advances these two operational columns.
            -- A protected change to an existing run always invalidates.
            affected:=(to_jsonb(OLD)-ARRAY['updated_at','sequence'])
                IS DISTINCT FROM (to_jsonb(NEW)-ARRAY['updated_at','sequence']);
        END IF;
    WHEN 'koinon_chat_events','koinon_chat_attachment_links' THEN
        affected:=(TG_OP<>'INSERT' AND public.koinon_audit_uses_run(OLD.run_id))
               OR (TG_OP<>'DELETE' AND public.koinon_audit_uses_run(NEW.run_id));
    WHEN 'koinon_chat_memory_manifests' THEN
        affected:=(TG_OP<>'INSERT' AND public.koinon_audit_uses_generation(OLD.generation_id))
               OR (TG_OP<>'DELETE' AND public.koinon_audit_uses_generation(NEW.generation_id));
    WHEN 'koinon_chat_attachments' THEN
        affected:=(TG_OP<>'INSERT' AND public.koinon_audit_uses_attachment(OLD.id))
               OR (TG_OP<>'DELETE' AND public.koinon_audit_uses_attachment(NEW.id));
    WHEN 'koinon_chat_threads' THEN
        -- Existing runs and manifests reference an existing thread under immediate foreign keys.
        -- Updates and deletes can change ownership or scope.
        affected:=TG_OP<>'INSERT';
    END CASE;
    IF affected THEN PERFORM public.koinon_audit_advance(); END IF;
    RETURN NULL;
END $$
"""

EVIDENCE = """
CREATE FUNCTION public.koinon_audit_evidence_insert() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE candidate boolean;
BEGIN
    IF TG_TABLE_NAME='koinon_memory_origin_attestations' THEN
        SELECT EXISTS(SELECT FROM public.koinon_answer_memory_manifests m
            JOIN koinon_release_audit_private.pending_publications p ON p.release_id=m.release_result_id
            WHERE m.generation_id=NEW.generation_id AND m.manifest_sha256=NEW.manifest_sha256
            AND m.authority_sha256=NEW.original_authority_sha256 AND p.xact=pg_current_xact_id())
            AND NOT public.koinon_audit_uses_generation(NEW.generation_id) INTO candidate;
    ELSE
        SELECT EXISTS(SELECT FROM koinon_release_audit_private.pending_publications p
            WHERE p.release_id=NEW.release_result_id AND p.xact=pg_current_xact_id()) INTO candidate;
    END IF;
    IF NOT candidate THEN PERFORM public.koinon_audit_advance(); END IF;
    RETURN NULL;
END $$
"""

CUTOVER = """
CREATE OR REPLACE FUNCTION public.koinon_release_requires_proof()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog SET TimeZone='UTC' AS $$
DECLARE required boolean; answer jsonb; memory jsonb;
BEGIN
    IF NEW.kind<>'answer_release' THEN RETURN NULL; END IF;
    SELECT proof_required INTO STRICT required FROM public.koinon_answer_release_coverage_epochs
        WHERE projection_version=1 FOR SHARE;
    IF required THEN
        answer:=public.koinon_capture_release_proof(NEW.id);
        IF answer IS NULL OR NOT EXISTS(SELECT FROM public.koinon_answer_release_proofs p
            WHERE p.release_result_id=NEW.id AND p.projection_version=1
            AND encode(p.state_sha256,'hex')=answer->>'state_sha256') THEN
            RAISE EXCEPTION 'publisher cutover requires an exact transactional proof' USING ERRCODE='23514';
        END IF;
        memory:=public.koinon_capture_release_memory(NEW.id);
        IF memory IS NULL OR memory IS DISTINCT FROM public.koinon_stored_release_memory(NEW.id)
            OR NOT EXISTS(SELECT FROM public.koinon_answer_memory_attestations m
                JOIN public.koinon_answer_release_proofs p ON p.release_result_id=m.release_result_id
                    AND p.projection_version=m.release_projection_version
                    AND p.state_sha256=m.answer_state_sha256
                WHERE m.release_result_id=NEW.id AND m.memory_projection_version=1
                AND (TG_OP<>'INSERT' OR (m.writer_kind='publication' AND p.writer_kind='publication'
                    AND m.xmin::text=pg_current_xact_id()::text
                    AND p.xmin::text=pg_current_xact_id()::text))) THEN
            RAISE EXCEPTION 'publisher cutover requires an exact transactional memory companion'
                USING ERRCODE='23514';
        END IF;
    END IF;
    DELETE FROM koinon_release_audit_private.pending_publications
        WHERE release_id=NEW.id AND xact=pg_current_xact_id();
    RETURN NULL;
END $$
"""

MATERIAL_BYTES = """
CREATE FUNCTION public.koinon_audit_material_bytes(keys text[]) RETURNS bigint
LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
 WITH answers AS MATERIALIZED (
    SELECT r.id,r.run_id FROM public.koinon_chat_tool_results r WHERE r.id=ANY(keys)
 ), dependencies AS MATERIALIZED (
    SELECT d.run_id,d.generation_id,d.user_message_id,d.answer_message_id
    FROM public.koinon_answer_memory_dependencies d WHERE d.release_result_id=ANY(keys)
    AND d.release_projection_version=1 AND d.memory_projection_version=1
 ), dependency_runs AS MATERIALIZED (SELECT DISTINCT run_id FROM dependencies LIMIT 201),
 runs AS MATERIALIZED (SELECT run_id FROM answers UNION SELECT run_id FROM dependency_runs),
 pins AS MATERIALIZED (
    SELECT DISTINCT id FROM public.koinon_answer_memory_pins WHERE release_result_id=ANY(keys)
    AND release_projection_version=1 AND memory_projection_version=1 LIMIT 2001
 ), current_results AS MATERIALIZED (
    SELECT r.id FROM (SELECT DISTINCT run_id FROM answers) a
    CROSS JOIN LATERAL (SELECT id FROM public.koinon_chat_tool_results
                        WHERE run_id=a.run_id LIMIT 2001) r LIMIT 2001
 ), generations AS MATERIALIZED (
    SELECT generation_id FROM dependencies WHERE generation_id IS NOT NULL UNION
    SELECT generation_id FROM public.koinon_answer_release_proofs WHERE release_result_id=ANY(keys)
    AND projection_version=1 AND generation_id IS NOT NULL
 ), results AS MATERIALIZED (
    SELECT id FROM current_results UNION SELECT id FROM pins UNION SELECT generation_id FROM generations
 ), messages AS MATERIALIZED (
    SELECT unnest(ARRAY[r.message_id,r.user_message_id]) AS id FROM runs
    JOIN public.koinon_chat_runs r ON r.id=runs.run_id
    UNION SELECT unnest(ARRAY[d.answer_message_id,d.user_message_id]) FROM dependencies d
 ), events AS MATERIALIZED (
    SELECT e.id FROM (SELECT DISTINCT run_id FROM answers) a
    CROSS JOIN LATERAL (SELECT id FROM public.koinon_chat_events
                        WHERE run_id=a.run_id LIMIT 10001) e LIMIT 10001
 ), sources AS MATERIALIZED (
    SELECT DISTINCT source_reference_id,kind,asset_id,source_id,source_version_id,extraction_id,
        source_part_id,source_part_sha256,used_revision,recorded_page,page_basis,knowledge_item_id,
        knowledge_version_id,knowledge_version,snapshot_id FROM public.koinon_answer_release_proof_sources
        WHERE release_result_id=ANY(keys) AND projection_version=1 LIMIT 501
 ), attachments AS MATERIALIZED (
    SELECT d.run_id,l.attachment_id FROM dependency_runs d CROSS JOIN LATERAL (
        SELECT attachment_id FROM public.koinon_chat_attachment_links WHERE run_id=d.run_id LIMIT 2001
    ) l LIMIT 2001
 )
 SELECT CASE WHEN cardinality(keys)>200 OR (SELECT count(*) FROM runs)>200 OR
    (SELECT count(*) FROM generations)>200 OR (SELECT count(*) FROM results)>2000 OR
    (SELECT count(*) FROM messages)>400 OR (SELECT count(*) FROM events)>10000 OR
    (SELECT count(*) FROM sources)>500 OR (SELECT count(*) FROM attachments)>2000 THEN 33554433
 ELSE
    (SELECT coalesce(sum(octet_length(r.payload::text)),0) FROM results i CROSS JOIN LATERAL
      (SELECT payload FROM public.koinon_chat_tool_results WHERE id=i.id LIMIT 1) r)
    +(SELECT coalesce(sum(octet_length(to_jsonb(m)::text)),0) FROM messages
      JOIN public.koinon_chat_messages m USING(id))
    +(SELECT coalesce(sum(octet_length(m.manifest_json::text)),0) FROM generations
        JOIN public.koinon_chat_memory_manifests m USING(generation_id))
    +(SELECT coalesce(sum(coalesce(octet_length(r.scope::text),0)
         +coalesce(octet_length(r.reader_source_selection::text),0)),0)
         FROM runs JOIN public.koinon_chat_runs r ON r.id=runs.run_id)
    +(SELECT coalesce(sum(octet_length(e.data::text)),0) FROM events
      JOIN public.koinon_chat_events e USING(id))
    +(SELECT coalesce(sum(octet_length(to_jsonb(l)::text)),0) FROM attachments
        JOIN public.koinon_chat_attachment_links l USING(run_id,attachment_id))
    END
$$
"""

FINISH = """
CREATE OR REPLACE FUNCTION public.koinon_finish_release_audit(job text, token text, expected integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog SET TimeZone='UTC' AS $$
DECLARE a public.koinon_release_coverage_audits%ROWTYPE; integrity bigint; tail record;
BEGIN
    integrity:=public.koinon_lock_release_integrity(true);
    a:=public.koinon_lock_release_audit(job,token,expected);
    -- The immutable key interval has its own tail. Every insert outside it either went
    -- through deferred cutover validation or advanced the same locked revision.
    SELECT r.created_at,r.id INTO tail FROM public.koinon_chat_tool_results r WHERE r.kind='answer_release'
        AND (r.created_at,r.id)<=(a.high_water_created_at,a.high_water_release_id)
        ORDER BY r.created_at DESC,r.id DESC LIMIT 1;
    IF NOT a.exhausted OR a.integrity_revision<>integrity OR a.unresolved_count<>0
        OR (a.cursor_created_at,a.cursor_release_id) IS DISTINCT FROM
         (a.high_water_created_at,a.high_water_release_id)
        OR (tail.created_at,tail.id) IS DISTINCT FROM (a.high_water_created_at,a.high_water_release_id)
        OR EXISTS(SELECT FROM public.koinon_release_audit_unresolved WHERE job_id=job)
        OR EXISTS(SELECT FROM public.koinon_answer_release_projection_retries
            WHERE job_id=job AND projection_version=1)
        THEN RETURN NULL; END IF;
    UPDATE public.koinon_release_coverage_audits SET issued_at=coalesce(issued_at,clock_timestamp())
        WHERE job_id=job RETURNING * INTO a;
    RETURN (public.koinon_release_audit_claim_value(a)-ARRAY['audit_token','revision','claim_until'])
        ||jsonb_build_object('issued_at',a.issued_at);
END $$
"""

BUDGET = """
CREATE OR REPLACE FUNCTION public.koinon_release_audit_budget(keys text[]) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
    SELECT public.koinon_audit_material_bytes(keys)<=33554432
$$
"""

ORIGIN_INPUTS = """
CREATE FUNCTION public.koinon_audit_origin_inputs(keys text[]) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
    WITH pins AS MATERIALIZED (
        SELECT release_result_id,dependency_ordinal,jsonb_agg(jsonb_build_object('id',id)) AS items
        FROM public.koinon_answer_memory_pins WHERE release_result_id=ANY(keys) AND
            memory_projection_version=1 AND release_projection_version=1 GROUP BY 1,2
    ), deps AS (
        SELECT d.release_result_id,jsonb_agg(jsonb_build_object('run_id',d.run_id,'thread_id',d.thread_id,
            'generation_id',d.generation_id,'user_message_id',d.user_message_id,
            'answer_message_id',d.answer_message_id,'origin_token_id',d.origin_token_id,
            'result_pins',coalesce(p.items,'[]'))) AS items
        FROM public.koinon_answer_memory_dependencies d LEFT JOIN pins p
          ON p.release_result_id=d.release_result_id
        AND p.dependency_ordinal=d.ordinal WHERE d.release_result_id=ANY(keys)
        AND d.memory_projection_version=1
        AND d.release_projection_version=1 GROUP BY d.release_result_id
    )
    SELECT coalesce(jsonb_agg(jsonb_build_object('release_id',m.release_result_id,'manifest',to_jsonb(m),
        'dependencies',coalesce(d.items,'[]'))),'[]')
    FROM public.koinon_answer_memory_manifests m LEFT JOIN deps d USING(release_result_id)
    WHERE m.release_result_id=ANY(keys) AND m.memory_projection_version=1 AND m.release_projection_version=1
        AND m.authority_sha256 IS NOT NULL
$$
"""

CONTEXT_BUDGET = """
CREATE FUNCTION public.koinon_audit_context_budget(keys text[],environment jsonb) RETURNS boolean
LANGUAGE plpgsql STABLE SET search_path=pg_catalog AS $$
DECLARE protected_bytes bigint; allowed boolean;
BEGIN
    protected_bytes:=public.koinon_audit_material_bytes(keys);
    IF protected_bytes>33554432 THEN RETURN false; END IF;
    IF environment IS NULL OR environment='null'::jsonb THEN RETURN true; END IF;
    SELECT count(*)<=8192 AND coalesce(sum(octet_length(array_to_json(fields)::text)),0)
        <=least(8388608,33554432-protected_bytes) INTO allowed
    FROM public.koinon_audit_origin_rows(public.koinon_audit_origin_inputs(keys),
        environment->>'deployment',(environment->>'managed')::boolean,environment->>'issuer');
    RETURN allowed;
END $$
"""

ORIGIN_HASH = """
CREATE OR REPLACE FUNCTION public.koinon_original_origin_material(memories jsonb,deployment text,
    managed boolean,issuer text,bodies boolean)
RETURNS TABLE(release_id text,native_sha256 text,canonical_rows jsonb)
LANGUAGE sql STABLE SET search_path=pg_catalog SET TimeZone='UTC' AS $$
    WITH material AS MATERIALIZED (
        SELECT * FROM public.koinon_audit_origin_rows(memories,deployment,managed,issuer)
    ), budget AS (
        SELECT count(*)<=8192 AND coalesce(sum(octet_length(array_to_json(fields)::text)),0)<=8388608 AS ok
        FROM material
    ), hashed AS (
        SELECT key,fields,
            public.koinon_release_native_hash('memory-origin-row-v1',to_jsonb(fields)) AS row_hash
        FROM material WHERE eligible AND (SELECT ok FROM budget)
    )
    SELECT key,public.koinon_release_native_hash('memory-origin-material-v1',
        jsonb_agg(row_hash ORDER BY row_hash COLLATE "C")),
        CASE WHEN bodies THEN jsonb_agg(to_jsonb(fields)) END
    FROM hashed GROUP BY key
$$
"""
