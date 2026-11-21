# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Requalify a legacy workbook's complete current native projection under its writer root.

Install after the native lineage and writer guards. No historical attestation is
inferred or backfilled. Revert the application first and repair this interface forward.
"""

from alembic import op

revision = "0030_workbook_adoption"
down_revision = "0029_writer_policy_cutover"


def upgrade():
    op.execute("""
        CREATE FUNCTION structured_revision.adoption_manifest(
            t text, operation uuid, actor_id text, source_id text, asset_id text, ack jsonb
        ) RETURNS jsonb LANGUAGE plpgsql VOLATILE STRICT SECURITY INVOKER SET search_path=pg_catalog
          SET app.tenant_id='' SET app.workspace_id='' SET lock_timeout='2s' AS $$
        DECLARE
            ws uuid; ds uuid; p_file uuid;
            epoch uuid; root structured_revision.dataset_roots;
            extraction jsonb; artifact jsonb; parameters jsonb; sections jsonb; filename text; op_kind text;
            native jsonb; expected jsonb; manifest_sha text; n int; matches boolean;
        BEGIN
            IF ack->>'domain' IS DISTINCT FROM 'structured' OR ack->'native_asset_id' IS DISTINCT FROM
                ack->'native_source_id' OR ack->'n_chunks' IS DISTINCT FROM '0'::jsonb
            THEN RETURN NULL; END IF;
            PERFORM set_config('app.tenant_id',t,true),
                    set_config('app.workspace_id',ack->>'native_workspace_id',true);
            SELECT p.epoch INTO epoch FROM structured_revision.writer_policy p WHERE p.singleton FOR SHARE;
            IF epoch IS NULL THEN RETURN NULL; END IF;

            -- A committed source receipt is immutable. It also scopes lazy root creation for
            -- datasets that predate the writer protocol and have never subsequently changed.
            SELECT o.receipt_json::jsonb,o.filename,o.operation_kind,o.workspace_id,o.dataset_id,o.file_id
              INTO native,filename,op_kind,ws,ds,p_file
            FROM public.flyquery_bulk_operations o
            WHERE (o.id,o.tenant_id,o.workspace_id::text,o.dataset_id::text,o.file_id::text,
                   o.actor,o.catalog_source_id,
                   o.catalog_dataset_id,o.catalog_file_version_id,o.status,o.sha256,to_jsonb(o.size_bytes),
                   o.source_attempt_id,o.source_publication_sha256)=
                  (operation,t,ack->>'native_workspace_id',ack->>'native_asset_id',ack->>'native_file_id',
                   actor_id,source_id,asset_id,ack->>'file_version_id','committed',
                   ack->>'sha256',ack->'size_bytes',ack->>'source_attempt_id',ack->>'source_publication_sha256')
              AND o.prepared_json::jsonb=o.receipt_json::jsonb->'tables';
            IF native IS NULL OR (native->'file_id',native->'dataset_id',native->'sha256',
                 native->'size_bytes',
                 native->'source_attempt_id',native->'source_publication_sha256',native->'object_key')
                 IS DISTINCT FROM (ack->'native_file_id',ack->'native_asset_id',ack->'sha256',
                 ack->'size_bytes',
                 ack->'source_attempt_id',ack->'source_publication_sha256',ack->'object_key')
                 OR jsonb_typeof(native->'tables') IS DISTINCT FROM 'array' THEN RETURN NULL; END IF;
            n:=jsonb_array_length(native->'tables');
            IF n NOT BETWEEN 1 AND 16 THEN RETURN NULL; END IF;
            SELECT jsonb_agg(jsonb_build_object('catalog_table_id',m->'catalog_table_id',
                'table_id',m->'table_id','snapshot_id',m->'snapshot_id','n_columns',m->'n_columns',
                'n_rows_actual',m->'n_rows_actual') ORDER BY idx)
            INTO expected FROM jsonb_array_elements(native->'tables') WITH ORDINALITY AS members(m,idx);
            IF expected IS DISTINCT FROM ack->'tables' THEN RETURN NULL; END IF;

            SELECT d.* INTO root FROM structured_revision.dataset_roots d
              WHERE (d.tenant_id,d.workspace_id,d.dataset_id)=(t,ws,ds) FOR SHARE;
            IF NOT FOUND THEN
                INSERT INTO structured_revision.dataset_roots
                  SELECT t,ws,ds,1,1 FROM public.flyquery_datasets existing
                  WHERE (existing.tenant_id,existing.workspace_id,existing.id,existing.status)=
                      (t,ws,ds,'ACTIVE')
                    AND existing.metadata_json->>'catalog_source_id'=source_id
                  ON CONFLICT DO NOTHING;
                SELECT d.* INTO root FROM structured_revision.dataset_roots d
                  WHERE (d.tenant_id,d.workspace_id,d.dataset_id)=(t,ws,ds) FOR SHARE;
                IF NOT FOUND THEN RETURN NULL; END IF;
            END IF;

            -- Writers acquire this root before touching even the immutable lineage relations.
            -- Seek the file's active members and cap the lookup at one beyond the parser limit.
            SELECT jsonb_build_object('original_filename',a.original_filename,'compression',a.compression,
                'file_format',a.file_format) INTO artifact FROM public.flyquery_datasets d
                JOIN public.flyquery_files f ON (f.tenant_id,f.workspace_id,f.dataset_id)=(t,ws,d.id)
                JOIN public.flyquery_lineage_artifacts a ON
                    (a.tenant_id,a.workspace_id,a.dataset_id,a.id)=(t,ws,d.id,f.id)
                WHERE (d.tenant_id,d.workspace_id,d.id,d.status)=(t,ws,ds,'ACTIVE')
                  AND d.metadata_json->>'catalog_source_id'=source_id
                  AND (op_kind='replace' OR (op_kind='initial'
                       AND d.metadata_json->>'bulk_operation_id'=operation::text))
                  AND f.uploaded_by=actor_id AND f.file_format=a.file_format
                  AND (f.id,f.status,f.content_hash_sha256,to_jsonb(f.size_bytes),f.object_store_key)=
                     (p_file,'PARSED',native->>'sha256',native->'size_bytes',native->>'object_key')
                  AND (a.sha256,a.byte_size,a.original_filename,a.actor,a.original_filename) =
                      (f.content_hash_sha256,f.size_bytes,f.original_filename,actor_id,filename);
            IF artifact IS NULL THEN RETURN NULL; END IF;
            WITH live AS MATERIALIZED (
                SELECT tab.id,tab.current_snapshot_id,tab.name,tab.qualified_name,tab.sheet_or_json_path,
                       tab.archived_at FROM public.flyquery_tables tab
                WHERE (tab.tenant_id,tab.workspace_id,tab.dataset_id,tab.source_file_id)=(t,ws,ds,p_file)
                   AND tab.is_active LIMIT 17
            ), matched AS (
                SELECT l.id,m->>'catalog_table_id' AS catalog_id,idx,run.parameters::jsonb AS options,
                    jsonb_build_object('table_id',l.id,'table_label',run.table_label,'sheet_or_json_path',
                        run.sheet_or_json_path,'implementation',run.implementation,'implementation_sha256',
                        run.implementation_sha256) AS section
                FROM jsonb_array_elements(native->'tables') WITH ORDINALITY AS members(m,idx)
                JOIN live l ON (l.id::text,l.current_snapshot_id::text,l.name)=
                    (m->>'table_id',m->>'snapshot_id',m->>'name') AND l.archived_at IS NULL
                JOIN public.flyquery_schema_snapshots s
                  ON (s.tenant_id,s.workspace_id,s.dataset_id,s.table_id,s.id)=
                    (t,ws,ds,l.id,l.current_snapshot_id) AND s.status='READY'
                JOIN public.flyquery_snapshot_lineage ln
                  ON (ln.tenant_id,ln.workspace_id,ln.dataset_id,ln.table_id,
                    ln.snapshot_id,ln.run_id::text,ln.actor)=(t,ws,ds,l.id,s.id,m->>'lineage_run_id',
                        actor_id)
                JOIN public.flyquery_lineage_runs run
                  ON (run.tenant_id,run.workspace_id,run.dataset_id,run.id,
                    run.artifact_id,run.actor)=(t,ws,ds,ln.run_id,p_file,actor_id)
                WHERE run.operation IN ('upload','replace')
                  AND run.parameters->>'compression'=artifact->>'compression'
                  AND json_typeof(run.parameters->'workspace_locale')='string'
                  AND json_typeof(run.parameters->'type_infer_sample_rows')='number'
                  AND json_typeof(run.parameters->'max_title_rows')='number'
                  AND run.implementation_sha256 ~ '^[a-f0-9]{64}$'
                  AND m->'ordinal'=to_jsonb(idx-1) AND length(m->>'catalog_table_id') BETWEEN 1 AND 64
                  AND (s.snapshot_hash,s.parquet_object_key,to_jsonb(s.parquet_byte_size),
                       to_jsonb(s.n_columns),to_jsonb(s.n_rows_actual))=
                      (m->>'schema_sha256',m->>'parquet_key',m->'parquet_byte_size',
                       m->'n_columns',m->'n_rows_actual')
                  AND (ln.schema_sha256,ln.parquet_sha256,ln.parquet_byte_size,ln.row_count)=
                      (s.snapshot_hash,m->>'parquet_sha256',s.parquet_byte_size,s.n_rows_actual)
                  AND (m->>'qualified_name' IS NULL OR (l.qualified_name,l.sheet_or_json_path)
                       IS NOT DISTINCT FROM (m->>'qualified_name',m->>'sheet_or_json_path'))
            )
            SELECT (SELECT count(*) FROM live)=n AND count(*)=n AND count(DISTINCT id)=n
                AND count(DISTINCT catalog_id)=n AND count(DISTINCT options)=1,
                (jsonb_agg(options)->0),jsonb_agg(section ORDER BY idx)
                INTO matches,parameters,sections FROM matched;
            IF NOT matches THEN RETURN NULL; END IF;
            extraction:=artifact||jsonb_build_object('workspace_locale',parameters->'workspace_locale',
                'type_infer_sample_rows',parameters->'type_infer_sample_rows','max_title_rows',
                parameters->'max_title_rows','sections',sections);
            manifest_sha:=public.koinon_json_sha256(
                jsonb_build_object('receipt',native,'extraction',extraction));
            RETURN jsonb_build_object('receipt',native,'extraction',extraction,'stamp',
                jsonb_build_object('operation_id',operation,
                'incarnation',root.incarnation,'revision',root.revision,'writer_epoch',epoch,
                'manifest_sha256',manifest_sha));
        END $$;
        REVOKE ALL ON FUNCTION structured_revision.adoption_manifest(text,uuid,text,text,text,jsonb)
            FROM PUBLIC;
    """)


def downgrade():
    raise RuntimeError("Retain historical verification evidence and apply a forward fix")
