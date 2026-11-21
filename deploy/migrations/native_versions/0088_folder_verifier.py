# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Resolve the exact admitted work for an isolated native publication verifier."""

from alembic import op

revision = "koinon_0088_folder_verifier"
down_revision = "koinon_0087_worker_fairness"
branch_labels = None
depends_on = None


def upgrade():
    _workspace_authority()
    op.execute("""
        CREATE FUNCTION koinon_adoption.verifier_candidate(
            t text, r text, w text, obs text, worker text, attempt integer
        ) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog
            SET app.tenant_id='' SET lock_timeout='2s' AS $$
        DECLARE authority jsonb; candidate jsonb;
        BEGIN
          IF NOT EXISTS (SELECT FROM public.koinon_content_sync_runs sr
             JOIN public.lattice_jobs j ON (j.id,j.tenant_id)=(sr.job_id,sr.tenant_id)
             WHERE (sr.tenant_id,sr.id,j.worker_id,j.attempts)=(t,r,worker,attempt)
              AND j.kind='content.source.reconcile' AND j.status='running' AND j.lease_until>clock_timestamp()
              AND sr.status='running' AND sr.cancel_requested_at IS NULL) THEN RETURN NULL; END IF;
          authority:=public.koinon_structure_authority(r,worker,attempt);
          IF NOT koinon_adoption.workspace_writer(t,authority->>'owner',authority->>'workspace_id') THEN
            RETURN NULL;
          END IF;
          PERFORM set_config('app.tenant_id',t,true);
          SELECT jsonb_build_object(
            'tenant_id',t,'mapping_id',m.id,'owner',m.owner,'connection_id',m.connection_id,'workspace_id',m.workspace_id,
            'connection_revision',(authority->>'connection_revision')::integer,
            'run_id',r,'work_id',w,'observation_id',obs,'worker_id',worker,'job_attempt',attempt,
            'policy_id',resolution.policy_id,'resolution_id',resolution.id,
            'authority_epoch',public.koinon_recorded_part_authority(t,m.owner,m.owner,NULL),
            'resolution_sha256',resolution.resolution_sha256,'object_id',obj.id,'generation',obj.generation,
            'authority_sha256',authority->>'authority_sha256','producer',producer,
            'remote_version',obj.remote_version,'item_id',obj.item_id,'drive_id',m.drive_id,
            'provider',m.provider,'remote_subject',m.external_subject,'remote_tenant',m.external_tenant,
            'event_sha256',event.event_sha256,
            'route',route.route,'endpoint',storage.endpoint,'namespace',storage.namespace,
            'key',storage.key,'version_id',storage.version_id,
            'storage_sha256',encode(sha256(convert_to(jsonb_build_array(1,route.route,storage.endpoint,
                          storage.namespace,storage.key,storage.version_id)::text,'UTF8')),'hex'),
            'action',CASE WHEN obj.remote_version IS DISTINCT FROM producer->>'remote_version'
                       OR resolution.processing_revision IS DISTINCT FROM producer->>'processor_revision'
                     THEN 'replace' WHEN work.error_code='SOURCE_METADATA_PENDING' THEN 'metadata'
                     ELSE 'settle' END)
          INTO candidate
          FROM public.koinon_content_mappings m
          JOIN public.koinon_content_sync_work work ON (work.tenant_id,work.mapping_id,work.id)=(t,m.id,w)
          JOIN public.koinon_content_objects obj ON (obj.tenant_id,obj.mapping_id,obj.id,obj.generation)=
                              (t,m.id,work.object_id,work.generation)
          JOIN public.koinon_content_sync_observations event ON
              (event.tenant_id,event.mapping_id,event.run_id,event.work_id,event.object_id,event.id,event.generation)=
              (t,m.id,r,w,obj.id,obs,obj.generation)
          JOIN public.koinon_content_file_processing_resolutions resolution ON
              (resolution.tenant_id,resolution.mapping_id,resolution.object_id,resolution.generation,resolution.id)=
              (t,m.id,obj.id,obj.generation,work.processing_resolution_id)
          CROSS JOIN LATERAL public.koinon_adoption_producer(t,m.id,obj.id,obj.published_local_revision) AS p(producer)
          JOIN public.koinon_content_original_versions storage ON storage.attempt_id=producer->>'attempt_id'
          JOIN public.koinon_content_original_reservations route ON route.attempt_id=storage.attempt_id
          WHERE m.tenant_id=t AND m.id=authority->>'mapping_id' AND m.schema_version=2
            AND resolution.policy_id=authority->>'policy_id'
            AND resolution.export_mime IS NULL AND resolution.resolved_mode=CASE producer->>'native_domain'
               WHEN 'canon' THEN 'document' WHEN 'structured' THEN 'dataset' END
            AND work.attempt_id IS NULL AND work.status IN ('admitted','processing','imported')
            AND work.remote_version=obj.remote_version AND event.remote_version=obj.remote_version
            AND obj.remote_kind='file' AND obj.generation>(producer->>'generation')::integer
            AND producer->>'processor_revision' IS NOT NULL AND producer->'same_source_and_destination'='true'::jsonb
            AND producer->>'retained_version_id'=storage.version_id AND
                (event.event_json#>>'{item,item_id}',event.event_json#>>'{item,version}',event.event_json#>>'{item,kind}')
                   =(obj.item_id,obj.remote_version,'file')
            AND NOT EXISTS(SELECT FROM public.koinon_content_sync_observations later
                  WHERE (later.tenant_id,later.run_id,later.work_id)=(t,r,w)
                  AND (later.page_sequence,later.item_sequence)>(event.page_sequence,event.item_sequence));
          RETURN candidate;
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.verifier_candidate(text,text,text,text,text,integer) FROM PUBLIC;
    """)
    _provider_observation()
    _verified_effects()


