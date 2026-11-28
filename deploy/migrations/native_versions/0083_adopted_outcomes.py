# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Carry the retained producer and its separately verified folder admission into later effects.

The nullable columns preserve every historical receipt. Disable adopted-file execution and
repair forward if a deployment is interrupted. Never rewrite provenance or remove receipts.
"""

import sqlalchemy as sa
from alembic import op

revision = "koinon_0083_adopted_outcomes"
down_revision = "koinon_0081_folder_adoption"


def _amend(signature, replacements):
    """Upgrade only the expected fragments of the installed predecessor's guard."""
    original = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef(to_regprocedure(:signature))"),
        {"signature": signature},
    )
    if original is None:
        raise RuntimeError(f"Missing predecessor function {signature}")
    for before, after in replacements:
        if original.count(before) != 1:
            raise RuntimeError(
                f"Unexpected predecessor definition for {signature}: {before}"
            )
        original = original.replace(before, after, 1)
    op.get_bind().exec_driver_sql(original, execution_options={"no_parameters": True})


def upgrade():
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout='5s'")
        try:
            invalid = op.get_bind().scalar(
                sa.text(
                    "SELECT NOT indisvalid FROM pg_index WHERE indexrelid=to_regclass('public.ix_content_observation_latest_work')"
                )
            )
            if invalid:
                op.execute(
                    "DROP INDEX CONCURRENTLY public.ix_content_observation_latest_work"
                )
            op.execute(
                "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_content_observation_latest_work "
                "ON public.koinon_content_sync_observations(work_id,run_id,page_sequence DESC,item_sequence DESC)"
            )
        finally:
            op.execute("RESET lock_timeout")
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    op.execute("""
        ALTER TABLE public.koinon_content_sync_completion_evidence
          ADD COLUMN IF NOT EXISTS publication_adoption_id varchar(64),
          ADD COLUMN IF NOT EXISTS adoption_sha256 varchar(64),
          DROP CONSTRAINT IF EXISTS ck_content_completion_adoption,
          ADD CONSTRAINT fk_completion_adopted_work FOREIGN KEY(publication_adoption_id)
              REFERENCES koinon_adoption.publications(work_id) NOT VALID,
          ADD CONSTRAINT ck_content_completion_adoption CHECK (
            (publication_adoption_id IS NULL AND adoption_sha256 IS NULL) OR
            (publication_adoption_id IS NOT NULL AND adoption_sha256 IS NOT NULL
              AND publication_adoption_id=work_id AND evidence_version=2 AND outcome='searchable_file'
              AND adoption_sha256 ~ '^[0-9a-f]{64}$')) NOT VALID;
        -- A committed adoption identifies a retained producer. A separate verifier
        -- receipt identifies which observation that transaction qualified for an effect.
        CREATE TABLE koinon_adoption.effect_checks (
          verification_id varchar(64) NOT NULL REFERENCES koinon_adoption.verifications(id),
          observation_id varchar(64) NOT NULL REFERENCES public.koinon_content_sync_observations(id),
          work_id varchar(64) NOT NULL REFERENCES koinon_adoption.publications(work_id),
          PRIMARY KEY(verification_id, observation_id)
        );
        CREATE TRIGGER immutable_adoption BEFORE UPDATE OR DELETE OR TRUNCATE ON koinon_adoption.effect_checks
          FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_reject_original_rewrite();
        -- An adopted rename may alter only the effective vector, its revision and
        -- its structural proof. The same original bytes and native receipt remain required.
        CREATE FUNCTION koinon_adoption.same_publication(a koinon_adoption.publications, v koinon_adoption.verifications)
          RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
          SELECT (prior.tenant_id,prior.mapping_id,prior.object_id,prior.attempt_id,prior.remote_version,
                    prior.sha256,prior.size_bytes,prior.native_domain,prior.native_version_id,prior.storage_sha256,
                    prior.completeness_id,prior.completeness_sha256,prior.authority_sha256)
                =(v.tenant_id,v.mapping_id,v.object_id,v.attempt_id,v.remote_version,v.sha256,v.size_bytes,
                    v.native_domain,v.native_version_id,v.storage_sha256,v.completeness_id,v.completeness_sha256,v.authority_sha256)
             AND prior.producer-ARRAY['effective_revision','effective_vector_sha256','structure_publication_id']
                 =v.producer-ARRAY['effective_revision','effective_vector_sha256','structure_publication_id']
             AND (v.producer=prior.producer OR EXISTS (
                 SELECT FROM public.koinon_content_structure_publications sp
                 WHERE sp.id=v.producer->>'structure_publication_id' AND sp.content_attempt_id=prior.attempt_id
                   AND sp.work_id=a.work_id AND sp.payload_json#>>'{adoption,adoption_sha256}'=a.adoption_sha256
                   AND 'spv1:'||sp.proof_sha256=v.effective_revision AND public.koinon_structure_completed(sp)))
          FROM koinon_adoption.verifications prior WHERE prior.id=a.verification_id
          $$;
        REVOKE ALL ON FUNCTION koinon_adoption.same_publication(koinon_adoption.publications,koinon_adoption.verifications) FROM PUBLIC;
    """)
    _amend(
        "koinon_adoption.admit(text,text,text,text,text,integer)",
        (
            (
                "binding := jsonb_build_object",
                """
            IF prior.work_id IS NOT NULL AND koinon_adoption.same_publication(prior,witness) IS DISTINCT FROM true THEN
                RAISE EXCEPTION 'different retained evidence for the same work' USING ERRCODE='23514';
            END IF;
            binding := jsonb_build_object""",
            ),
            (
                "'verification_sha256',witness.verification_sha256",
                "'verification_sha256',coalesce(prior.admission->>'verification_sha256',witness.verification_sha256)",
            ),
            (
                "RETURN prior.adoption_sha256;",
                """
            INSERT INTO koinon_adoption.effect_checks VALUES (witness.id,obs.id,w.id)
              ON CONFLICT (verification_id,observation_id) DO NOTHING;
            RETURN prior.adoption_sha256;""",
            ),
        ),
    )
    op.execute("""
        CREATE FUNCTION koinon_adoption.current_effect(p_work text,p_run text,p_observation text,p_revision text)
          RETURNS jsonb LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$
          SELECT jsonb_build_object('work_id',a.work_id,'admitted_generation',a.generation,'resolution_id',a.resolution_id,
                    'policy_id',a.policy_id,'policy_revision',a.policy_revision,'resolution_sha256',a.admission->>'resolution_sha256',
                    'producer_generation',v.producer->'generation','producer_policy_id',v.producer->>'policy_id',
                    'producer_mapping_revision',v.producer->'mapping_revision',
                    'adoption_sha256',a.adoption_sha256,'producer_attempt_id',v.attempt_id,
                    'producer_acknowledgement_sha256',v.producer->>'acknowledgement_sha256',
                    'source_id',v.producer->>'source_id','asset_id',v.producer->>'asset_id',
                    'native_version_id',v.native_version_id,'remote_version',v.remote_version,'sha256',v.sha256)
            FROM koinon_adoption.publications a JOIN koinon_adoption.verifications v ON
               (v.transaction_id,v.tenant_id,v.mapping_id,v.object_id,v.run_id)=
               (pg_current_xact_id(),a.tenant_id,a.mapping_id,a.object_id,p_run)
            JOIN koinon_adoption.effect_checks ck ON (ck.verification_id,ck.work_id,ck.observation_id)=(v.id,a.work_id,p_observation)
            JOIN public.koinon_content_sync_work w ON w.id=a.work_id AND w.attempt_id IS NULL
                AND w.status IN ('admitted','processing','imported')
            JOIN public.koinon_content_objects o ON (o.tenant_id,o.mapping_id,o.id,o.generation,o.remote_version)=
                        (a.tenant_id,a.mapping_id,a.object_id,a.generation,v.remote_version)
            WHERE a.work_id=p_work AND o.published_local_revision=p_revision
              AND (v.effective_revision=p_revision OR EXISTS (
                SELECT FROM public.koinon_content_structure_publications sp
                 WHERE sp.tenant_id=a.tenant_id AND sp.mapping_id=a.mapping_id AND sp.object_id=a.object_id
                   AND sp.proof_sha256=substring(p_revision FROM 6) AND p_revision LIKE 'spv1:%'
                   AND sp.work_id=p_work AND sp.observation_id=p_observation AND sp.transaction_id=pg_current_xact_id()
                   AND sp.payload_json#>>'{adoption,adoption_sha256}'=a.adoption_sha256
                   AND sp.payload_json->>'previous_effective_revision'=v.effective_revision
                   AND public.koinon_structure_completed(sp)))
              AND public.koinon_structure_authority(p_run,v.worker_id,v.job_attempt)->>'policy_id'=a.policy_id
            LIMIT 1
          $$;
        REVOKE ALL ON FUNCTION koinon_adoption.current_effect(text,text,text,text) FROM PUBLIC;
        CREATE FUNCTION koinon_adoption.validate_completion() RETURNS trigger
          LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE observed public.koinon_content_sync_observations; obj public.koinon_content_objects;
           effect jsonb; structural boolean;
        BEGIN
          SELECT * INTO obj FROM public.koinon_content_objects WHERE id=NEW.object_id;
          SELECT * INTO observed FROM public.koinon_content_sync_observations
            WHERE work_id=NEW.work_id AND run_id=NEW.run_id ORDER BY page_sequence DESC,item_sequence DESC LIMIT 1;
          effect := koinon_adoption.current_effect(NEW.work_id,NEW.run_id,observed.id,NEW.published_local_revision);
          SELECT EXISTS(SELECT FROM public.koinon_content_structure_publications sp
                WHERE sp.work_id=NEW.work_id AND sp.observation_id=observed.id
                  AND sp.payload_json#>>'{adoption,adoption_sha256}'=NEW.adoption_sha256
                  AND sp.payload_json#>>'{authority,run_id}'=NEW.run_id
                  AND NEW.published_local_revision LIKE 'spv1:%' AND sp.proof_sha256=substring(NEW.published_local_revision FROM 6)
                  AND public.koinon_structure_completed(sp))
            INTO structural;
          IF effect IS NULL OR (NEW.tenant_id,NEW.mapping_id,NEW.generation) IS DISTINCT FROM
                  (obj.tenant_id,obj.mapping_id,obj.generation)
            OR (NEW.outcome,NEW.publication_adoption_id,NEW.adoption_sha256,NEW.attempt_id,NEW.processing_resolution_id,
                NEW.published_native_version_id,NEW.published_sha256,NEW.changed) IS DISTINCT FROM
               ('searchable_file'::text,NEW.work_id,effect->>'adoption_sha256',effect->>'producer_attempt_id',
                effect->>'resolution_id',effect->>'native_version_id',effect->>'sha256',structural)
            OR (obj.remote_name,obj.remote_parent_id,obj.remote_ancestry_json::jsonb) IS DISTINCT FROM
               (observed.event_json#>>'{item,name}',observed.event_json#>>'{item,parents,0}',observed.event_json::jsonb->'ancestry')
            OR NOT EXISTS (SELECT FROM public.koinon_content_mappings m
                 JOIN public.lattice_catalog source ON source.id=effect->>'source_id'
                 JOIN public.lattice_catalog asset ON asset.id=effect->>'asset_id'
                 WHERE m.id=obj.mapping_id AND m.tenant_id=obj.tenant_id
                   AND (source.tenant_id,asset.tenant_id,asset.parent_id,asset.name,source.name)=
                       (obj.tenant_id,obj.tenant_id,source.id,normalize(obj.remote_name,NFC),normalize(obj.remote_name,NFC))
                   AND source.parent_id=CASE WHEN m.request_json->>'hierarchy'='flatten' OR obj.remote_parent_id=m.root_id
                        THEN m.parent_id ELSE (SELECT local_folder_id FROM public.koinon_content_folder_bindings f
                          WHERE (f.tenant_id,f.mapping_id,f.remote_folder_id)=(m.tenant_id,m.id,obj.remote_parent_id)) END)
            OR obj.state IS DISTINCT FROM 'imported' OR obj.published_native_version_id IS DISTINCT FROM NEW.published_native_version_id
            OR obj.published_sha256 IS DISTINCT FROM NEW.published_sha256 THEN
            RAISE EXCEPTION 'adopted completion requires fresh exact publication and placement' USING ERRCODE='23514';
          END IF;
          RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.validate_completion() FROM PUBLIC;
        CREATE TRIGGER guard_adopted_completion BEFORE INSERT ON public.koinon_content_sync_completion_evidence
          FOR EACH ROW WHEN (NEW.publication_adoption_id IS NOT NULL) EXECUTE FUNCTION koinon_adoption.validate_completion();
    """)
    _amend(
        "public.koinon_guard_processing_completion()",
        (
            (
                "IF NEW.outcome='searchable_file' OR",
                "IF NEW.publication_adoption_id IS NOT NULL THEN RETURN NEW; END IF;\n  IF NEW.outcome='searchable_file' OR",
            ),
        ),
    )
    from koinon.integrations.content_sources.structure_publication_guards import (
        adopted_folder_structure_statement,
    )

    op.execute(adopted_folder_structure_statement())
    _replacement()


