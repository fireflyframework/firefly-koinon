# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Separate original content production from admission under a reviewed folder policy."""

import sqlalchemy as sa
from alembic import op

revision = "koinon_0081_folder_adoption"
down_revision = "koinon_0080_source_originals"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Retained publication adoption requires PostgreSQL")
    # This partial index can be built on an active installation. The remaining
    # expansion is atomic; an interrupted build is safe to retry.
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout='5s'")
        try:
            invalid = op.get_bind().scalar(
                sa.text(
                    "SELECT NOT indisvalid FROM pg_index WHERE indexrelid="
                    "to_regclass('public.ix_content_uncommitted_mapping')"
                )
            )
            if invalid:
                op.execute(
                    "DROP INDEX CONCURRENTLY public.ix_content_uncommitted_mapping"
                )
            op.execute(
                "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_content_uncommitted_mapping "
                "ON public.koinon_content_imports(tenant_id,mapping_id) WHERE committed_at IS NULL"
            )
        finally:
            op.execute("RESET lock_timeout")
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    op.execute("""
        CREATE SCHEMA koinon_adoption;
        REVOKE ALL ON SCHEMA koinon_adoption FROM PUBLIC;

        -- Only a verifier holding the current native, retained-object and authority
        -- fences may issue this witness. No runtime login is provisioned by this migration.
        CREATE TABLE koinon_adoption.verifications (
            id varchar(64) PRIMARY KEY CHECK (length(id)>0),
            tenant_id varchar(64) NOT NULL, mapping_id varchar(64) NOT NULL, object_id varchar(64) NOT NULL,
            effective_revision varchar(128) NOT NULL,
            run_id varchar(64), worker_id varchar(128), job_attempt integer CHECK (job_attempt>0),
            CHECK (num_nonnulls(run_id,worker_id,job_attempt) IN (0,3)),
            attempt_id varchar(64) NOT NULL REFERENCES public.koinon_content_imported_versions(attempt_id),
            remote_version varchar(2048) NOT NULL, sha256 varchar(64) NOT NULL, size_bytes bigint NOT NULL,
            native_domain varchar(32) NOT NULL, native_version_id varchar(64) NOT NULL,
            storage_sha256 varchar(64) NOT NULL CHECK (storage_sha256 ~ '^[a-f0-9]{64}$'),
            completeness_id varchar(256) NOT NULL CHECK (length(completeness_id)>0),
            completeness_sha256 varchar(64) NOT NULL CHECK (completeness_sha256 ~ '^[a-f0-9]{64}$'),
            authority_sha256 varchar(64) NOT NULL CHECK (authority_sha256 ~ '^[a-f0-9]{64}$'),
            producer jsonb NOT NULL, verification_sha256 varchar(64) NOT NULL, transaction_id xid8 NOT NULL,
            FOREIGN KEY (tenant_id,mapping_id,object_id)
                REFERENCES public.koinon_content_objects(tenant_id,mapping_id,id)
        );

        CREATE INDEX verification_by_transaction ON koinon_adoption.verifications(transaction_id,tenant_id,mapping_id,object_id);

        CREATE TABLE koinon_adoption.upgrades (
            mapping_id varchar(64) PRIMARY KEY,tenant_id varchar(64) NOT NULL,transaction_id xid8 NOT NULL,
            policy_id varchar(64) NOT NULL, review jsonb NOT NULL,
            FOREIGN KEY (tenant_id,mapping_id,policy_id) REFERENCES public.koinon_content_policies(tenant_id,mapping_id,id)
        );

        CREATE TABLE koinon_adoption.publications (
            work_id varchar(64) PRIMARY KEY, tenant_id varchar(64) NOT NULL, mapping_id varchar(64) NOT NULL,
            object_id varchar(64) NOT NULL, generation integer NOT NULL, observation_id varchar(64) NOT NULL,
            run_id varchar(64) NOT NULL, resolution_id varchar(64) NOT NULL,
            policy_id varchar(64) NOT NULL, policy_revision integer NOT NULL,
            verification_id varchar(64) NOT NULL UNIQUE REFERENCES koinon_adoption.verifications(id),
            admission jsonb NOT NULL, adoption_sha256 varchar(64) NOT NULL,
            FOREIGN KEY (tenant_id,mapping_id,object_id,generation,work_id)
                REFERENCES public.koinon_content_sync_work(tenant_id,mapping_id,object_id,generation,id),
            FOREIGN KEY (tenant_id,mapping_id,object_id,work_id,observation_id)
                REFERENCES public.koinon_content_sync_observations(tenant_id,mapping_id,object_id,work_id,id),
            FOREIGN KEY (tenant_id,mapping_id,run_id) REFERENCES public.koinon_content_sync_runs(tenant_id,mapping_id,id),
            FOREIGN KEY (tenant_id,mapping_id,object_id,generation,resolution_id)
                REFERENCES public.koinon_content_file_processing_resolutions(tenant_id,mapping_id,object_id,generation,id),
            FOREIGN KEY (tenant_id,mapping_id,policy_id,policy_revision)
                REFERENCES public.koinon_content_policies(tenant_id,mapping_id,id,revision),
            UNIQUE (tenant_id,mapping_id,object_id,generation)
        );

        CREATE FUNCTION koinon_adoption.verify_reference() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE original jsonb; locator_sha text; expected text; authority jsonb; vector jsonb;
        BEGIN
            -- Structural publication acquires this serialization fence before any catalog,
            -- connection or mapping row. The paused population path uses the same order.
            PERFORM 1 FROM public.lattice_tenants WHERE id=NEW.tenant_id FOR UPDATE;
            IF NEW.run_id IS NULL THEN
                PERFORM koinon_adoption.paused_policy(NEW.tenant_id,NEW.mapping_id);
            ELSE
                authority := public.koinon_structure_authority(NEW.run_id,NEW.worker_id,NEW.job_attempt);
                IF (authority->>'tenant_id',authority->>'mapping_id') IS DISTINCT FROM (NEW.tenant_id,NEW.mapping_id) THEN
                    RAISE EXCEPTION 'retained verification is outside run authority' USING ERRCODE='23514';
                END IF;
            END IF;
            vector := public.koinon_resolve_source_publication(NEW.tenant_id,NEW.mapping_id,NEW.object_id,
                NEW.effective_revision)->'effective_vector';
            IF jsonb_typeof(vector) IS DISTINCT FROM 'array' OR jsonb_array_length(vector) NOT BETWEEN 1 AND 5000 THEN
                RAISE EXCEPTION 'retained catalog vector unavailable' USING ERRCODE='23514';
            END IF;
            PERFORM c.id FROM public.lattice_catalog c JOIN jsonb_array_elements(vector) v ON c.id=v->>'catalog_id'
                WHERE c.tenant_id=NEW.tenant_id ORDER BY c.id FOR UPDATE OF c;
            PERFORM b.id FROM public.lattice_domain_bindings b JOIN jsonb_array_elements(vector) v ON b.catalog_id=v->>'catalog_id'
                WHERE b.tenant_id=NEW.tenant_id ORDER BY b.id FOR SHARE OF b;
            PERFORM 1 FROM public.koinon_content_objects WHERE (tenant_id,mapping_id,id)=
                (NEW.tenant_id,NEW.mapping_id,NEW.object_id) FOR UPDATE;
            IF EXISTS (SELECT 1 FROM jsonb_array_elements(vector) v
                WHERE public.koinon_publication_current(NEW.attempt_id,v->>'catalog_id') IS DISTINCT FROM v) THEN
                RAISE EXCEPTION 'retained catalog vector changed' USING ERRCODE='23514';
            END IF;
            original := public.koinon_adoption_producer(NEW.tenant_id,NEW.mapping_id,NEW.object_id,
                NEW.effective_revision);
            SELECT encode(sha256(convert_to(jsonb_build_array(1,r.route,v.endpoint,v.namespace,v.key,v.version_id)::text,
                'UTF8')),'hex') INTO locator_sha FROM public.koinon_content_original_versions v
                JOIN public.koinon_content_original_reservations r USING (attempt_id) WHERE v.attempt_id=NEW.attempt_id;
            IF original->'same_source_and_destination' IS DISTINCT FROM 'true'::jsonb
               OR original->>'processor_revision' IS NULL OR original->>'format_observation' IS NULL
               OR locator_sha IS DISTINCT FROM NEW.storage_sha256 OR NEW.storage_sha256 IS NULL
               OR ROW(NEW.attempt_id,NEW.remote_version,NEW.sha256,NEW.size_bytes,NEW.native_domain,NEW.native_version_id)
                  IS DISTINCT FROM ROW(original->>'attempt_id',original->>'remote_version',original->>'sha256',
                    (original->>'size_bytes')::bigint,original->>'native_domain',original->>'native_version_id')
               OR (NEW.producer IS NOT NULL AND NEW.producer IS DISTINCT FROM original) THEN
                RAISE EXCEPTION 'retained publication verification differs from its producer' USING ERRCODE='23514';
            END IF;
            NEW.producer := original;
            expected := encode(sha256(convert_to(jsonb_build_array(1,NEW.tenant_id,NEW.mapping_id,NEW.object_id,
                original,NEW.storage_sha256,NEW.completeness_id,NEW.completeness_sha256,NEW.authority_sha256)::text,
                'UTF8')),'hex');
            IF NEW.verification_sha256 IS NOT NULL AND NEW.verification_sha256 IS DISTINCT FROM expected THEN
                RAISE EXCEPTION 'retained verification digest differs' USING ERRCODE='23514';
            END IF;
            NEW.verification_sha256 := expected;
            NEW.transaction_id := pg_current_xact_id();
            RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.verify_reference() FROM PUBLIC;
        CREATE TRIGGER verify_reference BEFORE INSERT ON koinon_adoption.verifications
            FOR EACH ROW EXECUTE FUNCTION koinon_adoption.verify_reference();
    """)
    _upgrade_contract()
    _admission()
    for relation in ("verifications", "publications", "upgrades"):
        op.execute(
            f"CREATE TRIGGER immutable_adoption BEFORE UPDATE OR DELETE OR TRUNCATE ON koinon_adoption.{relation} "
            "FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_reject_original_rewrite()"
        )