def downgrade():
    raise RuntimeError("Repair forward to preserve consumed folder verification evidence.")


def _workspace_authority():
    op.execute("""
        CREATE TABLE koinon_adoption.identity_policy(
          singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
          canonical_issuer text CHECK(length(canonical_issuer) BETWEEN 1 AND 2048)
        );
        INSERT INTO koinon_adoption.identity_policy(singleton) VALUES(true);
        REVOKE ALL ON koinon_adoption.identity_policy FROM PUBLIC;

        CREATE FUNCTION koinon_adoption.workspace_writer(t text, owner_id text, workspace text)
        RETURNS boolean LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path=pg_catalog SET lock_timeout='2s' AS $$
        BEGIN
          PERFORM id FROM public.lattice_memberships member
           WHERE (member.tenant_id,member.subject)=(t,owner_id) AND member.active
             AND (member.workspace_id IS NULL OR member.workspace_id=workspace)
             AND member.role IN ('editor','operator','admin')
           ORDER BY member.id LIMIT 1 FOR SHARE OF member;
          IF FOUND THEN RETURN true; END IF;
          PERFORM g.id FROM koinon_adoption.identity_policy policy
           JOIN public.koinon_identity_providers p ON p.canonical_issuer=policy.canonical_issuer
           JOIN public.koinon_identity_grants g ON (g.tenant_id,g.provider_id,g.policy_revision)=(t,p.id,p.policy_revision)
           JOIN public.koinon_identity_mappings m ON (m.id,m.tenant_id,m.provider_id,m.revision,m.role)=
                (g.mapping_id,t,p.id,g.mapping_revision,g.role)
           WHERE policy.singleton AND p.tenant_id=t AND p.status='active' AND m.enabled
             AND m.workspace_id IS NOT DISTINCT FROM g.workspace_id
             AND (g.workspace_id IS NULL OR g.workspace_id=workspace) AND g.subject=owner_id
             AND starts_with(owner_id,policy.canonical_issuer||'|')
             AND g.role IN ('editor','operator','admin') AND g.active AND g.expires_at>clock_timestamp()
           ORDER BY g.id LIMIT 1 FOR SHARE OF policy,p,m,g;
          RETURN FOUND;
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.workspace_writer(text,text,text) FROM PUBLIC;
    """)


