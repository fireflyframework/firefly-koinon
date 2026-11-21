# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bind original source references to their exact retained memory result and ordinal."""

from alembic import op

revision = "koinon_0080_source_originals"
down_revision = "koinon_0079_share_bindings"


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    op.execute("""
        CREATE SCHEMA koinon_recorded;
        REVOKE ALL ON SCHEMA koinon_recorded FROM PUBLIC;
        GRANT USAGE ON SCHEMA koinon_recorded TO koinon_release_proof_owner;
        CREATE TABLE koinon_recorded.native_targets (
            logical_name text PRIMARY KEY CHECK(logical_name='canon'),installation uuid NOT NULL
        );
        GRANT SELECT ON koinon_recorded.native_targets TO koinon_release_proof_owner;
        CREATE FUNCTION koinon_recorded.local_canon_installation() RETURNS uuid
            LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
            DECLARE current_installation uuid;
            BEGIN
                IF to_regprocedure('public.canon_recorded_installation()') IS NULL THEN RETURN NULL; END IF;
                EXECUTE 'SELECT public.canon_recorded_installation()' INTO current_installation;
                RETURN current_installation;
            END $$;
        REVOKE ALL ON FUNCTION koinon_recorded.local_canon_installation() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION koinon_recorded.local_canon_installation() TO koinon_release_proof_owner;
        CREATE TABLE koinon_recorded.part_targets (
            result_id varchar(64) NOT NULL REFERENCES public.koinon_chat_tool_results(id) ON DELETE CASCADE,
            source_ordinal integer NOT NULL CHECK(source_ordinal BETWEEN 0 AND 499),
            original_hash text NOT NULL,installation uuid NOT NULL,tenant_id varchar(64) NOT NULL,
            workspace_id varchar(64) NOT NULL,source_id varchar(64) NOT NULL,
            PRIMARY KEY(result_id,source_ordinal)
        );
        GRANT SELECT,INSERT ON koinon_recorded.part_targets TO koinon_release_proof_owner;
        CREATE FUNCTION koinon_recorded.capture_part_targets() RETURNS trigger
            LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
            DECLARE sources jsonb; parent text;
            BEGIN
                IF octet_length(NEW.payload::text)>16777216 THEN RETURN NULL; END IF;
                sources:=NEW.payload::jsonb#>'{source_manifest,sources}';
                IF jsonb_typeof(sources) IS DISTINCT FROM 'array' OR jsonb_array_length(sources)>500 OR
                    NEW.payload::jsonb#>'{source_manifest,complete}' IS DISTINCT FROM 'true'::jsonb OR
                    NOT EXISTS(SELECT FROM koinon_recorded.native_targets) THEN RETURN NULL; END IF;
                parent:=public.koinon_release_native_hash('memory-pin-v1',
                    jsonb_build_array(NEW.id,NEW.id,NEW.run_id,NEW.kind,NEW.payload::text));
                INSERT INTO koinon_recorded.part_targets
                    SELECT NEW.id,ord-1,public.koinon_release_native_hash('memory-source-original-v1',
                        jsonb_build_array(parent,ord-1,ref)),installation,r.tenant_id,b.native_workspace_id,
                        b.native_id
                    FROM public.koinon_chat_runs r
                    CROSS JOIN koinon_recorded.native_targets target
                    CROSS JOIN jsonb_array_elements(sources) WITH ORDINALITY a(ref,ord)
                    JOIN public.lattice_catalog c ON c.id=ref->>'asset_id' AND c.kind='document'
                    JOIN public.lattice_domain_bindings b ON (b.tenant_id,b.catalog_id,b.workspace_id,b.domain,
                        b.entity_kind)=(c.tenant_id,c.id,c.workspace_id,'canon','document')
                    JOIN public.lattice_domain_bindings w ON (w.tenant_id,w.catalog_id,w.domain,w.entity_kind,
                        w.native_id)=(b.tenant_id,c.workspace_id,'canon','workspace',b.native_workspace_id)
                    WHERE r.id=NEW.run_id AND target.installation=koinon_recorded.local_canon_installation()
                        AND c.tenant_id=r.tenant_id AND c.parent_id=ref->>'source_id'
                        AND ref->>'kind'='document' AND ref->>'source_part_id' IS NOT NULL
                        AND ref->>'source_part_sha256' ~ '^[0-9a-f]{64}$';
                RETURN NULL;
            END $$;
        ALTER FUNCTION koinon_recorded.capture_part_targets() OWNER TO koinon_release_proof_owner;
        REVOKE ALL ON FUNCTION koinon_recorded.capture_part_targets() FROM PUBLIC;
        CREATE TRIGGER capture_original_part_target AFTER INSERT ON public.koinon_chat_tool_results
            FOR EACH ROW WHEN (NEW.payload->'source_manifest' IS NOT NULL)
            EXECUTE FUNCTION koinon_recorded.capture_part_targets();
        CREATE TABLE koinon_recorded.memory_source_originals (
            release_id varchar(64) NOT NULL, rv integer NOT NULL CHECK(rv=1),
            mv integer NOT NULL CHECK(mv=1), dependency_ordinal integer NOT NULL, pin_ordinal integer NOT NULL,
            source_ordinal integer NOT NULL CHECK(source_ordinal BETWEEN 0 AND 499),
            parent_result_id varchar(64) NOT NULL,parent_canonical varchar(64) NOT NULL,
            parent_native varchar(64) NOT NULL,reference_canonical varchar(64) NOT NULL,
            reference_native varchar(64) NOT NULL, identity jsonb NOT NULL,
            quote_sha256 varchar(64),quote_octets integer,
            PRIMARY KEY(release_id,rv,mv,dependency_ordinal,pin_ordinal,source_ordinal),
            FOREIGN KEY(release_id,rv,mv,dependency_ordinal,pin_ordinal) REFERENCES public.koinon_answer_memory_pins,
            CHECK (reference_canonical ~ '^[0-9a-f]{64}$' AND reference_native ~ '^[0-9a-f]{64}$'
                AND (quote_sha256 IS NULL)=(quote_octets IS NULL)
                AND (quote_sha256 IS NULL OR quote_sha256 ~ '^[0-9a-f]{64}$')
                AND (quote_octets IS NULL OR quote_octets BETWEEN 0 AND 32000))
        );
        GRANT SELECT,INSERT ON koinon_recorded.memory_source_originals TO koinon_release_proof_owner;
        CREATE TRIGGER immutable BEFORE INSERT OR UPDATE OR DELETE ON koinon_recorded.memory_source_originals
            FOR EACH ROW EXECUTE FUNCTION public.koinon_original_memory_immutable();
        CREATE TRIGGER no_truncate BEFORE TRUNCATE ON koinon_recorded.memory_source_originals
            FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_original_memory_immutable();
    """)
    op.execute("""
        CREATE FUNCTION public.koinon_publish_source_originals(release_key text, proposed jsonb,
            job text,claim text,job_revision integer,worker text,attempt_no integer)
        RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE memory jsonb; actual jsonb; stored_count integer;
        BEGIN
            IF jsonb_typeof(proposed) IS DISTINCT FROM 'array' OR jsonb_array_length(proposed)>500
                OR octet_length(proposed::text)>4194304 THEN
                RAISE EXCEPTION 'Original source set is too large' USING ERRCODE='P5501'; END IF;
            memory:=public.koinon_prepare_release_memory(release_key,job,claim,job_revision,worker,attempt_no);
            IF memory->>'release_id' IS DISTINCT FROM release_key OR NOT EXISTS(
                SELECT FROM public.koinon_answer_memory_attestations h WHERE h.release_result_id=release_key
                AND h.release_projection_version=1 AND h.memory_projection_version=1
                AND encode(h.native_state_sha256,'hex')=memory->>'native_state_sha256') THEN
                RAISE EXCEPTION 'Original source memory unavailable' USING ERRCODE='P5503'; END IF;
            WITH pins AS MATERIALIZED (
                SELECT p.id,p.run_id,p.kind,p.ordinal,p.dependency_ordinal,p.sha256,p.native_sha256,r.payload
                FROM public.koinon_answer_memory_pins p JOIN public.koinon_chat_tool_results r ON
                    (r.id,r.run_id,r.kind)=(p.id,p.run_id,p.kind)
                WHERE p.release_result_id=release_key AND p.release_projection_version=1
                    AND p.memory_projection_version=1
            ), limits AS MATERIALIZED (
                SELECT coalesce(sum(octet_length(payload::text)),0)<=33554432 AND
                    coalesce(sum(CASE WHEN jsonb_typeof(payload::jsonb#>'{source_manifest,sources}')='array'
                        THEN jsonb_array_length(payload::jsonb#>'{source_manifest,sources}') ELSE 0 END),0)<=500
                    AS ok FROM pins
            ), bounded AS MATERIALIZED (
                SELECT * FROM pins WHERE (SELECT ok FROM limits)
            ), sources AS MATERIALIZED (
                SELECT p.*,pos::integer-1 AS source_ordinal,src FROM bounded p CROSS JOIN LATERAL
                    jsonb_array_elements(p.payload::jsonb#>'{source_manifest,sources}') WITH ORDINALITY s(src,pos)
            )
            SELECT CASE WHEN (SELECT ok FROM limits) THEN coalesce(jsonb_agg(jsonb_build_object(
                'dep',dependency_ordinal,'pin',ordinal,'ord',source_ordinal,'id',id,'parent',sha256,
                'native',native_sha256,'identity',jsonb_strip_nulls(src-ARRAY['title','quote','section',
                    'availability','current_revision']),
                'qhash',encode(sha256(convert_to(src->>'quote','UTF8')),'hex'),'qbytes',octet_length(src->>'quote'),
                'raw',public.koinon_release_native_hash('memory-source-original-v1',
                    jsonb_build_array(native_sha256,source_ordinal,src))) ORDER BY dependency_ordinal,ordinal,
                    source_ordinal),'[]') END INTO actual FROM sources;

            IF actual IS NULL OR jsonb_array_length(actual)<>jsonb_array_length(proposed)
                OR octet_length(actual::text)>4194304 THEN
                RAISE EXCEPTION 'Incomplete original source set' USING ERRCODE='P5503'; END IF;
            IF EXISTS(SELECT FROM jsonb_array_elements(actual) WITH ORDINALITY a(x,n)
                JOIN jsonb_array_elements(proposed) WITH ORDINALITY b(y,n) USING(n)
                WHERE x-'raw' IS DISTINCT FROM y-'canonical' OR
                    (y->>'canonical') IS NULL OR (y->>'canonical') !~ '^[0-9a-f]{64}$') THEN
                RAISE EXCEPTION 'Original source occurrence changed' USING ERRCODE='P5503'; END IF;
            INSERT INTO koinon_recorded.memory_source_originals SELECT release_key,1,1,
                (x->>'dep')::integer,(x->>'pin')::integer,(x->>'ord')::integer,x->>'id',x->>'parent',x->>'native',
                y->>'canonical',x->>'raw',x->'identity',x->>'qhash',(x->>'qbytes')::integer
                FROM jsonb_array_elements(actual) WITH ORDINALITY a(x,n)
                JOIN jsonb_array_elements(proposed) WITH ORDINALITY b(y,n) USING(n)
                ON CONFLICT DO NOTHING;
            SELECT count(*) INTO stored_count FROM koinon_recorded.memory_source_originals s
                JOIN jsonb_array_elements(actual) WITH ORDINALITY a(x,n) ON
                    (s.dependency_ordinal,s.pin_ordinal,s.source_ordinal)=
                    ((x->>'dep')::integer,(x->>'pin')::integer,(x->>'ord')::integer)
                JOIN jsonb_array_elements(proposed) WITH ORDINALITY b(y,n) ON b.n=a.n
                WHERE s.release_id=release_key AND s.reference_canonical=y->>'canonical'
                    AND s.reference_native=x->>'raw';
            IF stored_count<>jsonb_array_length(actual) THEN
                RAISE EXCEPTION 'Stored source original differs' USING ERRCODE='P5503'; END IF;
            RETURN stored_count;
        END $$;
        ALTER FUNCTION public.koinon_publish_source_originals(text,jsonb,text,text,integer,text,integer)
            OWNER TO koinon_release_proof_owner;
        REVOKE ALL ON FUNCTION public.koinon_publish_source_originals(text,jsonb,text,text,integer,text,integer)
            FROM PUBLIC;
    """)
    op.execute("""
        CREATE FUNCTION public.koinon_compare_recorded_part_originals(actor text,tenant text,
            candidates jsonb,requested jsonb) RETURNS jsonb
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
        WITH wanted AS MATERIALIZED (
            SELECT x->>'release' AS rel,x->>'generation' AS gen,x->>'state' AS state,
                (x->>'dependency')::integer AS dep,x->>'dep_generation' AS dep_gen,
                x->>'dep_native' AS dep_native,(x->>'pin')::integer AS pin,x->>'id' AS id,
                x->>'run' AS run,x->>'kind' AS kind,x->>'canonical' AS canonical,x->>'native' AS native
            FROM jsonb_array_elements(CASE WHEN jsonb_typeof(candidates)='array'
                AND jsonb_array_length(candidates) BETWEEN 1 AND 2000
                AND octet_length(candidates::text)<=4194304 THEN candidates ELSE '[]' END) a(x)
        ), parents AS MATERIALIZED (
            SELECT w.*,r.payload FROM wanted w
            JOIN public.koinon_answer_release_proofs a ON (a.release_result_id,a.projection_version)=(w.rel,1)
                AND (a.owner_subject,a.tenant_id)=(actor,tenant) AND a.generation_id IS NOT DISTINCT FROM w.gen
            JOIN public.koinon_answer_memory_attestations h ON
                (h.release_result_id,h.release_projection_version,h.memory_projection_version)=(w.rel,1,1)
                AND encode(h.native_state_sha256,'hex')=w.state AND h.answer_state_sha256=a.state_sha256
            JOIN public.koinon_answer_memory_dependencies d ON
                (d.release_result_id,d.release_projection_version,d.memory_projection_version,d.ordinal)
                =(w.rel,1,1,w.dep) AND (d.run_id,d.native_sha256)=(w.run,w.dep_native)
                AND d.generation_id IS NOT DISTINCT FROM w.dep_gen
            JOIN public.koinon_answer_memory_pins p ON (p.release_result_id,p.release_projection_version,
                p.memory_projection_version,p.dependency_ordinal,p.ordinal)=(w.rel,1,1,w.dep,w.pin)
                AND (p.id,p.run_id,p.kind,p.sha256,p.native_sha256)=(w.id,w.run,w.kind,w.canonical,w.native)
            JOIN public.koinon_chat_tool_results r ON (r.id,r.run_id,r.kind)=(w.id,w.run,w.kind)
        ), bounds AS MATERIALIZED (
            SELECT count(*)>0 AND count(*)=(SELECT count(*) FROM wanted)
                AND count(DISTINCT (rel,dep,pin))=count(*)
                AND sum(octet_length(payload::text)+coalesce(
                    octet_length((payload::jsonb#>'{source_manifest,sources}')::text),0)+512)<=33554432
                AND bool_and(coalesce(jsonb_typeof(payload::jsonb#>'{source_manifest,sources}'),'array')='array')
                AND sum(CASE WHEN jsonb_typeof(payload::jsonb#>'{source_manifest,sources}')='array'
                    THEN jsonb_array_length(payload::jsonb#>'{source_manifest,sources}') ELSE 0 END)<=500 AS ok
            FROM parents
        ), checked AS MATERIALIZED (
            SELECT * FROM parents WHERE (SELECT ok FROM bounds)
        ), checked_parents AS MATERIALIZED (
            SELECT bool_and(native=public.koinon_release_native_hash('memory-pin-v1',
                jsonb_build_array(id,id,run,kind,payload::text))) AS ok FROM checked
        ), originals AS MATERIALIZED (
            SELECT c.*,s.src,s.n::integer-1 AS ord FROM checked c
            CROSS JOIN LATERAL jsonb_array_elements(c.payload::jsonb#>'{source_manifest,sources}')
                WITH ORDINALITY s(src,n) WHERE (SELECT ok FROM checked_parents)
        ), registered AS MATERIALIZED (
            SELECT installation FROM koinon_recorded.native_targets
                WHERE logical_name='canon' AND installation=koinon_recorded.local_canon_installation()
        ), matched AS MATERIALIZED (
            SELECT o.rel,o.dep,o.pin,o.id,o.ord,s.reference_canonical,s.reference_native,
                CASE WHEN live.workspace_id IS NOT NULL THEN jsonb_build_object('domain','canon',
                    'installation',orig.installation,'workspace',orig.workspace_id,'source',orig.source_id)
                    END AS target
            FROM originals o JOIN koinon_recorded.memory_source_originals s ON
                (s.release_id,s.rv,s.mv,s.dependency_ordinal,s.pin_ordinal,s.source_ordinal)
                =(o.rel,1,1,o.dep,o.pin,o.ord) AND
                (s.parent_result_id,s.parent_canonical,s.parent_native)=(o.id,o.canonical,o.native)
                AND o.payload::jsonb#>'{source_manifest,complete}'='true'::jsonb
                AND s.identity=requested AND s.quote_sha256 IS NULL AND s.quote_octets IS NULL
                AND s.reference_native=public.koinon_release_native_hash('memory-source-original-v1',
                    jsonb_build_array(o.native,o.ord,o.src))
            LEFT JOIN koinon_recorded.part_targets orig ON
                (orig.result_id,orig.source_ordinal,orig.original_hash,orig.tenant_id)
                =(o.id,o.ord,s.reference_native,tenant)
            LEFT JOIN registered registry ON registry.installation=orig.installation
            LEFT JOIN public.lattice_catalog c ON (c.id,c.kind,c.tenant_id,c.parent_id)=
                (s.identity->>'asset_id','document',tenant,s.identity->>'source_id')
            LEFT JOIN public.lattice_domain_bindings w ON (w.catalog_id,w.tenant_id,w.domain,w.entity_kind,
                w.native_id)=(c.workspace_id,tenant,'canon','workspace',orig.workspace_id)
            LEFT JOIN public.lattice_domain_bindings live ON (live.catalog_id,live.workspace_id,live.tenant_id,
                live.domain,live.entity_kind,live.native_workspace_id,live.native_id)
                =(c.id,c.workspace_id,tenant,'canon','document',w.native_id,orig.source_id)
                AND registry.installation IS NOT NULL
        )
        SELECT CASE WHEN requested->>'kind'='document' AND requested->>'source_part_id' IS NOT NULL
              AND requested->>'source_part_sha256' ~ '^[0-9a-f]{64}$' AND (SELECT ok FROM checked_parents)
              AND count(*)=(SELECT count(*) FROM originals)
            THEN coalesce(jsonb_agg(jsonb_build_object('release',rel,'dependency',dep,'pin_ordinal',pin,
                'pin',id,'ordinal',ord,'canonical',reference_canonical,'native',reference_native,'target',target)
                ORDER BY rel,dep,pin,ord),'[]') END FROM matched $$;
        ALTER FUNCTION public.koinon_compare_recorded_part_originals(text,text,jsonb,jsonb)
            OWNER TO koinon_release_proof_owner;
        REVOKE ALL ON FUNCTION public.koinon_compare_recorded_part_originals(text,text,jsonb,jsonb)
            FROM PUBLIC;
    """)


def downgrade():
    raise RuntimeError("Repair forward to retain original source bindings")
