# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Resolve the immutable legacy producer behind a folder object's current publication."""

from alembic import op

revision = "koinon_0071_adoption_producer"
down_revision = "koinon_0070_folder_structure"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Source publication provenance requires PostgreSQL")
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    op.execute("""
        CREATE FUNCTION public.koinon_adoption_producer(
            p_tenant text, p_mapping text, p_object text, p_revision text
        ) RETURNS jsonb
        LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog AS $$
        SELECT jsonb_build_object(
            'attempt_id', a.id, 'generation', a.generation, 'mapping_revision', a.mapping_revision,
            'policy_id', p.id, 'run_id', r.id, 'observation_id', obs.id,
            'acknowledgement_sha256', h.acknowledgement_sha256, 'effective_revision', p_revision,
            'structure_publication_id', current.anchor->'structure_publication_id',
            'same_source_and_destination', (
                (p.policy_json#>>'{request,connection_id}',p.policy_json#>>'{request,drive_id}',
                 p.policy_json#>>'{request,root_id}',p.policy_json#>>'{request,destination,workspace_id}',
                 p.policy_json#>>'{request,destination,project_id}',p.policy_json#>>'{request,destination,parent_id}')=
                (m.connection_id,m.drive_id,m.root_id,m.workspace_id,m.project_id,m.parent_id)
                AND (obs.event_json#>>'{item,scope,drive_id}',obs.event_json#>>'{item,scope,account,provider}',
                     obs.event_json#>>'{item,scope,account,subject}')=(a.drive_id,a.provider,a.external_subject)
                AND obs.event_json#>>'{item,scope,account,tenant_id}' IS NOT DISTINCT FROM a.external_tenant
            ) IS TRUE,
            'descriptor_sha256', h.descriptor_sha256,
            'effective_vector_sha256', encode(sha256(convert_to((current.anchor->'effective_vector')::text,'UTF8')),'hex'),
            'retained_version_id', original.version_id,
            'format_observation', CASE WHEN
                (obs.event_json#>>'{item,kind}', obs.event_json#>>'{item,item_id}', obs.event_json#>>'{item,version}')=
                    ('file', a.remote_item_id, a.remote_version)
                AND json_typeof(obs.event_json#>'{item,name}')='string'
                AND json_typeof(obs.event_json#>'{item,mime_type}')='string'
                THEN jsonb_build_object('name',obs.event_json#>>'{item,name}',
                     'mime_type',obs.event_json#>>'{item,mime_type}') END,
            'sha256', a.sha256, 'size_bytes', a.size_bytes, 'remote_version', a.remote_version,
            'processor_revision', CASE
                WHEN r.processing_revision ~ '^[0-9a-f]{64}$' AND
                     p.policy_json->>'processing_revision'=r.processing_revision THEN r.processing_revision
                END,
            'native_domain', v.domain, 'native_version_id', v.native_version_id,
            'native_source_id', v.native_source_id, 'native_asset_id', v.native_asset_id,
            'native_workspace_id', v.native_workspace_id, 'source_id', a.source_id, 'asset_id', a.asset_id
        )
        FROM public.koinon_content_objects o
        JOIN public.koinon_content_mappings m ON (m.tenant_id,m.id)=(o.tenant_id,o.mapping_id)
        CROSS JOIN LATERAL (
            SELECT public.koinon_resolve_source_publication(
                o.tenant_id,o.mapping_id,o.id,o.published_local_revision) AS anchor OFFSET 0
        ) current
        JOIN public.koinon_content_publication_baselines h
            ON (h.tenant_id,h.mapping_id,h.object_id,h.attempt_id,h.acknowledgement_sha256)=
               (o.tenant_id,o.mapping_id,o.id,current.anchor->>'content_attempt_id',
                current.anchor->>'content_acknowledgement_sha256')
        JOIN public.koinon_content_imports a
            ON (a.tenant_id,a.mapping_id,a.object_id,a.id,a.source_id,a.asset_id,a.remote_item_id)=
               (o.tenant_id,o.mapping_id,o.id,h.attempt_id,h.source_id,h.asset_id,o.item_id)
        JOIN public.koinon_content_imported_versions v
            ON (v.attempt_id,v.tenant_id,v.source_id,v.asset_id,v.native_version_id)=
               (a.id,a.tenant_id,a.source_id,a.asset_id,o.published_native_version_id)
        LEFT JOIN public.koinon_content_original_versions original ON original.attempt_id=a.id
        JOIN public.koinon_content_sync_observations obs
            ON (obs.tenant_id,obs.mapping_id,obs.object_id,obs.generation,obs.remote_version,
                obs.id,obs.run_id,obs.work_id)=
               (a.tenant_id,a.mapping_id,a.object_id,a.generation,a.remote_version,
                h.descriptor_json#>>'{observation,observation_id}',
                h.descriptor_json#>>'{observation,run_id}',h.descriptor_json#>>'{observation,work_id}')
        JOIN public.koinon_content_sync_work w
            ON (w.id,w.tenant_id,w.mapping_id,w.object_id,w.generation,w.attempt_id)=
               (obs.work_id,a.tenant_id,a.mapping_id,a.object_id,a.generation,a.id)
        JOIN public.koinon_content_sync_runs r
            ON (r.id,r.tenant_id,r.mapping_id,r.mapping_revision)=
               (obs.run_id,a.tenant_id,a.mapping_id,a.mapping_revision)
        JOIN public.koinon_content_policies p
            ON (p.id,p.tenant_id,p.mapping_id,p.revision)=(r.policy_id,a.tenant_id,a.mapping_id,r.mapping_revision)
        WHERE (o.tenant_id,o.mapping_id,o.id,o.published_local_revision)=(p_tenant,p_mapping,p_object,p_revision)
          AND (a.provider,a.external_subject,a.drive_id)=(m.provider,m.external_subject,m.drive_id)
          AND a.external_tenant IS NOT DISTINCT FROM m.external_tenant
          AND h.evidence_version=1 AND a.processing_resolution_id IS NULL AND w.processing_resolution_id IS NULL
          AND p.schema_version=1 AND p.accepted_at IS NOT NULL AND a.sha256=o.published_sha256
        $$;
        REVOKE EXECUTE ON FUNCTION public.koinon_adoption_producer(text,text,text,text) FROM PUBLIC;
    """)
    op.execute("""
        CREATE FUNCTION public.koinon_require_legacy_publication_adoption() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $$
        DECLARE current_version text;
        BEGIN
            IF NEW.processing_resolution_id IS NULL THEN RETURN NEW; END IF;
            PERFORM 1 FROM public.koinon_content_mappings
                WHERE (tenant_id,id)=(NEW.tenant_id,NEW.mapping_id) FOR UPDATE;
            SELECT published_native_version_id INTO current_version FROM public.koinon_content_objects
                WHERE (tenant_id,mapping_id,id)=(NEW.tenant_id,NEW.mapping_id,NEW.object_id) FOR UPDATE;
            IF current_version IS NOT NULL AND EXISTS (
                SELECT 1 FROM public.koinon_content_imports prior
                JOIN public.koinon_content_imported_versions v
                    ON (v.tenant_id,v.attempt_id,v.source_id,v.asset_id)=
                       (prior.tenant_id,prior.id,prior.source_id,prior.asset_id)
                WHERE (prior.tenant_id,prior.mapping_id,prior.object_id)=
                      (NEW.tenant_id,NEW.mapping_id,NEW.object_id)
                    AND prior.generation<NEW.generation AND prior.processing_resolution_id IS NULL
                    AND prior.committed_at IS NOT NULL AND v.native_version_id=current_version
            ) THEN
                RAISE EXCEPTION 'retained legacy publication requires adoption' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION public.koinon_require_legacy_publication_adoption() FROM PUBLIC;
        CREATE TRIGGER guard_adoption_before_production BEFORE INSERT ON public.koinon_content_imports
            FOR EACH ROW EXECUTE FUNCTION public.koinon_require_legacy_publication_adoption();
    """)


def downgrade():
    raise RuntimeError(
        "Disable folder upgrades and repair publication provenance forward"
    )