def _provider_observation():
    op.execute("""
        CREATE FUNCTION koinon_adoption.provider_observation(t text,r text,w text,obs text,worker text,attempt integer)
          RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog SET lock_timeout='2s' AS $$
        DECLARE candidate jsonb; observed jsonb;
        BEGIN
          candidate:=koinon_adoption.verifier_candidate(t,r,w,obs,worker,attempt);
          IF candidate IS NULL THEN RETURN NULL; END IF;
          SELECT jsonb_build_object(
            'tenant_id',t,'owner',m.owner,'connection_id',c.id,'connection_revision',c.revision,
            'provider',c.provider,'remote_subject',c.external_subject,'remote_tenant',c.external_tenant,
            'drive_id',m.drive_id,'item_id',candidate->>'item_id','remote_version',candidate->>'remote_version',
            'root_id',m.root_id,'root_ancestry',p.root_ancestry_json,'ancestry',e.event_json->'ancestry',
            'recursive',p.policy_json#>'{request,recursive}','excluded_ids',p.policy_json#>'{request,excluded_ids}',
            'authority_sha256',p.authority_sha256,'config_fingerprint',c.config_fingerprint,
            'credential',replace(encode(c.secret_ciphertext,'base64'),chr(10),''))
          INTO observed
          FROM public.koinon_content_mappings m
          JOIN public.koinon_content_connections c ON (c.tenant_id,c.owner,c.id)=(t,m.owner,m.connection_id)
          JOIN public.koinon_content_policies p ON (p.tenant_id,p.mapping_id,p.id)=(t,m.id,candidate->>'policy_id')
          JOIN public.koinon_content_sync_observations e ON (e.tenant_id,e.run_id,e.work_id,e.id)=(t,r,w,obs)
          WHERE (m.tenant_id,m.id)=(t,candidate->>'mapping_id')
            AND c.status='connected' AND c.secret_ciphertext IS NOT NULL AND c.refresh_operation IS NULL
            AND e.event_json->'ancestry' IS NOT NULL AND jsonb_typeof((e.event_json->'ancestry')::jsonb)='array'
            AND (e.event_json->'ancestry'->>0)=m.root_id
            AND jsonb_typeof((p.policy_json#>'{request,excluded_ids}')::jsonb)='array'
            AND NOT EXISTS(SELECT FROM jsonb_array_elements_text((p.policy_json#>'{request,excluded_ids}')::jsonb) x(id)
               WHERE x.id=candidate->>'item_id' OR (e.event_json->'ancestry')::jsonb ? x.id)
            AND ((p.policy_json#>'{request,recursive}')::jsonb='true'::jsonb OR
              ((p.policy_json#>'{request,recursive}')::jsonb='false'::jsonb AND json_array_length(e.event_json->'ancestry')=1));
          RETURN observed;
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.provider_observation(text,text,text,text,text,integer) FROM PUBLIC;
    """)


