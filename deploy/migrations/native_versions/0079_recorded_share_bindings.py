# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Keep verified originals at share creation. Existing shares retain unknown origins."""

from alembic import op

revision = "koinon_0079_share_bindings"
down_revision = "koinon_0078_memory_audit"


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    # Ordinary sharing can also run without a proof-process credential. This pure
    # projection has the release-proof-v1 byte layout and reads no database relation.
    op.execute("""
        CREATE FUNCTION public.koinon_share_member_native(id text,run text,kind text,body text)
        RETURNS text LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path=pg_catalog AS $$
            SELECT encode(sha256(convert_to(jsonb_build_array('release-proof-v1',
              CASE WHEN kind='answer_release' THEN 'release' ELSE 'pin' END,
              jsonb_build_array(id,run,kind,body))::text,'UTF8')),'hex')
        $$
    """)
    op.execute("""
        ALTER TABLE public.koinon_conversation_shares ADD COLUMN recorded_binding_originals jsonb
    """)
    op.execute("""
        CREATE FUNCTION public.koinon_guard_share_binding_originals() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            IF TG_OP='DELETE' THEN
                IF OLD.recorded_binding_originals IS NOT NULL THEN
                    RAISE EXCEPTION 'Revoke a recorded share to preserve its originals' USING ERRCODE='23514';
                END IF;
                RETURN OLD;
            END IF;
            IF NEW.recorded_binding_originals IS DISTINCT FROM OLD.recorded_binding_originals OR
               (OLD.recorded_binding_originals IS NOT NULL AND
                (NEW.id,NEW.review_id,NEW.owner_subject,NEW.tenant_id,NEW.created_at) IS DISTINCT FROM
                (OLD.id,OLD.review_id,OLD.owner_subject,OLD.tenant_id,OLD.created_at)) THEN
                RAISE EXCEPTION 'Share binding originals are immutable' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$
    """)
    # The private writer verifies the original Python serializer. PostgreSQL independently
    # binds that observation to the exact reviewed set and native rows in the INSERT statement.
    op.execute("""
        CREATE FUNCTION public.koinon_check_share_binding_originals() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        DECLARE review record; supplied jsonb := NEW.recorded_binding_originals; valid boolean;
        BEGIN
          IF supplied IS NULL THEN RETURN NEW; END IF;
          SELECT e.snapshot_json::jsonb AS snapshot, encode(sha256(convert_to(jsonb_build_array(
              e.id,e.tenant_id,e.owner_subject,e.kind,e.title,e.revision,e.creator_token_id,
              e.request_json::text,e.snapshot_json::text,e.manifest_json::text)::text,'UTF8')),'hex') AS seal
            INTO review FROM public.koinon_evidence_reviews e
            WHERE e.id=NEW.review_id AND e.tenant_id=NEW.tenant_id AND e.owner_subject=NEW.owner_subject
              AND e.kind='share' AND e.consumed_at IS NOT NULL AND octet_length(e.snapshot_json::text)<=5242880
              AND octet_length(e.manifest_json::text)<=4194304;
          IF NOT FOUND OR supplied->'v' IS DISTINCT FROM '1'::jsonb OR supplied->>'v' IS DISTINCT FROM '1' OR
             supplied->>'share' IS DISTINCT FROM NEW.id OR supplied->>'review' IS DISTINCT FROM review.seal OR
             octet_length(supplied::text)>4194304 OR jsonb_typeof(supplied->'bindings') IS DISTINCT FROM 'array'
             OR jsonb_array_length(supplied->'bindings') NOT BETWEEN 1 AND 200 THEN
             RAISE EXCEPTION 'Share original does not match review' USING ERRCODE='23514'; END IF;

          WITH groups AS MATERIALIZED (
            SELECT b->>'run_id' AS run,b->>'generation_id' AS generation,b->>'manifest_sha256' AS checksum,
                   b->'results' AS pins FROM jsonb_array_elements(review.snapshot->'memory_bindings') b
          ), selected AS MATERIALIZED (
            SELECT g.*,u.message_id AS message FROM groups g JOIN public.koinon_chat_runs u ON u.id=g.run
              JOIN public.koinon_chat_threads t ON t.id=u.thread_id
              JOIN public.koinon_chat_messages m ON m.id=u.message_id AND m.thread_id=t.id
              WHERE t.subject=NEW.owner_subject AND t.tenant_id=NEW.tenant_id AND u.tenant_id=NEW.tenant_id
                AND t.id=review.snapshot->>'thread_id' AND t.deleted_at IS NULL AND m.role='assistant'
                AND EXISTS (SELECT FROM jsonb_array_elements(review.snapshot->'messages') v
                            WHERE v->>'role'='assistant' AND v->>'id'=m.id)
          ), manifest_rows AS MATERIALIZED (
            SELECT s.*,m.manifest_json::text AS body,m.manifest_sha256 AS actual
            FROM selected s LEFT JOIN public.koinon_chat_memory_manifests m ON m.generation_id=s.generation
            WHERE (m.id IS NULL AND NOT pg_catalog.row_security_active('public.koinon_chat_memory_manifests'))
               OR (m.run_id=s.run AND m.thread_id=review.snapshot->>'thread_id'
                   AND m.subject=NEW.owner_subject AND m.tenant_id=NEW.tenant_id)
          ), members AS MATERIALIZED (
            SELECT s.run,s.generation,r.id,r.kind,r.payload::text AS body FROM selected s
            JOIN public.koinon_chat_tool_results r ON r.run_id=s.run AND (
              (r.kind='generation' AND r.id=s.generation) OR
              (r.kind<>'generation' AND r.payload->>'generation_id' IS NOT DISTINCT FROM s.generation))
            LIMIT 2001
          ), pins AS MATERIALIZED (
            SELECT s.run,s.generation,p->>'id' AS id,p->>'sha256' AS checksum
            FROM selected s, jsonb_array_elements(s.pins) p LIMIT 2001
          ), bounds AS MATERIALIZED (
            SELECT NOT pg_catalog.row_security_active('public.koinon_chat_tool_results')
               AND (SELECT count(*) BETWEEN 1 AND 200 FROM groups)
               AND (SELECT count(*) FROM groups)=(SELECT count(*) FROM (SELECT DISTINCT run,generation FROM groups) d)
               AND (SELECT count(*) FROM groups)=(SELECT count(*) FROM manifest_rows)
               AND (SELECT count(*)<=2000 AND coalesce(sum(octet_length(body)),0)<=33554432 FROM members)
               AND (SELECT coalesce(sum(octet_length(body)),0)<=33554432 FROM manifest_rows)
               AND (SELECT count(*) FROM pins)=(SELECT count(*) FROM members) AS ok
          ), matched_pins AS MATERIALIZED (
            SELECT m.run,m.generation,m.id,jsonb_build_array(m.id,m.kind,p.checksum,
              public.koinon_share_member_native(m.id,m.run,m.kind,m.body)) AS identity
            FROM members m JOIN pins p ON p.id=m.id AND p.run=m.run
              AND p.generation IS NOT DISTINCT FROM m.generation
            WHERE (SELECT ok FROM bounds) AND p.checksum ~ '^[a-f0-9]{64}$'
          ), expected AS (
            SELECT jsonb_build_object('run',m.run,'generation',m.generation,'message',m.message,
              'manifest_sha256',m.checksum,'manifest_native',encode(sha256(convert_to(m.body,'UTF8')),'hex'),
              'results',coalesce((SELECT jsonb_agg(p.identity ORDER BY p.id) FROM matched_pins p
                WHERE p.run=m.run AND p.generation IS NOT DISTINCT FROM m.generation),'[]')) AS binding
            FROM manifest_rows m WHERE (SELECT ok FROM bounds) AND m.actual IS NOT DISTINCT FROM m.checksum
              AND (m.generation IS NULL OR EXISTS(SELECT FROM members p
                    WHERE p.run=m.run AND p.id=m.generation AND p.kind='generation'))
          ), reported AS (SELECT b FROM jsonb_array_elements(supplied->'bindings') b)
          SELECT (SELECT ok FROM bounds)
             AND (SELECT count(DISTINCT id) FROM matched_pins)=(SELECT count(*) FROM members)
             AND (SELECT count(*) FROM expected)=(SELECT count(*) FROM groups)
             AND NOT EXISTS (SELECT binding FROM expected EXCEPT ALL SELECT b FROM reported)
             AND NOT EXISTS (SELECT b FROM reported EXCEPT ALL SELECT binding FROM expected)
            INTO valid;
          IF valid IS DISTINCT FROM true THEN
             RAISE EXCEPTION 'Share originals differ from retained members' USING ERRCODE='23514'; END IF;
          RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER check_share_binding_originals BEFORE INSERT ON public.koinon_conversation_shares
        FOR EACH ROW WHEN (NEW.recorded_binding_originals IS NOT NULL)
        EXECUTE FUNCTION public.koinon_check_share_binding_originals()
    """)
    op.execute("""
        CREATE TRIGGER immutable_share_binding_originals BEFORE DELETE OR UPDATE OF
        recorded_binding_originals,id,review_id,owner_subject,tenant_id,created_at ON public.koinon_conversation_shares FOR EACH ROW
        EXECUTE FUNCTION public.koinon_guard_share_binding_originals()
    """)


def downgrade():
    raise RuntimeError("Preserve retained share originals and repair forward")