def _replacement():
    op.execute("""
        -- Capture the real producer at reservation, before a later native operation
        -- can replace it. The deferred FK joins the attempt inserted by the same statement.
        CREATE TABLE koinon_adoption.replacement_predecessors (
          attempt_id varchar(64) PRIMARY KEY REFERENCES public.koinon_content_imports(id) DEFERRABLE INITIALLY DEFERRED,
          prior_attempt_id varchar(64) NOT NULL REFERENCES public.koinon_content_imported_versions(attempt_id),
          structure_id varchar(64) REFERENCES public.koinon_content_structure_publications(id),
          adoption_id varchar(64) NOT NULL REFERENCES koinon_adoption.publications(work_id),
          adoption_sha256 varchar(64) NOT NULL,
          effective_revision varchar(128) NOT NULL,
          verification_id varchar(64) NOT NULL REFERENCES koinon_adoption.verifications(id),
          work_id varchar(64) NOT NULL REFERENCES public.koinon_content_sync_work(id),
          observation_id varchar(64) NOT NULL REFERENCES public.koinon_content_sync_observations(id)
        );
        CREATE TRIGGER immutable_adoption BEFORE UPDATE OR DELETE OR TRUNCATE ON koinon_adoption.replacement_predecessors
          FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_reject_original_rewrite();
        CREATE FUNCTION koinon_adoption.capture_predecessor(p public.koinon_content_imports) RETURNS boolean
          LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
          IF p.content_operation_id IS NULL OR p.intake_item_id IS NOT NULL THEN RETURN false; END IF;
          INSERT INTO koinon_adoption.replacement_predecessors
          SELECT p.id,v.attempt_id,v.producer->>'structure_publication_id',a.work_id,a.adoption_sha256,v.effective_revision,
                 v.id,w.id,observed.id
          FROM public.koinon_content_objects o
           JOIN public.koinon_content_sync_work w
             ON (w.tenant_id,w.mapping_id,w.object_id,w.generation,w.remote_version,w.processing_resolution_id)=
                (o.tenant_id,o.mapping_id,o.id,o.generation,o.remote_version,p.processing_resolution_id)
           JOIN public.koinon_content_file_processing_resolutions r ON r.id=w.processing_resolution_id
           JOIN koinon_adoption.verifications v ON (v.transaction_id,v.tenant_id,v.mapping_id,v.object_id,v.effective_revision)=
                (pg_current_xact_id(),o.tenant_id,o.mapping_id,o.id,o.published_local_revision)
           JOIN LATERAL (SELECT adopted.* FROM koinon_adoption.publications adopted
                 WHERE (adopted.tenant_id,adopted.mapping_id,adopted.object_id)=(o.tenant_id,o.mapping_id,o.id)
                   AND adopted.generation<o.generation ORDER BY adopted.generation DESC LIMIT 1) a ON true
           JOIN public.koinon_content_file_processing_resolutions old ON old.id=a.resolution_id
           JOIN LATERAL (SELECT obs.* FROM public.koinon_content_sync_observations obs
                 WHERE obs.work_id=w.id AND obs.run_id=v.run_id ORDER BY page_sequence DESC,item_sequence DESC LIMIT 1) observed ON true
          WHERE (o.tenant_id,o.mapping_id,o.id,o.generation,o.mapping_revision,o.remote_version)=
                  (p.tenant_id,p.mapping_id,p.object_id,p.generation,p.mapping_revision,p.remote_version)
            AND (w.expected_local_revision,w.expected_sha256,w.status)=(o.published_local_revision,o.published_sha256,'admitted')
            AND w.attempt_id IS NULL AND v.run_id IS NOT NULL AND koinon_adoption.same_publication(a,v)
            AND (p.source_id,p.asset_id,o.published_native_version_id,o.published_sha256)=
                (v.producer->>'source_id',v.producer->>'asset_id',v.native_version_id,v.sha256)
            AND (v.remote_version<>p.remote_version OR
                 (old.processing_revision,old.resolved_format,old.export_mime)
                   IS DISTINCT FROM (r.processing_revision,r.resolved_format,r.export_mime))
            AND old.resolved_mode=r.resolved_mode
            AND (observed.generation,observed.remote_version,observed.event_json#>>'{item,item_id}',
                 observed.event_json#>>'{item,kind}',observed.event_json#>>'{item,version}')=
                (w.generation,p.remote_version,o.item_id,'file',p.remote_version)
            AND public.koinon_structure_authority(v.run_id,v.worker_id,v.job_attempt)->>'policy_id'=r.policy_id
          ORDER BY v.id LIMIT 1;
          RETURN FOUND;
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.capture_predecessor(public.koinon_content_imports) FROM PUBLIC;
        CREATE FUNCTION koinon_adoption.validate_predecessor() RETURNS trigger
          LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE link koinon_adoption.replacement_predecessors;
        BEGIN
          SELECT * INTO link FROM koinon_adoption.replacement_predecessors WHERE attempt_id=NEW.attempt_id;
          IF link.attempt_id IS NOT NULL AND
              (NEW.previous_attempt_id,NEW.previous_structure_publication_id,
               public.koinon_publication_predecessor(NEW)->>'effective_revision') IS DISTINCT FROM
              (link.prior_attempt_id,link.structure_id,link.effective_revision) THEN
            RAISE EXCEPTION 'replacement must bind the exact adopted predecessor' USING ERRCODE='23514';
          END IF;
          RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION koinon_adoption.validate_predecessor() FROM PUBLIC;
        CREATE TRIGGER guard_adopted_predecessor BEFORE INSERT ON public.koinon_content_publication_baselines
          FOR EACH ROW EXECUTE FUNCTION koinon_adoption.validate_predecessor();
    """)
    _amend(
        "public.koinon_require_legacy_publication_adoption()",
        (
            (
                "RAISE EXCEPTION 'retained legacy publication requires adoption'",
                """
                IF koinon_adoption.capture_predecessor(NEW) THEN RETURN NEW; END IF;
                RAISE EXCEPTION 'retained legacy publication requires adoption'""",
            ),
        ),
    )
    op.execute(
        "ALTER FUNCTION public.koinon_require_legacy_publication_adoption() SECURITY DEFINER"
    )


def downgrade():
    raise RuntimeError(
        "Disable adopted folder effects and repair forward to retain publication provenance."
    )
