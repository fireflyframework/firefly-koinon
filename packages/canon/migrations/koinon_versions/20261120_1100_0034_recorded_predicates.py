# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Persist reference-specific quote predicates and track document content changes."""

from alembic import op

revision = "0034_recorded_predicates"
down_revision = "0033_deleted_projection"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    op.execute("""
        CREATE TABLE canon_revision.predicate_store (
            singleton boolean PRIMARY KEY CHECK (singleton), installation uuid NOT NULL,
            truncations bigint NOT NULL DEFAULT 0
        );
        INSERT INTO canon_revision.predicate_store(singleton,installation) VALUES(true,gen_random_uuid());
        CREATE TABLE canon_revision.document_content_epochs (
            tenant_id text NOT NULL, workspace_id text NOT NULL,
            source_id text NOT NULL, epoch bigint NOT NULL,
            PRIMARY KEY(tenant_id,workspace_id,source_id)
        );
        CREATE TABLE canon_revision.document_predicates (
            tenant_id text NOT NULL,workspace_id text NOT NULL,occurrence_key text NOT NULL,
            source_id text NOT NULL,chunk_id text,quote_sha256 text,quote_octets integer,
            chunk_sha256 text,quote_matches boolean,
            CHECK (occurrence_key ~ '^[0-9a-f]{64}$' AND
                (quote_sha256 IS NULL)=(quote_octets IS NULL) AND
                (quote_sha256 IS NULL OR quote_sha256 ~ '^[0-9a-f]{64}$') AND
                (quote_octets IS NULL OR quote_octets BETWEEN 0 AND 32000)),
            PRIMARY KEY(tenant_id,workspace_id,occurrence_key)
        );
        CREATE FUNCTION public.canon_recorded_installation() RETURNS uuid
            LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
                SELECT installation FROM canon_revision.predicate_store WHERE singleton $$;
        REVOKE ALL ON FUNCTION public.canon_recorded_installation() FROM PUBLIC;
        CREATE FUNCTION canon_revision.preserve_document_predicates() RETURNS trigger
            LANGUAGE plpgsql SET search_path=pg_catalog AS $$
            BEGIN RAISE EXCEPTION 'Recorded document predicates are immutable' USING ERRCODE='55000'; END $$;
        REVOKE ALL ON FUNCTION canon_revision.preserve_document_predicates() FROM PUBLIC;
        CREATE TRIGGER immutable_predicates BEFORE UPDATE OR DELETE OR TRUNCATE
            ON canon_revision.document_predicates FOR EACH STATEMENT
            EXECUTE FUNCTION canon_revision.preserve_document_predicates();
        CREATE FUNCTION canon_revision.predicate_truncate() RETURNS trigger
            LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
            BEGIN UPDATE canon_revision.predicate_store SET truncations=truncations+1; RETURN NULL; END $$;
        REVOKE ALL ON FUNCTION canon_revision.predicate_truncate() FROM PUBLIC;
    """)
    # Transition tables increment one monotonic counter per affected scope, including moves and reversals.
    source_relations = (
        "canon_chunks", "canon_source_heads", "canon_source_versions", "canon_source_extractions",
        "canon_source_parts", "canon_source_artifacts",
        "canon_source_transform_steps", "canon_source_lineage_events",
    )
    for relation, source in (("canon_sources", "id"), *((name, "source_id") for name in source_relations)):
        for operation, tables, trigger_refs in (
            ("insert", ("new_rows",), "NEW TABLE AS new_rows"),
            ("delete", ("old_rows",), "OLD TABLE AS old_rows"),
            ("update", ("old_rows", "new_rows"), "OLD TABLE AS old_rows NEW TABLE AS new_rows"),
        ):
            keys = " UNION ".join(
                f"SELECT tenant_id,workspace_id,{source} AS source_id FROM {t}" for t in tables
            )
            function = f"canon_revision.predicate_{relation}_{operation}"
            op.execute(f"""
                CREATE FUNCTION {function}() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
                SET search_path=pg_catalog AS $$
                BEGIN
                    INSERT INTO canon_revision.document_content_epochs AS e
                        (tenant_id,workspace_id,source_id,epoch)
                    SELECT DISTINCT tenant_id,workspace_id,source_id,1 FROM ({keys}) k
                    ORDER BY tenant_id,workspace_id,source_id
                    ON CONFLICT(tenant_id,workspace_id,source_id) DO UPDATE SET epoch=e.epoch+1;
                    RETURN NULL;
                END $$;
                REVOKE ALL ON FUNCTION {function}() FROM PUBLIC;
                CREATE TRIGGER recorded_predicate_{operation} AFTER {operation} ON public.{relation}
                REFERENCING {trigger_refs} FOR EACH STATEMENT EXECUTE FUNCTION {function}();
            """)
        op.execute(f"""CREATE TRIGGER recorded_predicate_truncate AFTER TRUNCATE ON public.{relation}
            FOR EACH STATEMENT EXECUTE FUNCTION canon_revision.predicate_truncate()""")
    op.execute("""
        CREATE FUNCTION public.canon_recorded_part_state(t text,w text,s text,v text,e text,p text)
            RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
            SELECT jsonb_build_object('installation',store.installation,'workspace',w,'source',s,
                'epoch',coalesce(ep.epoch,0),'truncations',store.truncations,
                'sha256',part.sha256,'page',part.page,'version',version.id,
                'extraction',extraction.id,'part',part.id)
            FROM public.canon_sources src
            JOIN public.canon_source_heads head ON (head.tenant_id,head.workspace_id,head.source_id)=(t,w,s)
            JOIN public.canon_source_versions version ON (version.tenant_id,version.workspace_id,
                version.source_id,
                version.id)=(t,w,s,v)
            JOIN public.canon_source_extractions extraction ON (extraction.tenant_id,extraction.workspace_id,
                extraction.source_id,extraction.version_id,extraction.id)=(t,w,s,v,e)
            JOIN public.canon_source_parts part ON (part.tenant_id,part.workspace_id,part.source_id,
                part.extraction_id,part.id)=(t,w,s,e,p)
            CROSS JOIN canon_revision.predicate_store store
            LEFT JOIN canon_revision.document_content_epochs ep ON (ep.tenant_id,ep.workspace_id,ep.source_id)
                =(t,w,s)
            WHERE (src.tenant_id,src.workspace_id,src.id)=(t,w,s) AND part.kind IN ('page','chunk')
                AND part.sha256 ~ '^[0-9a-f]{64}$' AND part.page>0
                AND current_setting('app.tenant_id',true)=t AND current_setting('app.workspace_id',true)=w $$;
        REVOKE ALL ON FUNCTION public.canon_recorded_part_state(text,text,text,text,text,text) FROM PUBLIC;
        CREATE FUNCTION canon_revision.recorded_document_inputs(t text,w text,inputs jsonb,capturing boolean)
        RETURNS TABLE(pos integer,key text,src text,chunk text,qhash text,qbytes integer,found boolean,
            revision text,epoch bigint,chunk_hash text,matched boolean)
        LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
        WITH req AS MATERIALIZED (
            SELECT o::integer AS pos, x->>'key' AS key,x->>'source' AS src,x->>'chunk' AS chunk,
                x->>'quote' AS quote,x->>'qhash' AS qhash,(x->>'qbytes')::integer AS qbytes FROM
                jsonb_array_elements(inputs) WITH ORDINALITY a(x,o)
            WHERE jsonb_typeof(x)='object' AND (x->>'key') ~ '^[0-9a-f]{64}$'
                AND char_length(x->>'source') BETWEEN 1 AND 64
                AND (x->>'chunk' IS NULL OR char_length(x->>'chunk') BETWEEN 1 AND 64)
                AND (CASE WHEN capturing THEN (x->>'quote' IS NULL AND x->>'qhash' IS NULL
                            AND x->>'qbytes' IS NULL)
                        OR (jsonb_typeof(x->'quote')='string' AND char_length(x->>'quote')<=8000
                            AND octet_length(x->>'quote')=(x->>'qbytes')::integer
                            AND encode(sha256(convert_to(x->>'quote','UTF8')),'hex')=x->>'qhash')
                     ELSE NOT x ? 'quote' END)
        ), material AS MATERIALIZED (
            SELECT r.*,s.id AS found_id,s.metadata_json,s.content_sha256,
                   c.content,c.source_id AS chunk_source,
                   coalesce(e.epoch,0) AS epoch
            FROM req r LEFT JOIN public.canon_sources s ON (s.tenant_id,s.workspace_id,s.id)=(t,w,r.src)
            LEFT JOIN public.canon_chunks c ON (c.tenant_id,c.workspace_id,c.id)=(t,w,r.chunk)
                AND s.id IS NOT NULL
            LEFT JOIN canon_revision.document_content_epochs e
                ON (e.tenant_id,e.workspace_id,e.source_id)=(t,w,r.src)
        ), limits AS MATERIALIZED (
            SELECT coalesce(sum(coalesce(octet_length(content),0)
                     +coalesce(octet_length(metadata_json::text),0)
                     +coalesce(octet_length(quote),0)),0)<=33554432 AS ok FROM material
        )
        SELECT pos,key,src,chunk,qhash,qbytes,found_id IS NOT NULL,
            coalesce(nullif(metadata_json#>>'{_persisted_original,sha256}',''),content_sha256),epoch,
            CASE WHEN content IS NOT NULL THEN encode(sha256(convert_to(content,'UTF8')),'hex') END,
            CASE WHEN quote IS NOT NULL AND content IS NOT NULL THEN strpos(content,quote)>0 END
        FROM material WHERE (SELECT ok FROM limits) AND (chunk_source IS NULL OR chunk_source=src)
            AND (coalesce(nullif(metadata_json#>>'{_persisted_original,sha256}',''),content_sha256)
                    IS NULL OR coalesce(nullif(metadata_json#>>'{_persisted_original,sha256}',''),
                    content_sha256)
                    ~ '^[0-9a-f]{64}$')
            AND (metadata_json#>'{_persisted_original,sha256}' IS NULL OR
                json_typeof(metadata_json#>'{_persisted_original,sha256}') IN ('null','string'))
        ORDER BY pos $$;
        REVOKE ALL ON FUNCTION canon_revision.recorded_document_inputs(text,text,jsonb,boolean) FROM PUBLIC;
    """)
    for operation in ("capture", "compare"):
        capturing = operation == "capture"
        prepare = (
            """
            INSERT INTO canon_revision.document_predicates(
                tenant_id,workspace_id,occurrence_key,source_id,chunk_id,
                quote_sha256,quote_octets,chunk_sha256,quote_matches)
            SELECT t,w,i.key,i.src,i.chunk,i.qhash,i.qbytes,i.chunk_hash,i.matched FROM
                jsonb_to_recordset(observations) i(key text,src text,chunk text,qhash text,qbytes integer,
                    chunk_hash text,matched boolean,found boolean)
            WHERE i.found ORDER BY i.key ON CONFLICT DO NOTHING;
        """
            if capturing
            else ""
        )
        op.execute(f"""
            CREATE FUNCTION public.canon_{operation}_recorded_predicates(t text,w text,inputs jsonb)
            RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
            DECLARE observed integer; observations jsonb; output jsonb;
            BEGIN
                IF t IS NULL OR w IS NULL OR t IS DISTINCT FROM current_setting('app.tenant_id',true)
                    OR w IS DISTINCT FROM current_setting('app.workspace_id',true)
                    OR jsonb_typeof(inputs) IS DISTINCT FROM 'array' OR jsonb_array_length(inputs)>500
                    OR octet_length(inputs::text)>4194304 THEN
                    RAISE EXCEPTION 'Invalid document predicate scope or bound' USING ERRCODE='22023';
                END IF;
                SELECT coalesce(jsonb_agg(to_jsonb(i) ORDER BY i.pos),'[]'),count(DISTINCT i.key)
                    INTO observations,observed FROM canon_revision.recorded_document_inputs(
                        t,w,inputs,{str(capturing).lower()}) i;
                IF observed<>jsonb_array_length(inputs) THEN
                    RAISE EXCEPTION 'Incomplete document predicate batch' USING ERRCODE='22023';
                END IF;
                {prepare}
                SELECT coalesce(jsonb_agg(jsonb_build_object('key',i.key,'database',current_database(),
                    'installation',s.installation,'truncations',s.truncations,'epoch',i.epoch,'found',i.found,
                    'revision',i.revision,'chunk_sha256',i.chunk_hash,'original_chunk_sha256',p.chunk_sha256,
                    'matches',p.quote_matches) ORDER BY i.pos),'[]') INTO output
                FROM jsonb_to_recordset(observations) i(pos integer,key text,src text,chunk text,qhash text,
                    qbytes integer,epoch bigint,found boolean,revision text,chunk_hash text,matched boolean)
                JOIN canon_revision.document_predicates p ON (p.tenant_id,p.workspace_id,p.occurrence_key,
                    p.source_id)=(t,w,i.key,i.src) AND p.chunk_id IS NOT DISTINCT FROM i.chunk
                    AND p.quote_sha256 IS NOT DISTINCT FROM i.qhash
                    AND p.quote_octets IS NOT DISTINCT FROM i.qbytes
                CROSS JOIN canon_revision.predicate_store s;
                IF jsonb_array_length(output)<>observed THEN
                    RAISE EXCEPTION 'Document predicate originals unavailable' USING ERRCODE='22023';
                END IF;
                RETURN output;
            END $$;
            REVOKE ALL ON FUNCTION public.canon_{operation}_recorded_predicates(text,text,jsonb) FROM PUBLIC;
        """)


def downgrade():
    raise RuntimeError("Repair forward to retain original source predicate evidence")
