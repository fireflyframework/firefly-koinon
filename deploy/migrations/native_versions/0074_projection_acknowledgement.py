# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Hold the immutable folder processing resolution and its selected Canon search generation.

On a live installation, expand Canon through 0030 and reprovision the isolated
acknowledgement role before applying this trigger replacement. Existing primary
transactions finish under the trigger they already acquired. Cold installations
apply all three histories and provision roles before starting workers.
"""

from alembic import op

revision = "koinon_0074_projection_ack"
down_revision = "koinon_0073_retained_audit"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Native publication acknowledgement requires PostgreSQL")
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("""
        CREATE OR REPLACE FUNCTION public.koinon_hold_claimed_native_publication() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog
        SET app.tenant_id='' SET app.workspace_id='' AS $$
        DECLARE
          claim record;
          receipt jsonb := NEW.native_receipt;
          workspace text := receipt->>'native_workspace_id';
          root text := receipt->>'native_asset_id';
          operation text;
          native jsonb;
          members jsonb;
          held boolean;
        BEGIN
          IF TG_RELID <> 'public.koinon_content_publication_transactions'::regclass
             OR TG_OP <> 'INSERT' OR TG_WHEN <> 'AFTER' OR TG_NARGS <> 0
             OR NEW.transaction_id IS DISTINCT FROM pg_current_xact_id() OR NEW.closed THEN
            RAISE EXCEPTION 'Invalid publication transaction claim' USING ERRCODE='23514';
          END IF;
          SELECT h.evidence_version,h.processing_resolution_id,h.tenant_id,h.descriptor_sha256,h.resolution_sha256,
                 a.source_id,a.content_operation_id,a.intake_item_id INTO STRICT claim
          FROM public.koinon_content_publication_baselines h JOIN public.koinon_content_imports a
            ON (a.id,a.tenant_id)=(h.attempt_id,h.tenant_id)
          WHERE h.attempt_id=NEW.attempt_id;
          IF claim.evidence_version=1 AND claim.processing_resolution_id IS NULL THEN RETURN NULL; END IF;
          IF claim.evidence_version IS DISTINCT FROM 2 OR claim.processing_resolution_id IS NULL OR
             NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=current_user AND NOT
                (rolcanlogin OR rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls))
             OR root IS DISTINCT FROM receipt->>'native_source_id'
             OR NEW.attempt_id IS DISTINCT FROM receipt->>'source_attempt_id'
             OR claim.descriptor_sha256 IS DISTINCT FROM receipt->>'source_publication_sha256' THEN
            RAISE EXCEPTION 'Native publication acknowledgement unavailable' USING ERRCODE='23514';
          END IF;
          PERFORM set_config('app.tenant_id',claim.tenant_id,true),
                  set_config('app.workspace_id',workspace,true);
          IF receipt->>'domain'='canon' THEN
            operation := coalesce(claim.content_operation_id,'upload:'||claim.source_id);
            held := canon_revision.hold_promotion(claim.tenant_id,workspace,root,operation,
              NEW.attempt_id,claim.descriptor_sha256,receipt->>'source_version_id',receipt->>'extraction_id');
            IF held THEN
              SELECT EXISTS (
                SELECT 1 FROM public.canon_source_versions v
                JOIN public.canon_source_artifacts a ON
                  (a.id,a.tenant_id,a.workspace_id,a.source_id)=(v.artifact_id,v.tenant_id,v.workspace_id,v.source_id)
                JOIN public.canon_source_extractions e ON
                  (e.version_id,e.tenant_id,e.workspace_id,e.source_id)=(v.id,v.tenant_id,v.workspace_id,v.source_id)
                WHERE (v.id,v.tenant_id,v.workspace_id,v.source_id,v.logical_key,v.operation_id) =
                  (receipt->>'source_version_id',claim.tenant_id,workspace,root,claim.source_id,operation)
                AND (e.id,e.purpose,e.projection::jsonb->'n_chunks') =
                  (receipt->>'extraction_id','ingestion',receipt->'n_chunks')
                AND (a.sha256,to_jsonb(a.bytes),a.object_key) =
                  (receipt->>'sha256',receipt->'size_bytes',receipt->>'object_key')
              ) INTO held;
            END IF;
            IF held THEN
              SELECT canon_revision.hold_acknowledged_projection(
                claim.tenant_id,workspace,root,operation,NEW.attempt_id,claim.descriptor_sha256,
                receipt->>'source_version_id',receipt->>'extraction_id',
                r.remote_version,r.processing_revision,(receipt->>'n_chunks')::integer)
              INTO held FROM public.koinon_content_file_processing_resolutions r
              WHERE (r.tenant_id,r.id,r.resolution_sha256,r.resolved_mode)=
                (claim.tenant_id,claim.processing_resolution_id,claim.resolution_sha256,'document');
            END IF;
          ELSIF receipt->>'domain'='structured' THEN
            operation := coalesce(claim.content_operation_id,claim.intake_item_id);
            SELECT o.receipt_json::jsonb INTO native FROM public.flyquery_bulk_operations o
              WHERE (o.id,o.tenant_id,o.workspace_id,o.dataset_id,o.file_id,o.catalog_file_version_id,o.status) =
                (operation::uuid,claim.tenant_id,workspace::uuid,root::uuid,
                 (receipt->>'native_file_id')::uuid,receipt->>'file_version_id','committed');
            IF native IS NOT NULL AND jsonb_array_length(native->'tables') BETWEEN 1 AND 16 AND
              (native->'sha256',native->'size_bytes',native->'object_key',native->'source_attempt_id',
               native->'source_publication_sha256',native->'file_id',native->'dataset_id') =
              (receipt->'sha256',receipt->'size_bytes',receipt->'object_key',receipt->'source_attempt_id',
               receipt->'source_publication_sha256',receipt->'native_file_id',receipt->'native_asset_id')
              AND receipt->'n_chunks'='0'::jsonb THEN
              SELECT jsonb_agg(jsonb_build_object('catalog_table_id',m->'catalog_table_id',
                'table_id',m->'table_id','snapshot_id',m->'snapshot_id','n_columns',m->'n_columns',
                'n_rows_actual',m->'n_rows_actual') ORDER BY ordinal)
              INTO members FROM jsonb_array_elements(native->'tables') WITH ORDINALITY AS t(m,ordinal);
              IF members=receipt->'tables' THEN
                held := structured_revision.hold_publication(claim.tenant_id,workspace::uuid,root::uuid,
                  operation::uuid,(receipt->>'native_file_id')::uuid,NEW.attempt_id,
                  claim.descriptor_sha256,native);
              END IF;
            END IF;
          END IF;
          IF held IS DISTINCT FROM true THEN
            RAISE EXCEPTION 'Native publication no longer matches its commit' USING ERRCODE='23514';
          END IF;
          RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION public.koinon_hold_claimed_native_publication() FROM PUBLIC;
    """)


def downgrade():
    raise RuntimeError("Keep committed native publication evidence and repair forward")
