# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bind historical workbook adoption to its admitted primary and native generation.

Apply the Structured workbook adoption migration and reapply verifier grants before
starting upgraded workers. Existing document evidence remains valid. Repair forward.
"""

from alembic import op

revision = "koinon_0090_workbook_adoption"
down_revision = "koinon_0089_embedding_history"


def upgrade():
    op.execute("""
        CREATE FUNCTION koinon_adoption.current_workbook(c jsonb)
          RETURNS jsonb LANGUAGE plpgsql STRICT SECURITY INVOKER SET search_path=pg_catalog
          SET app.tenant_id='' SET app.workspace_id='' AS $$
        DECLARE p jsonb:=c->'producer'; receipt jsonb; operation text;
        BEGIN
            IF p->>'native_domain' IS DISTINCT FROM 'structured' THEN RETURN NULL; END IF;
            PERFORM set_config('app.tenant_id',c->>'tenant_id',true);
            SELECT h.acknowledgement_json::jsonb->'native_receipt', coalesce(a.content_operation_id,a.intake_item_id)
              INTO receipt,operation FROM public.koinon_content_publication_baselines h
              JOIN public.koinon_content_imports a ON (a.tenant_id,a.id)=(h.tenant_id,h.attempt_id)
              WHERE (h.tenant_id,h.mapping_id,h.object_id,h.attempt_id,h.descriptor_sha256,h.acknowledgement_sha256)=
                 (c->>'tenant_id',c->>'mapping_id',c->>'object_id',p->>'attempt_id',p->>'descriptor_sha256',
                  p->>'acknowledgement_sha256') AND h.evidence_version=1 AND h.processing_resolution_id IS NULL;
            IF receipt IS NULL OR operation !~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
               OR (receipt->'domain',receipt->'native_source_id',receipt->'native_asset_id',
                receipt->'native_workspace_id',receipt->'file_version_id',receipt->'sha256',receipt->'size_bytes',
                receipt->'source_attempt_id',receipt->'source_publication_sha256') IS DISTINCT FROM
                (p->'native_domain',p->'native_source_id',p->'native_asset_id',p->'native_workspace_id',
                 p->'native_version_id',p->'sha256',p->'size_bytes',p->'attempt_id',p->'descriptor_sha256')
            THEN RETURN NULL; END IF;
            RETURN structured_revision.adoption_manifest(c->>'tenant_id',operation::uuid,c->>'owner',
                p->>'source_id',p->>'asset_id',receipt);
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.current_workbook(jsonb) FROM PUBLIC;

        CREATE FUNCTION koinon_adoption.workbook_manifest(t text,r text,w text,obs text,worker text,attempt integer)
          RETURNS jsonb LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path=pg_catalog SET lock_timeout='2s'
          AS $$
        BEGIN
            RETURN koinon_adoption.current_workbook(koinon_adoption.verifier_candidate(t,r,w,obs,worker,attempt));
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.workbook_manifest(text,text,text,text,text,integer) FROM PUBLIC;
    """)
    op.execute("""
        CREATE OR REPLACE FUNCTION koinon_adoption.checked_witness(c jsonb, stamp jsonb, complete_id text, complete_sha text)
        RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog
        SET app.tenant_id='' SET app.workspace_id='' SET lock_timeout='2s' AS $$
      DECLARE p jsonb:=c->'producer'; witness text:=gen_random_uuid()::text; held boolean; workbook jsonb;
      BEGIN
        IF coalesce(p->>'native_domain','') NOT IN ('canon','structured') OR complete_sha IS NULL OR complete_sha !~ '^[a-f0-9]{64}$'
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
        IF p->>'native_domain'='structured' THEN
          workbook:=koinon_adoption.current_workbook(c);
          held:=workbook IS NOT NULL AND workbook->'stamp'=stamp
              AND workbook#>>'{stamp,operation_id}'=complete_id
              AND workbook#>>'{stamp,manifest_sha256}'=complete_sha;
        ELSE
          SELECT public.canon_lock_recorded_part(c->>'tenant_id',p->>'native_workspace_id',p->>'native_source_id',
              (stamp->>'installation')::uuid,(stamp->>'epoch')::bigint,(stamp->>'truncations')::bigint) INTO held;
        END IF;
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
    """)


def downgrade():
    raise RuntimeError(
        "Repair forward to preserve consumed folder verification evidence"
    )