def _verified_effects():
    op.execute("""
      CREATE TABLE koinon_adoption.pending_verifications (
        work_id text PRIMARY KEY REFERENCES public.koinon_content_sync_work(id) ON DELETE CASCADE,
        candidate jsonb NOT NULL, stamp jsonb NOT NULL,
        completeness_id text NOT NULL, completeness_sha256 text NOT NULL,
        remote_sha256 text NOT NULL, remote_size bigint NOT NULL, expires_at timestamptz NOT NULL
      );
      REVOKE ALL ON koinon_adoption.pending_verifications FROM PUBLIC;
      CREATE FUNCTION koinon_adoption.checked_witness(c jsonb, stamp jsonb, complete_id text, complete_sha text)
        RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog
        SET app.tenant_id='' SET app.workspace_id='' SET lock_timeout='2s' AS $$
      DECLARE p jsonb:=c->'producer'; witness text:=gen_random_uuid()::text; held boolean;
      BEGIN
        IF p->>'native_domain' IS DISTINCT FROM 'canon' OR complete_sha IS NULL OR complete_sha !~ '^[a-f0-9]{64}$'
            OR complete_id IS NULL OR length(complete_id) NOT BETWEEN 1 AND 256 THEN
          RAISE EXCEPTION 'unqualified native publication' USING ERRCODE='23514';
        END IF;
        PERFORM set_config('app.tenant_id',c->>'tenant_id',true);
        IF NOT public.koinon_hold_recorded_part_authority(c->>'tenant_id',c->>'owner',c->>'owner',NULL)
          OR to_jsonb(public.koinon_recorded_part_authority(c->>'tenant_id',c->>'owner',c->>'owner',NULL))
              IS DISTINCT FROM c->'authority_epoch'
          OR NOT koinon_adoption.workspace_writer(c->>'tenant_id',c->>'owner',c->>'workspace_id') THEN
          RAISE EXCEPTION 'folder owner authority changed' USING ERRCODE='23514';
        END IF;
        PERFORM set_config('app.workspace_id',p->>'native_workspace_id',true);
        SELECT public.canon_lock_recorded_part(c->>'tenant_id',p->>'native_workspace_id',p->>'native_source_id',
              (stamp->>'installation')::uuid,(stamp->>'epoch')::bigint,(stamp->>'truncations')::bigint) INTO held;
        IF held IS DISTINCT FROM true THEN RAISE EXCEPTION 'native publication changed' USING ERRCODE='23514'; END IF;
        INSERT INTO koinon_adoption.verifications(id,tenant_id,mapping_id,object_id,effective_revision,run_id,
          worker_id,job_attempt,attempt_id,remote_version,sha256,size_bytes,native_domain,native_version_id,
          storage_sha256,completeness_id,completeness_sha256,authority_sha256)
        VALUES(witness,c->>'tenant_id',c->>'mapping_id',c->>'object_id',p->>'effective_revision',c->>'run_id',
          c->>'worker_id',(c->>'job_attempt')::integer,p->>'attempt_id',p->>'remote_version',p->>'sha256',
          (p->>'size_bytes')::bigint,p->>'native_domain',p->>'native_version_id',
          c->>'storage_sha256',complete_id,complete_sha,c->>'authority_sha256');
        RETURN witness;
      END $$;
      REVOKE ALL ON FUNCTION koinon_adoption.checked_witness(jsonb,jsonb,text,text) FROM PUBLIC;

      CREATE FUNCTION koinon_adoption.finish_verification(
          t text,r text,w text,obs text,worker text,attempt integer, expected jsonb,stamp jsonb,
          complete_id text,complete_sha text,remote_sha text,remote_size bigint
      ) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog SET lock_timeout='2s' AS $$
      DECLARE c jsonb; p jsonb; witness text; adoption text;
      BEGIN
        c:=koinon_adoption.verifier_candidate(t,r,w,obs,worker,attempt);
        IF c IS NULL OR c IS DISTINCT FROM expected OR remote_sha IS NULL OR remote_sha !~ '^[a-f0-9]{64}$'
           OR remote_size IS NULL OR remote_size NOT BETWEEN 1 AND 134217728 THEN
          RAISE EXCEPTION 'folder proof changed' USING ERRCODE='23514';
        END IF;
        p:=c->'producer';
        IF c->>'action'<>'replace' AND (p->>'sha256',(p->>'size_bytes')::bigint) IS DISTINCT FROM
                (remote_sha,remote_size) THEN RAISE EXCEPTION 'source bytes changed' USING ERRCODE='23514'; END IF;
        IF c->>'action' IN ('metadata','replace') THEN
          INSERT INTO koinon_adoption.pending_verifications VALUES(w,c,stamp,complete_id,complete_sha,
                remote_sha,remote_size,clock_timestamp()+interval '30 seconds')
          ON CONFLICT(work_id) DO UPDATE SET candidate=excluded.candidate, stamp=excluded.stamp,
              completeness_id=excluded.completeness_id,completeness_sha256=excluded.completeness_sha256,
              remote_sha256=excluded.remote_sha256,remote_size=excluded.remote_size,expires_at=excluded.expires_at;
          RETURN c->>'action';
        END IF;
        witness:=koinon_adoption.checked_witness(c,stamp,complete_id,complete_sha);
        adoption:=koinon_adoption.admit(witness,w,obs,r,worker,attempt);
        INSERT INTO public.koinon_content_sync_completion_evidence(tenant_id,mapping_id,run_id,work_id,object_id,
          generation,attempt_id,published_native_version_id,published_local_revision,published_sha256,outcome,changed,
          evidence_version,processing_resolution_id,resolution_sha256,publication_adoption_id,adoption_sha256)
        VALUES(t,c->>'mapping_id',r,w,c->>'object_id',(c->>'generation')::integer,p->>'attempt_id',
          p->>'native_version_id',p->>'effective_revision',p->>'sha256','searchable_file',false,2,
          c->>'resolution_id',c->>'resolution_sha256',w,adoption)
        ON CONFLICT(tenant_id,mapping_id,run_id,work_id) DO NOTHING;
        IF NOT EXISTS(SELECT FROM public.koinon_content_sync_completion_evidence e
          WHERE (e.tenant_id,e.mapping_id,e.run_id,e.work_id,e.publication_adoption_id,e.adoption_sha256,
            e.published_local_revision,e.processing_resolution_id,e.attempt_id)=
          (t,c->>'mapping_id',r,w,w,adoption,p->>'effective_revision',c->>'resolution_id',p->>'attempt_id'))
        THEN RAISE EXCEPTION 'different completed publication' USING ERRCODE='23514'; END IF;
        UPDATE public.koinon_content_sync_work SET status='imported',error_code=NULL WHERE id=w AND attempt_id IS NULL;
        RETURN 'settled';
      END $$;
      REVOKE ALL ON FUNCTION koinon_adoption.finish_verification(text,text,text,text,text,integer,
                                                                jsonb,jsonb,text,text,text,bigint) FROM PUBLIC;

      CREATE TABLE koinon_adoption.consumptions(
        witness text PRIMARY KEY REFERENCES koinon_adoption.verifications(id),
        candidate jsonb NOT NULL, remote_sha text NOT NULL, remote_size bigint NOT NULL, expires_at timestamptz NOT NULL
      );
      REVOKE ALL ON koinon_adoption.consumptions FROM PUBLIC;
      CREATE FUNCTION koinon_adoption.require_effect() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
        SET search_path=pg_catalog AS $$
      DECLARE c jsonb:=NEW.candidate; p jsonb:=c->'producer'; revision text; adoption text;
      BEGIN
        IF clock_timestamp()>=NEW.expires_at THEN RAISE EXCEPTION 'folder proof expired' USING ERRCODE='23514'; END IF;
        PERFORM public.koinon_structure_authority(c->>'run_id',c->>'worker_id',(c->>'job_attempt')::integer);
        IF NOT koinon_adoption.workspace_writer(c->>'tenant_id',c->>'owner',c->>'workspace_id') THEN
          RAISE EXCEPTION 'folder owner authority changed' USING ERRCODE='23514';
        END IF;
        IF c->>'action'='replace' THEN
          IF NOT EXISTS(SELECT FROM koinon_adoption.replacement_predecessors link
            JOIN public.koinon_content_imports a ON a.id=link.attempt_id
            JOIN public.koinon_content_publication_baselines h ON h.attempt_id=a.id
            JOIN public.koinon_content_sync_work w ON (w.id,w.attempt_id)=(link.work_id,a.id)
            WHERE (link.verification_id,link.work_id,link.observation_id,a.tenant_id,a.mapping_id,a.object_id,
                   a.remote_version,a.sha256,a.size_bytes,link.prior_attempt_id,link.effective_revision)=
                  (NEW.witness,c->>'work_id',c->>'observation_id',c->>'tenant_id',c->>'mapping_id',c->>'object_id',
                   c->>'remote_version',NEW.remote_sha,NEW.remote_size,p->>'attempt_id',p->>'effective_revision')
              AND h.descriptor_sha256 IS NOT NULL AND h.previous_attempt_id=link.prior_attempt_id)
          THEN RAISE EXCEPTION 'replacement reservation does not match verified bytes' USING ERRCODE='23514'; END IF;
        ELSE
          SELECT o.published_local_revision,a.adoption_sha256 INTO revision,adoption
            FROM public.koinon_content_objects o JOIN koinon_adoption.publications a ON a.object_id=o.id
           WHERE (a.work_id,o.id)=(c->>'work_id',c->>'object_id');
          INSERT INTO public.koinon_content_sync_completion_evidence(tenant_id,mapping_id,run_id,work_id,object_id,
            generation,attempt_id,published_native_version_id,published_local_revision,published_sha256,outcome,changed,
            evidence_version,processing_resolution_id,resolution_sha256,publication_adoption_id,adoption_sha256)
          VALUES(c->>'tenant_id',c->>'mapping_id',c->>'run_id',c->>'work_id',c->>'object_id',
            (c->>'generation')::integer,p->>'attempt_id',p->>'native_version_id',revision,p->>'sha256',
            'searchable_file',true,2,c->>'resolution_id',c->>'resolution_sha256',c->>'work_id',adoption);
        END IF;
        RETURN NULL;
      END $$;
      REVOKE ALL ON FUNCTION koinon_adoption.require_effect() FROM PUBLIC;
      CREATE CONSTRAINT TRIGGER require_verified_folder_effect AFTER INSERT ON koinon_adoption.consumptions
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION koinon_adoption.require_effect();

      CREATE FUNCTION public.koinon_consume_folder_verification(t text,r text,w text,obs text,worker text,
          attempt integer,purpose text,remote_sha text,remote_size bigint)
        RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog SET lock_timeout='2s' AS $$
      DECLARE c jsonb; pending koinon_adoption.pending_verifications; witness text;
      BEGIN
        IF purpose NOT IN ('metadata','replace') OR purpose IS NULL THEN
          RAISE EXCEPTION 'unsupported folder effect' USING ERRCODE='23514';
        END IF;
        c:=koinon_adoption.verifier_candidate(t,r,w,obs,worker,attempt);
        SELECT * INTO pending FROM koinon_adoption.pending_verifications WHERE work_id=w FOR UPDATE;
        IF c IS NULL OR c IS DISTINCT FROM pending.candidate OR c->>'action' IS DISTINCT FROM purpose OR
           pending.expires_at IS NULL OR pending.expires_at<=clock_timestamp() OR
           (pending.remote_sha256,pending.remote_size) IS DISTINCT FROM (remote_sha,remote_size) THEN
           RAISE EXCEPTION 'fresh folder verification required' USING ERRCODE='23514';
        END IF;
        witness:=koinon_adoption.checked_witness(c,pending.stamp,pending.completeness_id,pending.completeness_sha256);
        INSERT INTO koinon_adoption.consumptions VALUES(witness,c,remote_sha,remote_size,pending.expires_at);
        DELETE FROM koinon_adoption.pending_verifications WHERE work_id=w;
        IF purpose='metadata' THEN RETURN koinon_adoption.admit(witness,w,obs,r,worker,attempt); END IF;
        RETURN witness;
      END $$;
      REVOKE ALL ON FUNCTION public.koinon_consume_folder_verification(text,text,text,text,text,integer,text,text,bigint)
        FROM PUBLIC;
    """)
