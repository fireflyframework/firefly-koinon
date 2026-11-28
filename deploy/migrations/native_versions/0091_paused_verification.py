# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Verify retained files for a paused policy in a separately authenticated process.

Apply before deploying the paused-folder verifier and refresh each process's grants.
An interrupted challenge can be retried until the validation expires. Repair forward.
"""

from alembic import op

revision = "koinon_0091_paused_verification"
down_revision = "koinon_0090_workbook_adoption"


def upgrade():
    op.execute("""
        CREATE TABLE koinon_adoption.paused_challenges(
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            validation_id uuid NOT NULL REFERENCES public.koinon_content_mapping_validations(id) ON DELETE CASCADE,
            tenant_id text NOT NULL, owner_id text NOT NULL, mapping_id text NOT NULL, operation_id uuid NOT NULL,
            purpose text NOT NULL CHECK(purpose IN ('review','apply')), session_hash text NOT NULL,
            request jsonb NOT NULL, baseline jsonb NOT NULL, validation_revision integer NOT NULL, scan_bound integer NOT NULL,
            manifest_sha256 text NOT NULL, expires_at timestamptz NOT NULL,
            UNIQUE(validation_id,purpose)
        );
        CREATE TABLE koinon_adoption.paused_items(
            challenge uuid NOT NULL REFERENCES koinon_adoption.paused_challenges ON DELETE CASCADE,
            object_id text NOT NULL, candidate jsonb, stamp jsonb, complete_id text, complete_sha text,
            verified_until timestamptz,
            PRIMARY KEY(challenge,object_id)
        );
        REVOKE ALL ON koinon_adoption.paused_challenges,koinon_adoption.paused_items FROM PUBLIC;

        CREATE FUNCTION koinon_adoption.paused_objects(t text,m text,bound integer) RETURNS text[]
        LANGUAGE plpgsql STRICT SECURITY INVOKER SET search_path=pg_catalog AS $$
        DECLARE inspected integer; ids text[];
        BEGIN
            SELECT count(*),coalesce(array_agg(o.id ORDER BY o.id) FILTER(WHERE
                (o.remote_kind IS DISTINCT FROM 'folder' AND (o.published_local_revision IS NOT NULL
                 OR o.published_native_version_id IS NOT NULL)) OR EXISTS (
                    SELECT FROM public.koinon_content_imports a JOIN public.koinon_content_imported_versions ver
                    ON (ver.tenant_id,ver.attempt_id)=(a.tenant_id,a.id)
                    WHERE (a.tenant_id,a.mapping_id,a.object_id)=(t,m,o.id))),ARRAY[]::text[])
                INTO inspected,ids FROM (SELECT obj.id,obj.remote_kind,obj.published_local_revision,
                    obj.published_native_version_id FROM public.koinon_content_objects obj
                    WHERE (obj.tenant_id,obj.mapping_id)=(t,m) ORDER BY obj.id LIMIT bound+1) o;
            IF inspected>bound THEN RAISE EXCEPTION 'folder population exceeds review limit' USING ERRCODE='23514'; END IF;
            RETURN ids;
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.paused_objects(text,text,integer) FROM PUBLIC;

        CREATE FUNCTION koinon_adoption.begin_paused(t text, actor text, m text, v uuid, op_id uuid,
            stage text, browser text, selection jsonb, bound integer)
        RETURNS jsonb LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path=pg_catalog SET app.tenant_id='' SET lock_timeout='2s' AS $$
        DECLARE b jsonb; val public.koinon_content_mapping_validations; token uuid; ids text[];
            previous koinon_adoption.paused_challenges;
        BEGIN
            PERFORM set_config('app.tenant_id',t,true);
            b:=koinon_adoption.paused_policy(t,m);
            SELECT * INTO val FROM public.koinon_content_mapping_validations WHERE id=v FOR SHARE;
            IF (val.tenant_id,val.owner,val.mapping_id,val.session_hash,val.api_version,val.state,val.root_kind,
                val.expected_revision,val.connection_id,val.connection_revision) IS DISTINCT FROM
                (t,actor,m,browser,2::smallint,'complete','folder',(b->>'mapping_revision')::integer,
                b->>'connection_id',(b->>'connection_revision')::integer)
                OR val.expires_at<=clock_timestamp() OR val.manifest_sha256 IS NULL
                OR NOT val.enumeration_complete OR NOT val.root_captured OR b->>'owner' IS DISTINCT FROM actor
                OR bound NOT BETWEEN 1 AND least(val.scan_max_items,1000000) OR stage NOT IN ('review','apply')
                OR (selection->>'source_kind',selection->>'connection_id',selection->>'drive_id',selection->>'root_id',
                    selection#>>'{destination,workspace_id}',selection#>>'{destination,project_id}',selection#>>'{destination,parent_id}')
                    IS DISTINCT FROM ('folder',b->>'connection_id',b->>'drive_id',b->>'root_id',b->>'workspace_id',
                        b->>'project_id',b->>'parent_id')
                OR NOT koinon_adoption.workspace_writer(t,actor,b->>'workspace_id') THEN
                RAISE EXCEPTION 'paused validation changed' USING ERRCODE='23514';
            END IF;
            ids:=koinon_adoption.paused_objects(t,m,bound);
            SELECT * INTO previous FROM koinon_adoption.paused_challenges WHERE (validation_id,purpose)=(v,stage);
            IF previous.operation_id=op_id AND (previous.request,previous.scan_bound)
               IS DISTINCT FROM (selection,bound) THEN
                RAISE EXCEPTION 'paused operation request changed' USING ERRCODE='23514';
            END IF;
            IF (previous.operation_id,previous.request,previous.baseline,previous.validation_revision)
                IS NOT DISTINCT FROM (op_id,selection,b,val.revision) AND previous.expires_at>clock_timestamp()
                AND ids=ARRAY(SELECT object_id FROM koinon_adoption.paused_items
                              WHERE challenge=previous.id ORDER BY object_id) THEN
                RETURN jsonb_build_object('challenge_id',previous.id,'object_ids',ARRAY(
                    SELECT object_id FROM koinon_adoption.paused_items
                    WHERE challenge=previous.id AND (verified_until IS NULL OR verified_until<=clock_timestamp())
                    ORDER BY object_id));
            END IF;
            DELETE FROM koinon_adoption.paused_challenges WHERE id=previous.id;
            INSERT INTO koinon_adoption.paused_challenges(validation_id,tenant_id,owner_id,mapping_id,operation_id,purpose,
                session_hash,request,baseline,validation_revision,scan_bound,manifest_sha256,expires_at)
                VALUES(v,t,actor,m,op_id,stage,browser,selection,b,val.revision,bound,val.manifest_sha256,
                    least(val.expires_at,clock_timestamp()+interval '5 minutes')) RETURNING id INTO token;
            INSERT INTO koinon_adoption.paused_items(challenge,object_id) SELECT token,unnest(ids);
            RETURN jsonb_build_object('challenge_id',token,'object_ids',ids);
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.begin_paused(text,text,text,uuid,uuid,text,text,jsonb,integer) FROM PUBLIC;

        CREATE FUNCTION koinon_adoption.paused_candidate(ch uuid, objid text)
        RETURNS jsonb LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path=pg_catalog SET app.tenant_id='' SET lock_timeout='2s' AS $$
        DECLARE h koinon_adoption.paused_challenges; result jsonb; b jsonb;
        BEGIN
            SELECT * INTO h FROM koinon_adoption.paused_challenges WHERE id=ch;
            IF h.id IS NULL OR h.expires_at<=clock_timestamp() OR NOT EXISTS(
                SELECT FROM koinon_adoption.paused_items WHERE (challenge,object_id)=(ch,objid)) THEN RETURN NULL; END IF;
            PERFORM set_config('app.tenant_id',h.tenant_id,true);
            b:=koinon_adoption.paused_policy(h.tenant_id,h.mapping_id);
            IF b IS DISTINCT FROM h.baseline OR NOT koinon_adoption.workspace_writer(h.tenant_id,h.owner_id,b->>'workspace_id')
                THEN RETURN NULL; END IF;
            SELECT jsonb_build_object('tenant_id',h.tenant_id,'mapping_id',h.mapping_id,'owner',h.owner_id,
                'connection_id',m.connection_id,'workspace_id',m.workspace_id,'connection_revision',v.connection_revision,
                'policy_id',b->>'policy_id','authority_epoch',
                    public.koinon_recorded_part_authority(h.tenant_id,h.owner_id,h.owner_id,NULL),
                'validation_id',v.id,'challenge_id',ch,'object_id',o.id,'generation',o.generation,
                'authority_sha256',v.authority_sha256,'producer',p.proof,'remote_version',o.remote_version,
                'item_id',o.item_id,'name',o.remote_name,'ancestry',o.remote_ancestry_json,
                'drive_id',m.drive_id,'provider',m.provider,'remote_subject',m.external_subject,
                'remote_tenant',m.external_tenant,'route',r.route,'endpoint',s.endpoint,'namespace',s.namespace,
                'key',s.key,'version_id',s.version_id,'action','settle',
                'storage_sha256',encode(sha256(convert_to(jsonb_build_array(1,r.route,s.endpoint,s.namespace,s.key,s.version_id)::text,'UTF8')),'hex'))
              INTO result
              FROM public.koinon_content_mapping_validations v
              JOIN public.koinon_content_mappings m ON (m.tenant_id,m.id,m.owner)=(v.tenant_id,v.mapping_id,v.owner)
              JOIN public.koinon_content_objects o ON (o.tenant_id,o.mapping_id,o.id)=(m.tenant_id,m.id,objid)
              CROSS JOIN LATERAL public.koinon_adoption_producer(m.tenant_id,m.id,o.id,o.published_local_revision) p(proof)
              JOIN public.koinon_content_original_versions s ON s.attempt_id=p.proof->>'attempt_id'
              JOIN public.koinon_content_original_reservations r ON r.attempt_id=s.attempt_id
              WHERE (v.id,v.revision,v.manifest_sha256,v.state)=(h.validation_id,h.validation_revision,h.manifest_sha256,'complete')
                AND v.expires_at>clock_timestamp() AND p.proof->>'retained_version_id'=s.version_id
                AND o.remote_kind='file' AND o.remote_version=p.proof->>'remote_version'
                AND p.proof->'same_source_and_destination'='true'::jsonb
                AND jsonb_typeof(o.remote_ancestry_json::jsonb)='array' AND o.remote_ancestry_json::jsonb->>0=m.root_id
                AND NOT (coalesce(h.request->'excluded_ids','[]') ? o.item_id)
                AND NOT EXISTS (SELECT FROM jsonb_array_elements_text(coalesce(h.request->'excluded_ids','[]')) ex(id)
                                 WHERE o.remote_ancestry_json::jsonb ? ex.id)
                AND (h.request->'recursive'='true' OR (h.request->'recursive'='false' AND jsonb_array_length(o.remote_ancestry_json::jsonb)=1))
                AND p.proof#>>'{format_observation,mime_type}' NOT LIKE 'application/vnd.google-apps.%'
                AND EXISTS (SELECT FROM jsonb_array_elements(h.request#>'{processing_policy,routes}') AS chosen(route_json)
                    WHERE right(lower(o.remote_name),length(chosen.route_json->>'format'))=chosen.route_json->>'format'
                    AND right(lower(p.proof#>>'{format_observation,name}'),length(chosen.route_json->>'format'))=chosen.route_json->>'format'
                    AND chosen.route_json->>'processor_revision'=p.proof->>'processor_revision'
                    AND (chosen.route_json->>'mode',p.proof->>'native_domain') IN (('document','canon'),('dataset','structured')));
            RETURN result;
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.paused_candidate(uuid,text) FROM PUBLIC;
        CREATE FUNCTION koinon_adoption.paused_workbook(ch uuid,objid text) RETURNS jsonb
        LANGUAGE sql STRICT SECURITY DEFINER SET search_path=pg_catalog SET lock_timeout='2s' AS $$
            SELECT koinon_adoption.current_workbook(koinon_adoption.paused_candidate(ch,objid))
        $$;
        REVOKE ALL ON FUNCTION koinon_adoption.paused_workbook(uuid,text) FROM PUBLIC;
    """)
    _observation_and_receipts()


def _observation_and_receipts():
    op.execute("""
        CREATE FUNCTION koinon_adoption.paused_observation(ch uuid,objid text) RETURNS jsonb
        LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path=pg_catalog SET lock_timeout='2s' AS $$
        DECLARE c jsonb; result jsonb;
        BEGIN
            c:=koinon_adoption.paused_candidate(ch,objid);
            IF c IS NULL THEN RETURN NULL; END IF;
            SELECT jsonb_build_object('tenant_id',h.tenant_id,'owner',h.owner_id,'connection_id',cn.id,
                'connection_revision',cn.revision,'provider',cn.provider,'remote_subject',cn.external_subject,
                'remote_tenant',cn.external_tenant,'drive_id',c->>'drive_id','item_id',c->>'item_id',
                'remote_version',c->>'remote_version','root_id',h.baseline->>'root_id','root_ancestry',p.root_ancestry_json,
                'ancestry',o.remote_ancestry_json,'recursive',h.request->'recursive','excluded_ids',h.request->'excluded_ids',
                'authority_sha256',c->>'authority_sha256','config_fingerprint',cn.config_fingerprint,
                'credential',replace(encode(cn.secret_ciphertext,'base64'),chr(10),''))
              INTO result FROM koinon_adoption.paused_challenges h
              JOIN public.koinon_content_connections cn ON (cn.tenant_id,cn.owner,cn.id)=
                (h.tenant_id,h.owner_id,h.baseline->>'connection_id')
              JOIN public.koinon_content_policies p ON (p.tenant_id,p.mapping_id,p.id)=(h.tenant_id,h.mapping_id,h.baseline->>'policy_id')
              JOIN public.koinon_content_objects o ON (o.tenant_id,o.mapping_id,o.id)=(h.tenant_id,h.mapping_id,objid)
              WHERE h.id=ch AND cn.status='connected' AND cn.secret_ciphertext IS NOT NULL AND cn.refresh_operation IS NULL;
            RETURN result;
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.paused_observation(uuid,text) FROM PUBLIC;

        CREATE FUNCTION koinon_adoption.finish_paused(ch uuid,objid text,expected jsonb,native_stamp jsonb,
            complete_id text,complete_sha text,remote_sha text,remote_size bigint)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog SET lock_timeout='2s' AS $$
        DECLARE c jsonb;
        BEGIN
            c:=koinon_adoption.paused_candidate(ch,objid);
            IF c IS NULL OR c IS DISTINCT FROM expected OR jsonb_typeof(native_stamp) IS DISTINCT FROM 'object'
               OR complete_id IS NULL OR complete_sha IS NULL OR
               (c#>>'{producer,sha256}',(c#>>'{producer,size_bytes}')::bigint) IS DISTINCT FROM (remote_sha,remote_size)
               OR remote_size NOT BETWEEN 1 AND 134217728 OR complete_sha !~ '^[0-9a-f]{64}$'
               OR length(complete_id) NOT BETWEEN 1 AND 256 THEN
                RAISE EXCEPTION 'paused file proof changed' USING ERRCODE='23514'; END IF;
            UPDATE koinon_adoption.paused_items SET candidate=c,stamp=native_stamp,complete_id=finish_paused.complete_id,
                complete_sha=finish_paused.complete_sha,verified_until=clock_timestamp()+interval '30 seconds'
                WHERE (challenge,object_id)=(ch,objid);
            IF NOT FOUND THEN RAISE EXCEPTION 'paused file challenge expired' USING ERRCODE='23514'; END IF;
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.finish_paused(uuid,text,jsonb,jsonb,text,text,text,bigint) FROM PUBLIC;

        CREATE FUNCTION koinon_adoption.consume_paused(ch uuid,t text,actor text,m text,v uuid,op_id uuid,stage text,
            browser text,selection jsonb) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog
            SET app.tenant_id='' SET lock_timeout='2s' AS $$
        DECLARE h koinon_adoption.paused_challenges; i koinon_adoption.paused_items; c jsonb; b jsonb;
        BEGIN
            PERFORM set_config('app.tenant_id',t,true);
            b:=koinon_adoption.paused_policy(t,m);
            SELECT * INTO h FROM koinon_adoption.paused_challenges WHERE id=ch FOR UPDATE;
            IF h.id IS NULL OR (h.tenant_id,h.owner_id,h.mapping_id,h.validation_id,h.operation_id,h.purpose,h.session_hash,h.request,h.baseline)
               IS DISTINCT FROM (t,actor,m,v,op_id,stage,browser,selection,b)
               OR h.expires_at<=clock_timestamp() OR NOT EXISTS(SELECT FROM public.koinon_content_mapping_validations val
                   WHERE (val.id,val.revision,val.state,val.manifest_sha256)=(v,h.validation_revision,'complete',h.manifest_sha256)
                     AND val.expires_at>clock_timestamp() FOR SHARE)
               OR NOT koinon_adoption.workspace_writer(t,actor,b->>'workspace_id') THEN
                RAISE EXCEPTION 'paused validation changed' USING ERRCODE='23514'; END IF;
            IF koinon_adoption.paused_objects(t,m,h.scan_bound) IS DISTINCT FROM
               ARRAY(SELECT object_id FROM koinon_adoption.paused_items WHERE challenge=ch ORDER BY object_id) THEN
                RAISE EXCEPTION 'paused folder population changed' USING ERRCODE='23514'; END IF;
            FOR i IN SELECT * FROM koinon_adoption.paused_items WHERE challenge=ch ORDER BY object_id FOR UPDATE LOOP
                c:=koinon_adoption.paused_candidate(ch,i.object_id);
                IF c IS NULL OR c IS DISTINCT FROM i.candidate OR i.verified_until IS NULL OR i.verified_until<=clock_timestamp()
                    THEN RAISE EXCEPTION 'paused file proof missing or changed' USING ERRCODE='23514'; END IF;
                PERFORM koinon_adoption.checked_witness(c,i.stamp,i.complete_id,i.complete_sha);
            END LOOP;
            DELETE FROM koinon_adoption.paused_challenges WHERE id=ch;
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.consume_paused(uuid,text,text,text,uuid,uuid,text,text,jsonb) FROM PUBLIC;
    """)


def downgrade():
    raise RuntimeError("Repair forward to preserve folder verification evidence")
