# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Preserve the original result of a governed glossary or semantic write."""

from alembic import op

revision = "0033_metadata_command_results"
down_revision = "0032_metadata_authoring_commands"
branch_labels = None
depends_on = None

TABLES = {
    "glossary": "flyquery_glossary_terms",
    "metric": "flyquery_semantic_metrics",
    "dimension": "flyquery_semantic_dimensions",
}


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        CREATE TABLE structured_revision.metadata_command_results (
            tenant_id text NOT NULL, workspace_id uuid NOT NULL, created_by text NOT NULL,
            producer_kind text NOT NULL, producer_operation_id uuid NOT NULL,
            producer_ordinal integer NOT NULL, producer_size integer NOT NULL,
            entity_kind text NOT NULL, entity_id uuid NOT NULL,
            provenance_id uuid NOT NULL REFERENCES public.flyquery_metadata_provenance(id),
            is_noop boolean NOT NULL, noop_request jsonb, request_sha256 text NOT NULL,
            result_json jsonb NOT NULL,
            CHECK (is_noop = (noop_request IS NOT NULL)),
            PRIMARY KEY (tenant_id, workspace_id, created_by, producer_kind,
                         producer_operation_id, producer_ordinal)
        );
        CREATE UNIQUE INDEX flyquery_metadata_command_original_provenance
            ON structured_revision.metadata_command_results (provenance_id) WHERE NOT is_noop;
        ALTER TABLE structured_revision.metadata_command_results ENABLE ROW LEVEL SECURITY;
        ALTER TABLE structured_revision.metadata_command_results FORCE ROW LEVEL SECURITY;
        CREATE POLICY scoped_metadata_results ON structured_revision.metadata_command_results
            USING (tenant_id = current_setting('app.tenant_id',true)
                AND workspace_id::text = current_setting('app.workspace_id',true));
        REVOKE ALL ON structured_revision.metadata_command_results FROM PUBLIC;
        CREATE TRIGGER retain_command_results BEFORE UPDATE OR DELETE
            ON structured_revision.metadata_command_results
            FOR EACH ROW EXECUTE FUNCTION public.koinon_metadata_manifest_guard();
        CREATE TRIGGER retain_command_result_history BEFORE TRUNCATE
            ON structured_revision.metadata_command_results
            EXECUTE FUNCTION public.koinon_metadata_manifest_guard();
        CREATE VIEW public.flyquery_metadata_command_results WITH (security_barrier=true) AS
            SELECT r.tenant_id,r.workspace_id,r.created_by,r.producer_kind,r.producer_operation_id,
                   r.producer_ordinal,r.producer_size,r.entity_kind,r.entity_id,r.provenance_id,r.is_noop,
                   coalesce(r.noop_request, (
                       SELECT p.request_json FROM public.flyquery_metadata_provenance p
                        WHERE p.id=r.provenance_id AND p.tenant_id=r.tenant_id
                          AND p.workspace_id=r.workspace_id
                          AND p.created_by=r.created_by AND p.producer_kind=r.producer_kind
                          AND p.producer_operation_id=r.producer_operation_id
                          AND p.producer_ordinal=r.producer_ordinal AND p.request_sha256=r.request_sha256
                   )) AS request_json,r.request_sha256,r.result_json
              FROM structured_revision.metadata_command_results r
             WHERE r.tenant_id=current_setting('app.tenant_id',true)
               AND r.workspace_id::text=current_setting('app.workspace_id',true);
        REVOKE ALL ON public.flyquery_metadata_command_results FROM PUBLIC;
    """)
    _projection()
    _capture()
    _record()


def _projection():
    # The public result includes display timestamps. Audit fields and provenance stay private.
    common = "id tenant_id workspace_id created_at updated_at"
    semantic = (
        "dataset_id name label description definition_yaml compiled_sql_template "
        "status current_version metadata_json"
    )
    fields = {
        "glossary": "term definition synonyms_json tags_json related_columns_json related_metrics_json",
        "metric": semantic + " metric_type",
        "dimension": semantic + " dimension_type metric_type",
    }
    clauses = []
    for kind, names in fields.items():
        keys = ", ".join(f"'{key}'" for key in (common + " " + names).split())
        clauses.append(f"WHEN '{kind}' THEN ARRAY[{keys}]")
    op.execute(
        """CREATE FUNCTION structured_revision.metadata_command_projection(kind text, native_row jsonb)
        RETURNS jsonb LANGUAGE sql IMMUTABLE STRICT SET search_path=pg_catalog AS $$
            SELECT jsonb_object_agg(key, native_row->key)
            FROM unnest(CASE kind """
        + " ".join(clauses)
        + """ END) AS names(key)
        $$;
        REVOKE ALL ON FUNCTION structured_revision.metadata_command_projection(text,jsonb) FROM PUBLIC"""
    )


def _capture():
    op.execute("""
        CREATE FUNCTION structured_revision.capture_metadata_command_result() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog SET timezone='UTC' AS $$
        DECLARE
            p public.flyquery_metadata_provenance;
        BEGIN
            SELECT * INTO STRICT p FROM public.flyquery_metadata_provenance
             WHERE id=NEW.source_provenance_id AND tenant_id=NEW.tenant_id AND workspace_id=NEW.workspace_id
               AND entity_kind=TG_ARGV[0] AND entity_id=NEW.id;
            IF p.request_json IS NULL THEN RETURN NULL; END IF;
            IF p.payload_json IS DISTINCT FROM public.koinon_metadata_payload(p.entity_kind,to_jsonb(NEW))
            THEN RAISE EXCEPTION 'Metadata effect is inconsistent' USING ERRCODE='23514'; END IF;
            INSERT INTO structured_revision.metadata_command_results
                (tenant_id,workspace_id,created_by,producer_kind,producer_operation_id,producer_ordinal,
                 producer_size,entity_kind,entity_id,provenance_id,is_noop,noop_request,
                     request_sha256,result_json)
            VALUES (p.tenant_id,p.workspace_id,p.created_by,p.producer_kind,
                p.producer_operation_id,p.producer_ordinal,
                    p.producer_size,p.entity_kind,p.entity_id,p.id,false,NULL,p.request_sha256,
                    structured_revision.metadata_command_projection(p.entity_kind,to_jsonb(NEW)));
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION structured_revision.capture_metadata_command_result() FROM PUBLIC;
    """)
    for kind, table in TABLES.items():
        for event, condition in (
            ("INSERT", "NEW.source_provenance_id IS NOT NULL"),
            (
                "UPDATE OF source_provenance_id",
                "NEW.source_provenance_id IS NOT NULL AND "
                "NEW.source_provenance_id IS DISTINCT FROM OLD.source_provenance_id",
            ),
        ):
            name = event.split()[0].lower()
            op.execute(f"""CREATE TRIGGER capture_command_{name} AFTER {event} ON public.{table}
                     FOR EACH ROW WHEN ({condition})
                     EXECUTE FUNCTION structured_revision.capture_metadata_command_result('{kind}')""")


def _record():
    op.execute("""
        CREATE FUNCTION public.koinon_record_metadata_result(request jsonb, ordinal integer, provenance uuid)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog SET timezone='UTC' AS $$
        DECLARE
            result public.flyquery_metadata_command_results;
            p public.flyquery_metadata_provenance;
            m jsonb := request->'members'->ordinal;
            native_row jsonb;
            current_result jsonb;
            original_result jsonb;
            inherited jsonb;
            allowed_changes text[];
            request_keys constant text[] := ARRAY['schema','tenant','workspace','actor','producer',
                                                  'operation','manifest','members'];
        BEGIN
            IF request->>'tenant' IS DISTINCT FROM current_setting('app.tenant_id',true)
               OR request->>'workspace' IS DISTINCT FROM current_setting('app.workspace_id',true)
            THEN RAISE EXCEPTION 'Metadata operation outside transaction scope' USING ERRCODE='42501'; END IF;
            SELECT * INTO result FROM public.flyquery_metadata_command_results
             WHERE tenant_id=request->>'tenant' AND workspace_id=(request->>'workspace')::uuid
               AND created_by=request->>'actor' AND producer_kind=request->>'producer'
               AND producer_operation_id=(request->>'operation')::uuid AND producer_ordinal=ordinal;
            IF FOUND THEN
                IF result.request_json IS DISTINCT FROM request
                    OR result.provenance_id IS DISTINCT FROM provenance
                THEN RAISE EXCEPTION 'Authoring operation changed' USING ERRCODE='23505'; END IF;
                RETURN result.result_json;
            END IF;

            -- A changed write was captured by its native binding trigger. Only an unchanged
            -- single update can reserve another command identity against an existing version.
            IF NOT coalesce(ordinal=0 AND jsonb_array_length(request->'members')=1
                AND request ?& request_keys
                AND request - request_keys='{}'
                AND request->>'schema'='koinon.structured-metadata-request.v1'
                AND jsonb_typeof(request->'actor')='string' AND request->>'actor'<>''
                AND request->>'producer' IN ('manual','query','ingest')
                AND request->'operation'=to_jsonb((request->>'operation')::uuid)
                AND octet_length(request::text)<=2097152
                AND m ?& ARRAY['kind','action','target','prior_provenance','prior_revision','changes']
                AND m - ARRAY['kind','action','target','prior_provenance','prior_revision','changes']='{}'
                AND m->>'action'='update' AND m->'prior_provenance'=to_jsonb(provenance)
                AND jsonb_typeof(m->'changes')='object',false)
            THEN RAISE EXCEPTION 'Invalid unchanged authoring command' USING ERRCODE='23514'; END IF;
            SELECT * INTO p FROM public.flyquery_metadata_provenance WHERE id=provenance
              AND tenant_id=request->>'tenant' AND workspace_id=(request->>'workspace')::uuid
              AND entity_kind=m->>'kind' AND to_jsonb(entity_id)=m->'target';
            IF NOT FOUND THEN RAISE EXCEPTION 'Metadata provenance missing' USING ERRCODE='23514'; END IF;

            -- Reserve before taking a native row lock, in the same order as changing writers.
            INSERT INTO structured_revision.metadata_operation_keys
                VALUES (p.tenant_id,p.workspace_id,request->>'actor',request->>'producer',
                    (request->>'operation')::uuid)
                ON CONFLICT DO NOTHING;
            IF NOT FOUND THEN
                SELECT * INTO result FROM public.flyquery_metadata_command_results WHERE tenant_id=p.tenant_id
                  AND workspace_id=p.workspace_id AND created_by=request->>'actor'
                      AND producer_kind=request->>'producer'
                  AND producer_operation_id=(request->>'operation')::uuid AND producer_ordinal=ordinal;
                IF NOT FOUND OR result.request_json IS DISTINCT FROM request
                   OR result.provenance_id IS DISTINCT FROM provenance
                THEN RAISE EXCEPTION 'Authoring operation changed' USING ERRCODE='23505'; END IF;
                RETURN result.result_json;
            END IF;
            CASE p.entity_kind
            WHEN 'glossary' THEN
                SELECT to_jsonb(t) INTO native_row FROM public.flyquery_glossary_terms t
                    WHERE t.id=p.entity_id
                    AND t.tenant_id=p.tenant_id AND t.workspace_id=p.workspace_id FOR SHARE;
                allowed_changes := ARRAY['definition','synonyms_json','tags_json','related_columns_json',
                    'related_metrics_json'];
            WHEN 'metric', 'dimension' THEN
                IF p.entity_kind='metric' THEN
                    SELECT to_jsonb(t) INTO native_row FROM public.flyquery_semantic_metrics t
                        WHERE t.id=p.entity_id
                        AND t.tenant_id=p.tenant_id AND t.workspace_id=p.workspace_id FOR SHARE;
                ELSE
                    SELECT to_jsonb(t) INTO native_row FROM public.flyquery_semantic_dimensions t
                        WHERE t.id=p.entity_id
                        AND t.tenant_id=p.tenant_id AND t.workspace_id=p.workspace_id FOR SHARE;
                END IF;
                allowed_changes := ARRAY['label','description','definition_yaml','status'];
                IF p.entity_kind='metric' THEN
                    allowed_changes := array_append(allowed_changes, 'metric_type');
                END IF;
            ELSE RAISE EXCEPTION 'Unsupported result kind' USING ERRCODE='23514';
            END CASE;
            inherited := jsonb_set(p.manifest_json,'{provenance_ids}',(
                SELECT jsonb_agg(value ORDER BY value COLLATE "C") FROM jsonb_array_elements_text(
                     p.manifest_json->'provenance_ids' || jsonb_build_array(p.id))));
            IF native_row->'source_provenance_id' IS DISTINCT FROM to_jsonb(p.id)
                OR p.payload_json IS DISTINCT FROM public.koinon_metadata_payload(p.entity_kind,native_row)
                OR inherited IS DISTINCT FROM request->'manifest'
                OR (m->>'prior_revision')::timestamptz IS DISTINCT FROM
                    (native_row->>'updated_at')::timestamptz
                OR (m->'changes') - allowed_changes<>'{}'
                OR EXISTS (SELECT FROM jsonb_each(m->'changes') c
                    WHERE native_row->c.key IS DISTINCT FROM c.value)
            THEN RAISE EXCEPTION 'Unchanged metadata precondition failed' USING ERRCODE='23514'; END IF;
            current_result := structured_revision.metadata_command_projection(p.entity_kind,native_row);
            SELECT result_json INTO original_result FROM structured_revision.metadata_command_results
             WHERE provenance_id=p.id AND NOT is_noop AND tenant_id=p.tenant_id
               AND workspace_id=p.workspace_id;
            IF FOUND AND original_result IS DISTINCT FROM current_result
            THEN RAISE EXCEPTION 'Original metadata result changed' USING ERRCODE='23514'; END IF;
            IF EXISTS (SELECT FROM public.flyquery_metadata_provenance WHERE tenant_id=p.tenant_id
                AND workspace_id=p.workspace_id AND created_by=request->>'actor'
                    AND producer_kind=request->>'producer'
                AND producer_operation_id=(request->>'operation')::uuid)
            THEN RAISE EXCEPTION 'Metadata operation already used' USING ERRCODE='23505'; END IF;
            INSERT INTO structured_revision.metadata_command_results
                (tenant_id,workspace_id,created_by,producer_kind,producer_operation_id,producer_ordinal,
                 producer_size,entity_kind,entity_id,provenance_id,is_noop,noop_request,
                     request_sha256,result_json)
            VALUES (p.tenant_id,p.workspace_id,request->>'actor',request->>'producer',
                (request->>'operation')::uuid,
                    0,1,p.entity_kind,p.entity_id,p.id,true,request,public.koinon_json_sha256(request),
                    current_result)
            RETURNING result_json INTO native_row;
            RETURN native_row;
        END $$;
        REVOKE ALL ON FUNCTION public.koinon_record_metadata_result(jsonb,integer,uuid) FROM PUBLIC;
    """)


def downgrade():
    raise RuntimeError("Preserve original metadata command results and repair forward.")
