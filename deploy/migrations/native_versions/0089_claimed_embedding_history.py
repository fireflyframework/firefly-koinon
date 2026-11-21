# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Allow a claimed document executor to verify its admitted embedding history."""

from alembic import op

revision = "koinon_0089_embedding_history"
down_revision = "koinon_0088_folder_verifier"


def upgrade():
    op.execute("""
        CREATE FUNCTION public.koinon_claimed_embedding_conflict(
            p_item text, p_worker text, p_attempt integer, p_tenant text,
            p_role text, p_spaces text[], p_fingerprint text
        ) RETURNS boolean LANGUAGE plpgsql STABLE STRICT SECURITY DEFINER
        SET search_path=pg_catalog AS $fn$
        DECLARE target record; native_spaces text[];
        BEGIN
          SELECT i.native_workspace_id,c.space_id INTO target
            FROM public.koinon_bulk_items i
            JOIN public.koinon_bulk_batches b ON b.id=i.batch_id
            JOIN public.lattice_domain_bindings d ON (d.tenant_id,d.catalog_id,d.workspace_id)=
                  (b.tenant_id,b.workspace_id,b.workspace_id)
              AND d.domain='canon' AND d.entity_kind='workspace'
              AND (d.native_workspace_id,d.native_id)=(i.native_workspace_id,i.native_workspace_id)
            JOIN public.lattice_jobs j ON (j.id,j.tenant_id)=(i.job_id,b.tenant_id)
            JOIN public.koinon_knowledge_connections c ON c.id=i.connection_json->>'connection_id'
                  AND c.tenant_id=b.tenant_id AND (c.workspace_id IS NULL OR c.workspace_id=b.workspace_id)
            WHERE i.id=p_item AND b.tenant_id=p_tenant AND b.submitted AND NOT b.cancelled
              AND i.mode='document' AND i.status='running' AND j.kind='knowledge.bulk.intake'
              AND j.status='running' AND j.worker_id=p_worker AND j.attempts=p_attempt
              AND j.lease_until>clock_timestamp() AND c.role='documents.embedding' AND c.role=p_role
              AND c.domain='documents' AND c.enabled AND c.mode='provider'
              AND c.revision::text=i.connection_json->>'revision'
              AND c.embedding_fingerprint=i.connection_json->>'embedding_fingerprint'
              AND c.embedding_fingerprint=p_fingerprint;
          IF NOT FOUND OR to_regclass('public.canon_workspaces') IS NULL
             OR to_regclass('public.canon_embedding_sets') IS NULL THEN
            RETURN NULL;
          END IF;

          SELECT ARRAY[s.id::text, 'profile:' || s.config_fingerprint] INTO native_spaces
            FROM public.canon_workspaces w JOIN public.canon_embedding_sets s
              ON (s.tenant_id,s.workspace_id,s.id)=(w.tenant_id,w.id,w.active_embedding_set_id)
            WHERE w.tenant_id=p_tenant AND w.id=target.native_workspace_id;
          IF NOT FOUND OR p_spaces IS DISTINCT FROM native_spaces
             OR NOT (target.space_id=ANY(native_spaces)) OR target.space_id IS NULL THEN
            RETURN NULL;
          END IF;
          RETURN EXISTS (
            SELECT FROM public.lattice_audit a WHERE a.tenant_id=p_tenant
              AND a.action='knowledge.connection.saved' AND a.details->>'role'=p_role
              AND a.details->>'space_id'=ANY(native_spaces)
              AND a.details->>'embedding_fingerprint'<>p_fingerprint
          );
        END
        $fn$
    """)
    op.execute("""
        REVOKE ALL ON FUNCTION public.koinon_claimed_embedding_conflict(
            text,text,integer,text,text,text[],text
        ) FROM PUBLIC
    """)


def downgrade():
    raise RuntimeError("Forward only. Drain claimed document workers before removing their grants.")