def _upgrade_contract():
    op.execute("""
        CREATE FUNCTION koinon_adoption.paused_policy(p_tenant text,p_mapping text) RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE m public.koinon_content_mappings; c public.koinon_content_connections;
            s public.koinon_content_sync_states; old_policy public.koinon_content_policies;
        BEGIN
            PERFORM 1 FROM public.lattice_tenants WHERE id=p_tenant FOR UPDATE;
            SELECT connection_id INTO m.connection_id FROM public.koinon_content_mappings
                WHERE (tenant_id,id)=(p_tenant,p_mapping);
            SELECT * INTO c FROM public.koinon_content_connections WHERE id=m.connection_id FOR UPDATE;
            SELECT * INTO m FROM public.koinon_content_mappings WHERE (tenant_id,id)=(p_tenant,p_mapping) FOR UPDATE;
            SELECT * INTO s FROM public.koinon_content_sync_states WHERE (tenant_id,mapping_id)=(p_tenant,p_mapping) FOR UPDATE;
            SELECT * INTO old_policy FROM public.koinon_content_policies WHERE id=s.accepted_policy_id FOR UPDATE;
            IF m.id IS NULL OR m.schema_version<>1 OR m.status<>'paused' OR s.mapping_id IS NULL OR s.enabled
               OR s.scheduler_claim_token IS NOT NULL OR c.status IS DISTINCT FROM 'connected' OR
               (m.tenant_id,m.owner,m.connection_id,m.provider,m.external_subject,m.external_tenant,m.issuer,m.config_fingerprint)
                 IS DISTINCT FROM (c.tenant_id,c.owner,c.id,c.provider,c.external_subject,c.external_tenant,c.issuer,c.config_fingerprint)
               OR (old_policy.tenant_id,old_policy.mapping_id,old_policy.mapping_revision,old_policy.schema_version,old_policy.accepted_by)
                 IS DISTINCT FROM (p_tenant,p_mapping,m.revision,1,m.owner) OR old_policy.accepted_at IS NULL
               OR old_policy.policy_json->>'root_kind' IS DISTINCT FROM 'folder'
               OR (m.connection_id,m.drive_id,m.root_id,m.workspace_id,m.project_id,m.parent_id) IS DISTINCT FROM
                  (old_policy.policy_json#>>'{request,connection_id}',old_policy.policy_json#>>'{request,drive_id}',
                   old_policy.policy_json#>>'{request,root_id}',old_policy.policy_json#>>'{request,destination,workspace_id}',
                   old_policy.policy_json#>>'{request,destination,project_id}',old_policy.policy_json#>>'{request,destination,parent_id}')
               OR EXISTS (SELECT 1 FROM public.koinon_content_sync_runs WHERE (tenant_id,mapping_id)=(p_tenant,p_mapping)
                    AND status IN ('queued','running','reconciling'))
               OR EXISTS (SELECT 1 FROM public.koinon_content_imports WHERE (tenant_id,mapping_id)=(p_tenant,p_mapping)
                    AND committed_at IS NULL) THEN
                RAISE EXCEPTION 'folder upgrade requires a paused and quiescent accepted folder' USING ERRCODE='23514';
            END IF;
            RETURN jsonb_build_object('owner',m.owner,'mapping_revision',m.revision,'state_revision',s.revision,
                'policy_id',old_policy.id,'policy_revision',old_policy.revision,'policy_sha256',old_policy.policy_sha256,
                'connection_id',c.id,'connection_revision',c.revision,'drive_id',m.drive_id,'root_id',m.root_id,
                'workspace_id',m.workspace_id,'project_id',m.project_id,'parent_id',m.parent_id);
        END $$;

        CREATE FUNCTION koinon_adoption.population(p_tenant text,p_owner text,p_mapping text,p_request jsonb,p_limit integer)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE baseline jsonb; entry public.koinon_content_objects; checked koinon_adoption.verifications;
            route jsonb; inspected integer:=0; retained integer:=0; chain text:=repeat('0',64);
            witness_count integer; witness_id text; locked_limit integer;
        BEGIN
            baseline:=koinon_adoption.paused_policy(p_tenant,p_mapping);
            SELECT scan_max_items INTO locked_limit FROM public.koinon_content_sync_states WHERE mapping_id=p_mapping;
            IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND least(coalesce(locked_limit,1000000),1000000)
               OR baseline->>'owner' IS DISTINCT FROM p_owner OR p_request->>'source_kind' IS DISTINCT FROM 'folder' OR
               (baseline->>'connection_id',baseline->>'drive_id',baseline->>'root_id',baseline->>'workspace_id',
                baseline->>'project_id',baseline->>'parent_id') IS DISTINCT FROM
               (p_request->>'connection_id',p_request->>'drive_id',p_request->>'root_id',p_request#>>'{destination,workspace_id}',
                p_request#>>'{destination,project_id}',p_request#>>'{destination,parent_id}') THEN
                RAISE EXCEPTION 'folder upgrade source, destination or review bound changed' USING ERRCODE='23514';
            END IF;
            -- Lock and bound all existing objects, even if their publication status can change.
            -- Inserts require a conflicting parent-key lock on the mapping we already hold.
            FOR entry IN SELECT * FROM public.koinon_content_objects WHERE (tenant_id,mapping_id)=(p_tenant,p_mapping)
                    ORDER BY id LIMIT p_limit+1 FOR UPDATE LOOP
                inspected:=inspected+1;
                IF inspected>p_limit THEN RAISE EXCEPTION 'folder population exceeds review limit' USING ERRCODE='23514'; END IF;
                IF NOT ((entry.remote_kind IS DISTINCT FROM 'folder' AND
                    (entry.published_native_version_id IS NOT NULL OR entry.published_local_revision IS NOT NULL))
                    OR EXISTS (SELECT 1 FROM public.koinon_content_imports a JOIN public.koinon_content_imported_versions v
                        ON v.attempt_id=a.id AND v.tenant_id=a.tenant_id WHERE (a.tenant_id,a.object_id)=(p_tenant,entry.id))) THEN
                    CONTINUE;
                END IF;
                SELECT count(DISTINCT verification_sha256),min(id) INTO witness_count,witness_id
                    FROM koinon_adoption.verifications WHERE (transaction_id,tenant_id,mapping_id,object_id)=
                    (pg_current_xact_id(),p_tenant,p_mapping,entry.id) AND run_id IS NULL;
                SELECT * INTO checked FROM koinon_adoption.verifications WHERE id=witness_id;
                SELECT value INTO route FROM jsonb_array_elements(p_request#>'{processing_policy,routes}')
                    WHERE right(lower(entry.remote_name),length(value->>'format'))=value->>'format'
                    ORDER BY length(value->>'format') DESC LIMIT 1;
                IF witness_count<>1 OR entry.remote_kind IS DISTINCT FROM 'file'
                   OR jsonb_typeof(entry.remote_ancestry_json::jsonb) IS DISTINCT FROM 'array'
                   OR (entry.remote_ancestry_json::jsonb ? (baseline->>'root_id')) IS DISTINCT FROM true
                   OR entry.published_local_revision IS DISTINCT FROM checked.effective_revision
                   OR entry.remote_version IS DISTINCT FROM checked.remote_version
                   OR checked.producer IS DISTINCT FROM public.koinon_adoption_producer(p_tenant,p_mapping,entry.id,
                       entry.published_local_revision)
                   OR coalesce(p_request->'excluded_ids','[]'::jsonb) ? entry.item_id
                   OR EXISTS (SELECT 1 FROM jsonb_array_elements_text(coalesce(p_request->'excluded_ids','[]'::jsonb)) excluded
                       WHERE entry.remote_ancestry_json::jsonb ? excluded)
                   OR route IS NULL OR (route->>'processor_revision',route->>'mode') IS DISTINCT FROM
                       (checked.producer->>'processor_revision',CASE checked.native_domain WHEN 'canon' THEN 'document'
                        WHEN 'structured' THEN 'dataset' END)
                   OR checked.producer#>>'{format_observation,mime_type}' LIKE 'application/vnd.google-apps.%'
                   OR right(lower(checked.producer#>>'{format_observation,name}'),length(route->>'format'))
                       IS DISTINCT FROM route->>'format' THEN
                    RAISE EXCEPTION 'retained population is incomplete or incompatible' USING ERRCODE='23514';
                END IF;
                retained:=retained+1;
                chain:=encode(sha256(convert_to(jsonb_build_array(chain,entry.id,entry.generation,checked.verification_sha256,
                    route)::text,'UTF8')),'hex');
            END LOOP;
            RETURN jsonb_build_object('version',1,'baseline',baseline,'retained_count',retained,'retained_sha256',chain);
        END $$;

        CREATE FUNCTION koinon_adoption.authorize_upgrade(p_tenant text,p_owner text,p_mapping text,p_policy text,p_limit integer)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE proposal public.koinon_content_policies; reviewed jsonb;
        BEGIN
            PERFORM koinon_adoption.paused_policy(p_tenant,p_mapping);
            SELECT * INTO proposal FROM public.koinon_content_policies WHERE id=p_policy FOR UPDATE;
            IF (proposal.tenant_id,proposal.owner,proposal.mapping_id,proposal.schema_version,proposal.api_version)
                    IS DISTINCT FROM (p_tenant,p_owner,p_mapping,2,2::smallint)
               OR proposal.accepted_at IS NOT NULL OR proposal.review_expires_at<=clock_timestamp()
               OR proposal.policy_json::jsonb->'preview_complete' IS DISTINCT FROM 'true'::jsonb
               OR proposal.policy_json::jsonb->'preview_collisions' IS DISTINCT FROM '0'::jsonb
               OR proposal.policy_json->>'root_kind' IS DISTINCT FROM 'folder'
               OR EXISTS (SELECT 1 FROM public.koinon_content_policies WHERE (tenant_id,mapping_id)=(p_tenant,p_mapping)
                    AND revision>proposal.revision) THEN
                RAISE EXCEPTION 'folder upgrade proposal is not current' USING ERRCODE='23514';
            END IF;
            reviewed:=koinon_adoption.population(p_tenant,p_owner,p_mapping,proposal.policy_json::jsonb->'request',p_limit);
            IF reviewed IS DISTINCT FROM proposal.policy_json::jsonb->'adoption_review'
               OR (reviewed#>>'{baseline,policy_revision}')::integer>=proposal.revision
               OR proposal.mapping_revision<>proposal.revision THEN
                RAISE EXCEPTION 'folder upgrade review changed' USING ERRCODE='23514';
            END IF;
            INSERT INTO koinon_adoption.upgrades VALUES(p_mapping,p_tenant,pg_current_xact_id(),p_policy,reviewed);
        END $$;

        CREATE OR REPLACE FUNCTION public.koinon_guard_folder_mapping() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE expected public.koinon_content_policies;
        BEGIN
            IF TG_OP='UPDATE' AND NEW.schema_version<>OLD.schema_version THEN
                SELECT p.* INTO expected FROM koinon_adoption.upgrades u JOIN public.koinon_content_policies p ON p.id=u.policy_id
                    WHERE (u.tenant_id,u.mapping_id,u.transaction_id)=(OLD.tenant_id,OLD.id,pg_current_xact_id());
                IF OLD.schema_version<>1 OR NEW.schema_version<>2 OR expected.id IS NULL OR
                    (NEW.tenant_id,NEW.id,NEW.owner,NEW.connection_id,NEW.drive_id,NEW.root_id,NEW.workspace_id,NEW.project_id,
                     NEW.parent_id,NEW.status,NEW.revision,NEW.request_json::jsonb)
                    IS DISTINCT FROM (OLD.tenant_id,OLD.id,OLD.owner,OLD.connection_id,OLD.drive_id,OLD.root_id,OLD.workspace_id,
                     OLD.project_id,OLD.parent_id,'paused'::text,expected.revision,expected.policy_json::jsonb->'request') THEN
                    RAISE EXCEPTION 'mapping schema transition requires a qualified upgrade contract' USING ERRCODE='23514';
                END IF;
            END IF;
            IF TG_OP='UPDATE' AND OLD.schema_version=2 AND EXISTS (
                SELECT 1 FROM koinon_adoption.upgrades WHERE (tenant_id,mapping_id,transaction_id)=
                    (OLD.tenant_id,OLD.id,pg_current_xact_id())) THEN
                RAISE EXCEPTION 'post-upgrade mapping changes require a separate transaction' USING ERRCODE='23514';
            END IF;
            IF NEW.schema_version=1 THEN
                IF coalesce(NEW.request_json::jsonb->'schema_version','1'::jsonb)<>'1'::jsonb THEN
                    RAISE EXCEPTION 'folder mapping schema mismatch' USING ERRCODE='23514';
                END IF;
            ELSIF NEW.request_json::jsonb->'schema_version' IS DISTINCT FROM '2'::jsonb
                OR NEW.request_json::jsonb->>'source_kind' IS DISTINCT FROM 'folder'
                OR NEW.request_json::jsonb ?| ARRAY['mode','formats'] THEN
                RAISE EXCEPTION 'schema2 mapping requires a folder request' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;

        CREATE FUNCTION koinon_adoption.keep_upgrade_paused() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            IF EXISTS (SELECT 1 FROM koinon_adoption.upgrades WHERE (tenant_id,mapping_id,transaction_id)=
                (OLD.tenant_id,OLD.mapping_id,pg_current_xact_id()) AND (TG_OP='DELETE' OR
                 NEW.accepted_policy_id IS DISTINCT FROM policy_id OR NEW.enabled OR NEW.cursor_ciphertext IS NOT NULL
                 OR NEW.next_run_at IS NOT NULL OR NEW.last_complete_check_run_id IS NOT NULL
                 OR NEW.last_successful_sync_run_id IS NOT NULL OR NEW.scheduler_claim_token IS NOT NULL)) THEN
                RAISE EXCEPTION 'post-upgrade sync activation requires a separate transaction' USING ERRCODE='23514';
            END IF;
            IF TG_OP='DELETE' THEN RETURN OLD; END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER keep_upgrade_paused BEFORE UPDATE OR DELETE ON public.koinon_content_sync_states
            FOR EACH ROW EXECUTE FUNCTION koinon_adoption.keep_upgrade_paused();
        CREATE FUNCTION koinon_adoption.settled_upgrade() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM public.koinon_content_mappings m
                JOIN public.koinon_content_sync_states s ON (s.tenant_id,s.mapping_id)=(m.tenant_id,m.id)
                JOIN public.koinon_content_policies p ON (p.tenant_id,p.mapping_id,p.id)=(m.tenant_id,m.id,s.accepted_policy_id)
                WHERE (m.tenant_id,m.id,p.id,m.revision,m.schema_version,m.status)=(NEW.tenant_id,NEW.mapping_id,NEW.policy_id,
                    p.revision,2,'paused') AND p.accepted_by=m.owner AND p.accepted_at IS NOT NULL AND NOT s.enabled
                    AND s.cursor_ciphertext IS NULL AND s.next_run_at IS NULL AND s.last_complete_check_run_id IS NULL
                    AND s.last_successful_sync_run_id IS NULL AND s.scheduler_claim_token IS NULL
                    AND m.request_json::jsonb=p.policy_json::jsonb->'request') THEN
                RAISE EXCEPTION 'folder upgrade must atomically accept the reviewed paused policy' USING ERRCODE='23514';
            END IF;
            RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER settled_upgrade AFTER INSERT ON koinon_adoption.upgrades
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION koinon_adoption.settled_upgrade();
        REVOKE ALL ON ALL FUNCTIONS IN SCHEMA koinon_adoption FROM PUBLIC;
    """)


