# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Expose the last acknowledged folder publication to its authorized owner.

Apply before updating API processes, then reprovision the API grant. This
read-only expansion does not modify existing receipts or projection generations.
"""

from alembic import op

revision = "koinon_0076_folder_visibility"
down_revision = "koinon_0075_projection_route"


def upgrade():
    op.execute("""
        CREATE FUNCTION public.koinon_folder_publication_status(
            p_tenant text,p_mapping text,p_object text,p_actor text
        ) RETURNS TABLE(remote_version text,published_at timestamptz,searchable boolean)
        LANGUAGE plpgsql STABLE STRICT SECURITY DEFINER SET search_path=pg_catalog
        SET app.tenant_id='' SET app.workspace_id='' ROWS 1 AS $$
        DECLARE
            anchored record;
            publication record;
            enrolled boolean;
        BEGIN
            SELECT o.published_native_version_id,o.published_sha256,m.workspace_id,m.project_id,
                   public.koinon_resolve_source_publication(p_tenant,p_mapping,p_object,o.published_local_revision) AS evidence
                INTO anchored
                FROM public.koinon_content_mappings m JOIN public.koinon_content_objects o
                    ON (o.mapping_id,o.tenant_id)=(m.id,m.tenant_id)
                WHERE (m.tenant_id,m.id,m.owner,o.id)=(p_tenant,p_mapping,p_actor,p_object)
                    AND o.state IN ('pending','failed','imported') AND o.published_local_revision IS NOT NULL;
            IF anchored.evidence IS NULL THEN RETURN; END IF;

            SELECT a.remote_version,a.committed_at,a.id AS attempt,a.source_id,a.sha256,
                   coalesce(a.content_operation_id,'upload:'||a.source_id) AS operation,
                   h.descriptor_sha256,v.domain,v.native_workspace_id AS workspace,v.native_source_id AS source,
                   v.native_version_id AS version,v.extraction_id AS extraction,r.processing_revision,
                   h.acknowledgement_json#>'{native_receipt,n_chunks}' AS chunks,
                   (src.status='ready' AND asset.status='ready' AND NOT EXISTS (
                       -- The bounded receipt includes every published table. A changed table snapshot
                       -- or document version cannot keep the original revision marked searchable.
                       SELECT FROM jsonb_array_elements(anchored.evidence->'effective_vector') pin(value)
                       CROSS JOIN LATERAL public.koinon_publication_current(a.id,pin.value->>'catalog_id') actual(value)
                       WHERE (actual.value - ARRAY['mutation_revision','parent_id']) IS DISTINCT FROM
                             (pin.value - ARRAY['mutation_revision','parent_id'])
                   )) AS catalog_ready
                INTO publication
                FROM public.koinon_content_imports a
                JOIN public.koinon_content_publication_baselines h ON (h.tenant_id,h.mapping_id,h.object_id,
                      h.attempt_id,h.source_id,h.asset_id)=(a.tenant_id,a.mapping_id,a.object_id,a.id,a.source_id,a.asset_id)
                JOIN public.koinon_content_imported_versions v
                    ON (v.tenant_id,v.attempt_id,v.source_id,v.asset_id)=(a.tenant_id,a.id,a.source_id,a.asset_id)
                JOIN public.lattice_catalog src ON (src.tenant_id,src.id)=(a.tenant_id,a.source_id)
                JOIN public.lattice_catalog asset ON (asset.tenant_id,asset.id)=(a.tenant_id,a.asset_id)
                LEFT JOIN public.koinon_content_file_processing_resolutions r ON
                    (r.id,r.tenant_id,r.mapping_id,r.object_id,r.resolution_sha256,r.remote_version)=
                    (h.processing_resolution_id,h.tenant_id,h.mapping_id,h.object_id,h.resolution_sha256,a.remote_version)
                WHERE (a.tenant_id,a.mapping_id,a.object_id,a.id)=(p_tenant,p_mapping,p_object,anchored.evidence->>'content_attempt_id')
                    AND (h.workspace_id,h.project_id)=(anchored.workspace_id,anchored.project_id)
                    AND (src.workspace_id,src.project_id,asset.workspace_id,asset.project_id)=
                        (h.workspace_id,h.project_id,h.workspace_id,h.project_id)
                    AND (a.sha256,v.native_version_id)=(anchored.published_sha256,anchored.published_native_version_id)
                    AND a.committed_at IS NOT NULL;
            IF NOT FOUND THEN RETURN; END IF;
            remote_version := publication.remote_version;
            published_at := publication.committed_at;
            searchable := publication.catalog_ready;
            IF searchable AND publication.domain='canon' THEN
                -- Primary and native histories can be upgraded independently.
                IF to_regclass('canon_revision.vector_scopes') IS NULL OR
                    to_regclass('canon_revision.projection_targets') IS NULL OR
                    NOT EXISTS (SELECT FROM pg_attribute WHERE attrelid=to_regclass('canon_revision.vector_scopes')
                        AND attname='projection_enrolled' AND NOT attisdropped) THEN
                    searchable := false;
                ELSE
                    SELECT s.projection_enrolled INTO enrolled FROM canon_revision.vector_scopes s
                        WHERE (s.tenant_id,s.workspace_id)=(p_tenant,publication.workspace);
                    IF enrolled THEN
                        PERFORM set_config('app.tenant_id',p_tenant,true),
                                set_config('app.workspace_id',publication.workspace,true);
                        SELECT EXISTS(
                            SELECT FROM canon_revision.projection_targets g
                            JOIN canon_revision.promotions p USING (tenant_id,workspace_id,operation_id,source_id)
                            JOIN canon_revision.source_roots root USING (tenant_id,workspace_id,source_id)
                            JOIN canon_revision.vector_scopes s USING (tenant_id,workspace_id)
                            JOIN canon_revision.vector_sources v ON (v.tenant_id,v.workspace_id,v.set_id,v.source_id)=
                                (p.tenant_id,p.workspace_id,p.vector_set_id,p.source_id)
                            JOIN canon_revision.projection_routes route ON (route.tenant_id,route.workspace_id)=
                                (p.tenant_id,p.workspace_id)
                            JOIN public.canon_source_heads head ON (head.tenant_id,head.workspace_id,head.source_id)=
                                (p.tenant_id,p.workspace_id,p.source_id)
                            WHERE (p.tenant_id,p.workspace_id,p.source_id,p.operation_id)=
                                (p_tenant,publication.workspace,publication.source,publication.operation)
                            AND (p.attempt_id,p.descriptor_sha256,p.version_id,p.extraction_id)=
                                (publication.attempt,publication.descriptor_sha256,publication.version,publication.extraction)
                            AND (head.version_id,head.extraction_id)=(p.version_id,p.extraction_id)
                            AND (root.incarnation,root.revision,p.vector_scope_revision,p.vector_revision)=
                                (p.incarnation,p.revision,s.revision,v.revision)
                            AND s.active_set_id=p.vector_set_id
                            AND NOT EXISTS (SELECT FROM canon_revision.writer_policy w
                                WHERE w.epoch IS NOT NULL AND w.epoch IS DISTINCT FROM p.writer_epoch)
                            AND route.enabled AND g.state='ready' AND g.verified_at IS NOT NULL
                            AND g.source_incarnation=root.incarnation AND publication.processing_revision IS NOT NULL
                            AND g.target @> jsonb_build_object(
                                'tenant_id',p_tenant,'workspace_id',p.workspace_id,'source_id',p.source_id,
                                'operation_id',p.operation_id,'attempt_id',p.attempt_id,'descriptor_sha256',p.descriptor_sha256,
                                'version_id',p.version_id,'extraction_id',p.extraction_id,'source_revision',publication.remote_version,
                                'processor_revision',publication.processing_revision,'record_count',publication.chunks,
                                'generation_id',g.generation_id,'embedding_set_id',p.vector_set_id,
                                'route_revision',route.route_revision,'collection_incarnation',route.collection_incarnation)
                        ) INTO searchable;
                    END IF;
                END IF;
            END IF;
            RETURN NEXT;
        END $$;
        REVOKE ALL ON FUNCTION public.koinon_folder_publication_status(text,text,text,text) FROM PUBLIC;
    """)


def downgrade():
    raise RuntimeError("Keep publication history and apply a reviewed forward repair")