def _admission():
    op.execute("""
        CREATE FUNCTION koinon_adoption.admit(p_verification text,p_work text,p_observation text,
            p_run text,p_worker text,p_attempt integer) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE witness koinon_adoption.verifications; w public.koinon_content_sync_work;
            r public.koinon_content_file_processing_resolutions; obs public.koinon_content_sync_observations;
            o public.koinon_content_objects; authority jsonb; item jsonb; original jsonb; binding jsonb;
            hash text; prior koinon_adoption.publications;
        BEGIN
            authority := public.koinon_structure_authority(p_run,p_worker,p_attempt);
            SELECT * INTO witness FROM koinon_adoption.verifications WHERE id=p_verification;
            IF witness.transaction_id IS DISTINCT FROM pg_current_xact_id() OR witness.id IS NULL OR
                (p_run,p_worker,p_attempt) IS DISTINCT FROM (witness.run_id,witness.worker_id,witness.job_attempt) OR
                (authority->>'tenant_id',authority->>'mapping_id') IS DISTINCT FROM
                (witness.tenant_id,witness.mapping_id) THEN
                RAISE EXCEPTION 'adoption needs a current fenced verification' USING ERRCODE='23514';
            END IF;
            SELECT * INTO o FROM public.koinon_content_objects WHERE (tenant_id,mapping_id,id)=
                (witness.tenant_id,witness.mapping_id,witness.object_id) FOR UPDATE;
            SELECT * INTO w FROM public.koinon_content_sync_work WHERE id=p_work FOR UPDATE;
            SELECT * INTO r FROM public.koinon_content_file_processing_resolutions WHERE id=w.processing_resolution_id;
            SELECT * INTO obs FROM public.koinon_content_sync_observations WHERE id=p_observation;
            original := public.koinon_adoption_producer(o.tenant_id,o.mapping_id,o.id,o.published_local_revision);
            item := obs.event_json::jsonb->'item';
            IF w.id IS NULL OR r.id IS NULL OR obs.id IS NULL OR w.attempt_id IS NOT NULL OR
                original IS DISTINCT FROM witness.producer OR w.status NOT IN ('admitted','processing','imported') OR
                (w.tenant_id,w.mapping_id,w.object_id,w.generation,w.remote_version) IS DISTINCT FROM
                    (o.tenant_id,o.mapping_id,o.id,o.generation,o.remote_version) OR
                (r.tenant_id,r.mapping_id,r.object_id,r.generation,r.remote_version,r.policy_id,r.policy_revision) IS DISTINCT FROM
                    (o.tenant_id,o.mapping_id,o.id,o.generation,witness.remote_version,authority->>'policy_id',
                     (authority->>'policy_revision')::integer) OR
                (obs.work_id,obs.run_id,obs.generation,obs.remote_version) IS DISTINCT FROM
                    (w.id,p_run,w.generation,w.remote_version) OR
                (item->>'kind',item->>'item_id',item->>'version') IS DISTINCT FROM ('file'::text,o.item_id,o.remote_version) OR
                o.remote_version IS DISTINCT FROM witness.remote_version OR o.generation <= (original->>'generation')::integer OR
                (r.processing_revision,r.resolved_mode) IS DISTINCT FROM (original->>'processor_revision',
                    CASE original->>'native_domain' WHEN 'canon' THEN 'document' WHEN 'structured' THEN 'dataset' END) OR
                r.export_mime IS NOT NULL OR original#>>'{format_observation,mime_type}' LIKE 'application/vnd.google-apps.%' OR
                right(lower(original#>>'{format_observation,name}'),length(r.resolved_format)) IS DISTINCT FROM r.resolved_format OR
                right(lower(item->>'name'),length(r.resolved_format)) IS DISTINCT FROM r.resolved_format OR
                EXISTS (SELECT 1 FROM public.koinon_content_imports a WHERE (a.tenant_id,a.object_id,a.generation)=
                    (w.tenant_id,w.object_id,w.generation)) OR
                EXISTS (SELECT 1 FROM public.koinon_content_sync_observations later WHERE later.work_id=w.id
                    AND later.run_id=p_run AND (later.page_sequence,later.item_sequence)>(obs.page_sequence,obs.item_sequence)) THEN
                RAISE EXCEPTION 'retained publication does not match the admitted work' USING ERRCODE='23514';
            END IF;
            IF NOT EXISTS (SELECT 1 FROM public.koinon_content_mappings m
                WHERE (m.tenant_id,m.id,m.schema_version)=(o.tenant_id,o.mapping_id,2)
                AND (item#>>'{scope,drive_id}',item#>>'{scope,account,provider}',item#>>'{scope,account,subject}',
                     item#>>'{scope,account,tenant_id}') IS NOT DISTINCT FROM
                    (m.drive_id,m.provider,m.external_subject,m.external_tenant)
                AND jsonb_typeof(obs.event_json::jsonb->'ancestry')='array'
                AND (obs.event_json::jsonb->'ancestry') ? m.root_id
                AND item->>'mime_type'=original#>>'{format_observation,mime_type}'
                AND NOT coalesce(m.request_json::jsonb->'excluded_ids','[]'::jsonb) ? o.item_id
                AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements_text(m.request_json::jsonb->'excluded_ids') x
                    WHERE (obs.event_json::jsonb->'ancestry') ? x)) THEN
                RAISE EXCEPTION 'retained observation is outside accepted folder scope' USING ERRCODE='23514';
            END IF;
            SELECT * INTO prior FROM koinon_adoption.publications WHERE work_id=w.id;
            binding := jsonb_build_object('version',1,'tenant_id',w.tenant_id,'mapping_id',w.mapping_id,'object_id',w.object_id,
                'work_id',w.id,'generation',w.generation,'observation_id',coalesce(prior.observation_id,obs.id),
                'run_id',coalesce(prior.run_id,p_run),'policy_id',r.policy_id,
                'policy_revision',r.policy_revision,'resolution_id',r.id,'resolution_sha256',r.resolution_sha256,
                'verification_sha256',witness.verification_sha256,'authority_sha256',authority->>'authority_sha256');
            hash := encode(sha256(convert_to(binding::text,'UTF8')),'hex');
            INSERT INTO koinon_adoption.publications VALUES (w.id,w.tenant_id,w.mapping_id,w.object_id,w.generation,obs.id,
                p_run,r.id,r.policy_id,r.policy_revision,witness.id,binding,hash) ON CONFLICT (work_id) DO NOTHING;
            SELECT * INTO STRICT prior FROM koinon_adoption.publications WHERE work_id=w.id;
            IF prior.admission IS DISTINCT FROM binding THEN
                RAISE EXCEPTION 'different retained evidence for the same work' USING ERRCODE='23514';
            END IF;
            RETURN prior.adoption_sha256;
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.admit(text,text,text,text,text,integer) FROM PUBLIC;

        CREATE FUNCTION koinon_adoption.exclude_producer() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            -- Imports already hold the mapping and object under the legacy producer guard.
            -- Work updates own the target work row, which admission also locks.
            IF EXISTS (SELECT 1 FROM koinon_adoption.publications WHERE (tenant_id,mapping_id,object_id,generation)=
                        (NEW.tenant_id,NEW.mapping_id,NEW.object_id,NEW.generation)) THEN
                RAISE EXCEPTION 'an adopted generation cannot acquire a producer' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.exclude_producer() FROM PUBLIC;
        CREATE TRIGGER guard_retained_producer BEFORE INSERT ON public.koinon_content_imports
            FOR EACH ROW WHEN (NEW.processing_resolution_id IS NOT NULL)
            EXECUTE FUNCTION koinon_adoption.exclude_producer();
        CREATE TRIGGER guard_retained_work_attempt BEFORE UPDATE OF attempt_id ON public.koinon_content_sync_work
            FOR EACH ROW WHEN (NEW.processing_resolution_id IS NOT NULL AND NEW.attempt_id IS NOT NULL
                AND OLD.attempt_id IS DISTINCT FROM NEW.attempt_id)
            EXECUTE FUNCTION koinon_adoption.exclude_producer();
    """)


def downgrade():
    raise RuntimeError(
        "Disable folder adoption in the app and repair forward; preserve original and adoption evidence"
    )
