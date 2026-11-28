# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Stage immutable external search generations before native promotion.

This expansion has no historical backfill. Route rows are provisioned by the
migration owner, with a fresh increasing revision for each new incarnation.
To withdraw a route, disable it. Retain all generations and native evidence.
"""

from alembic import op

revision = "0029_projection_journal"
down_revision = "0028_vector_publication"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        CREATE TABLE canon_revision.projection_routes (
            tenant_id text NOT NULL, workspace_id text NOT NULL,
            route_revision bigint NOT NULL CHECK (route_revision > 0),
            collection_incarnation text NOT NULL CHECK (length(collection_incarnation) BETWEEN 1 AND 256),
            enabled boolean NOT NULL DEFAULT false,
            PRIMARY KEY (tenant_id,workspace_id)
        );
        CREATE FUNCTION canon_revision.guard_projection_epoch() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            IF TG_OP='DELETE' OR (NEW.tenant_id,NEW.workspace_id) IS DISTINCT FROM
                (OLD.tenant_id,OLD.workspace_id) OR NEW.route_revision < OLD.route_revision
                OR (NEW.route_revision=OLD.route_revision AND
                    (NEW.collection_incarnation<>OLD.collection_incarnation OR (NEW.enabled AND NOT
                        OLD.enabled)))
            THEN RAISE EXCEPTION 'A replacement or re-enabled projection requires a fresh route revision'
                USING ERRCODE='23514'; END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER guard_projection_epoch BEFORE UPDATE OR DELETE ON canon_revision.projection_routes
            FOR EACH ROW EXECUTE FUNCTION canon_revision.guard_projection_epoch();

        CREATE TABLE canon_revision.projection_targets (
            generation_id uuid PRIMARY KEY,
            tenant_id text NOT NULL, workspace_id text NOT NULL, operation_id text NOT NULL, source_id
                text NOT NULL,
            target jsonb NOT NULL, payload text NOT NULL,
            source_incarnation bigint NOT NULL, expected_revision bigint NOT NULL,
            expected_set_revision bigint NOT NULL, promotion_tx xid8,
            state text NOT NULL DEFAULT 'prepared' CHECK (state IN ('prepared','failed','ready','retired')),
            fence bigint NOT NULL DEFAULT 0, attempts integer NOT NULL DEFAULT 0,
            lease_until timestamptz, retry_after timestamptz, verified_at timestamptz,
            UNIQUE (tenant_id,workspace_id,operation_id)
        );
        CREATE UNIQUE INDEX projection_active_source ON canon_revision.projection_targets
            (tenant_id,workspace_id,source_id) WHERE state='ready';

        CREATE TABLE canon_revision.projection_readers (
            lease_id uuid NOT NULL, generation_id uuid NOT NULL REFERENCES canon_revision.projection_targets,
            tenant_id text NOT NULL, workspace_id text NOT NULL, expires_at timestamptz NOT NULL,
            PRIMARY KEY (lease_id,generation_id)
        );
        CREATE INDEX projection_live_readers ON canon_revision.projection_readers(generation_id,expires_at);
        CREATE INDEX projection_expired_readers ON canon_revision.projection_readers(expires_at);
        CREATE FUNCTION canon_revision.projection_scope(t text,w text) RETURNS void
        LANGUAGE plpgsql STABLE SET search_path=pg_catalog AS $$
        BEGIN
            IF coalesce(t,'')='' OR coalesce(w,'')='' OR t IS DISTINCT FROM
                current_setting('app.tenant_id',true)
                OR w IS DISTINCT FROM current_setting('app.workspace_id',true)
            THEN RAISE EXCEPTION 'Projection scope does not match the transaction' USING ERRCODE='42501';
                END IF;
        END $$;
        CREATE FUNCTION canon_revision.projection_route(j jsonb) RETURNS boolean
        LANGUAGE plpgsql VOLATILE SET search_path=pg_catalog AS $$
        BEGIN
            PERFORM 1 FROM canon_revision.projection_routes
                WHERE (tenant_id,workspace_id,route_revision,collection_incarnation)=
                    (j->>'tenant_id',j->>'workspace_id',(j->>'route_revision')::bigint,
                        j->>'collection_incarnation')
                AND enabled FOR SHARE;
            RETURN FOUND;
        END $$;

        CREATE FUNCTION public.canon_projection_prepare(j jsonb, body text) RETURNS jsonb
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE previous canon_revision.projection_targets; root record; parsed jsonb; set_revision bigint;
        BEGIN
            PERFORM canon_revision.projection_scope(j->>'tenant_id',j->>'workspace_id');
            IF pg_catalog.octet_length(body)>134217728 OR body IS NULL THEN
                RAISE EXCEPTION 'Projection payload exceeds preparation limits' USING ERRCODE='22023'; END IF;
            parsed := body::jsonb;
            IF (j->>'schema_version')::int IS DISTINCT FROM 1 OR jsonb_typeof(parsed->'records') IS
                DISTINCT FROM 'array'
                OR (j->>'record_count')::int IS DISTINCT FROM jsonb_array_length(parsed->'records')
                OR (j->>'record_count')::int NOT BETWEEN 0 AND 65536
                OR coalesce(j->>'manifest_digest','') !~ '^[0-9a-f]{64}$'
                OR coalesce(j->>'descriptor_sha256','') !~ '^[0-9a-f]{64}$'
                OR coalesce(j->>'processor_revision','')='' OR coalesce(j->>'source_revision','')=''
                OR coalesce(j->>'extraction_id','')='' OR NOT j ?& ARRAY['expected_version_id',
                    'expected_extraction_id']
            THEN RAISE EXCEPTION 'Incomplete projection manifest' USING ERRCODE='22023'; END IF;

            IF (SELECT count(DISTINCT value->>'id') FROM jsonb_array_elements(parsed->'records')) <>
                jsonb_array_length(parsed->'records') THEN
                RAISE EXCEPTION 'Duplicate or missing projection record ID' USING ERRCODE='22023'; END IF;
            SELECT r.incarnation,r.revision INTO root FROM canon_revision.source_roots r
                JOIN public.canon_source_heads h USING(tenant_id,workspace_id,source_id)
                JOIN public.canon_source_versions v USING(tenant_id,workspace_id,source_id)
                WHERE (v.tenant_id,v.workspace_id,v.source_id,v.id,v.operation_id)=
                    (j->>'tenant_id',j->>'workspace_id',j->>'source_id',j->>'version_id',j->>'operation_id')
                AND v.guard_eligible
                AND v.source_publication_json->>'schema'='koinon.source-publication-binding.v1'
                AND (v.source_publication_json->>'attempt_id',
                    v.source_publication_json->>'descriptor_sha256')=
                    (j->>'attempt_id',j->>'descriptor_sha256')
                AND (h.version_id,h.extraction_id) IS NOT DISTINCT FROM
                    (j->>'expected_version_id',j->>'expected_extraction_id')
                AND (v.predecessor_id,v.expected_extraction_id) IS NOT DISTINCT FROM (h.version_id,
                    h.extraction_id)
                FOR SHARE OF r,h;
            IF NOT FOUND OR NOT canon_revision.projection_route(j) THEN
                RAISE EXCEPTION 'Stale projection admission or route' USING ERRCODE='23514'; END IF;
            PERFORM 1 FROM public.canon_workspaces w JOIN public.canon_embedding_sets e
                ON (e.tenant_id,e.workspace_id,e.id)=(w.tenant_id,w.id,w.active_embedding_set_id)
                WHERE (w.tenant_id,w.id,e.id,e.dimensions,e.provider||':'||e.model)=
                    (j->>'tenant_id',j->>'workspace_id',j->>'embedding_set_id',(j->>'dimensions')::int,
                        j->>'embedding_model')
                AND e.status='active' FOR SHARE OF w,e;
            IF NOT FOUND THEN RAISE EXCEPTION 'Stale projection embedding set' USING ERRCODE='23514'; END IF;
            INSERT INTO canon_revision.vector_scopes(tenant_id,workspace_id,active_set_id)
                VALUES(j->>'tenant_id',j->>'workspace_id',j->>'embedding_set_id') ON CONFLICT DO NOTHING;
            SELECT revision INTO STRICT set_revision FROM canon_revision.vector_scopes
                WHERE (tenant_id,workspace_id,active_set_id)=(j->>'tenant_id',j->>'workspace_id',
                    j->>'embedding_set_id')
                FOR SHARE;
            INSERT INTO canon_revision.projection_targets(generation_id,tenant_id,workspace_id,
                operation_id,source_id,
                target,payload,source_incarnation,expected_revision,expected_set_revision)
                VALUES((j->>'generation_id')::uuid,j->>'tenant_id',j->>'workspace_id',j->>'operation_id',
                    j->>'source_id',
                    j,body,root.incarnation,root.revision,set_revision) ON CONFLICT (tenant_id,
                        workspace_id,operation_id) DO NOTHING;
            IF NOT FOUND THEN
                SELECT * INTO STRICT previous FROM canon_revision.projection_targets
                    WHERE (tenant_id,workspace_id,operation_id)=(j->>'tenant_id',j->>'workspace_id',
                        j->>'operation_id');
                IF previous.target IS DISTINCT FROM j OR previous.payload IS DISTINCT FROM body THEN
                    RAISE EXCEPTION 'Projection operation already has a different immutable payload' USING
                        ERRCODE='23514';
                END IF;
            END IF;
            RETURN j;
        END $$;
        CREATE FUNCTION public.canon_projection_lookup(t text,w text,o text) RETURNS jsonb
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            PERFORM canon_revision.projection_scope(t,w);
            RETURN (SELECT jsonb_build_object('target',target,'payload',payload,'state',
                CASE WHEN state='prepared' AND attempts>=12 AND lease_until<=statement_timestamp()
                    THEN 'failed' ELSE state END)
                FROM canon_revision.projection_targets WHERE (tenant_id,workspace_id,operation_id)=(t,w,o));
        END $$;
        CREATE FUNCTION public.canon_projection_claim(j jsonb,seconds integer) RETURNS bigint
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE token bigint;
        BEGIN
            PERFORM canon_revision.projection_scope(j->>'tenant_id',j->>'workspace_id');
            IF seconds IS NULL OR seconds NOT BETWEEN 1 AND 3600 THEN
                RAISE EXCEPTION 'Invalid projection lease duration' USING ERRCODE='22023'; END IF;
            IF NOT canon_revision.projection_route(j) THEN RETURN NULL; END IF;
            UPDATE canon_revision.projection_targets SET fence=fence+1,attempts=attempts+1,
                lease_until=clock_timestamp()+make_interval(secs=>seconds),retry_after=NULL
                WHERE generation_id=(j->>'generation_id')::uuid AND target=j AND state='prepared' AND
                    attempts<12
                AND (lease_until IS NULL OR lease_until<=clock_timestamp())
                AND (retry_after IS NULL OR retry_after<=clock_timestamp()) RETURNING fence INTO token;
            RETURN token;
        END $$;
        CREATE FUNCTION public.canon_projection_fail(j jsonb,token bigint,seconds integer) RETURNS boolean
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            PERFORM canon_revision.projection_scope(j->>'tenant_id',j->>'workspace_id');
            IF seconds NOT BETWEEN 1 AND 86400 THEN RAISE EXCEPTION 'Invalid projection retry interval'
                USING ERRCODE='22023'; END IF;
            UPDATE canon_revision.projection_targets SET lease_until=NULL,
                state=CASE WHEN seconds IS NULL OR attempts>=12 THEN 'failed' ELSE 'prepared' END,
                retry_after=clock_timestamp()+make_interval(secs=>seconds)
                WHERE generation_id=(j->>'generation_id')::uuid AND target=j AND state='prepared'
                AND fence=token AND lease_until>clock_timestamp();
            RETURN FOUND;
        END $$;
    """)
    _activation()


def _activation() -> None:
    op.execute("""
        CREATE FUNCTION public.canon_projection_ready(j jsonb) RETURNS boolean
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            PERFORM canon_revision.projection_scope(j->>'tenant_id',j->>'workspace_id');
            IF NOT canon_revision.projection_route(j) THEN RETURN false; END IF;
            IF NOT canon_revision.hold_promotion(j->>'tenant_id',j->>'workspace_id',j->>'source_id',
                j->>'operation_id',
                j->>'attempt_id',j->>'descriptor_sha256',j->>'version_id',j->>'extraction_id') THEN RETURN
                    false; END IF;
            PERFORM 1 FROM canon_revision.projection_targets WHERE generation_id=(j->>'generation_id')::uuid
                AND target=j AND state='ready' FOR SHARE;
            RETURN FOUND;
        END $$;

        CREATE FUNCTION public.canon_projection_begin(j jsonb,token bigint) RETURNS void
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE current_root record; current_set bigint;
        BEGIN
            PERFORM canon_revision.projection_scope(j->>'tenant_id',j->>'workspace_id');
            SELECT r.incarnation,r.revision INTO current_root FROM canon_revision.source_roots r
                JOIN public.canon_source_heads h USING(tenant_id,workspace_id,source_id)
                WHERE (r.tenant_id,r.workspace_id,r.source_id)=(j->>'tenant_id',j->>'workspace_id',
                    j->>'source_id')
                AND (h.version_id,h.extraction_id) IS NOT DISTINCT FROM
                    (j->>'expected_version_id',j->>'expected_extraction_id') FOR UPDATE OF r,h;
            IF NOT FOUND OR NOT canon_revision.projection_route(j) THEN
                RAISE EXCEPTION 'Stale projection predecessor or route' USING ERRCODE='23514'; END IF;
            SELECT revision INTO current_set FROM canon_revision.vector_scopes
                WHERE (tenant_id,workspace_id,active_set_id)=(j->>'tenant_id',j->>'workspace_id',
                    j->>'embedding_set_id')
                FOR SHARE;
            UPDATE canon_revision.projection_targets SET promotion_tx=pg_current_xact_id()
                WHERE generation_id=(j->>'generation_id')::uuid AND target=j AND state='prepared' AND
                    fence=token
                AND lease_until>clock_timestamp() AND source_incarnation=current_root.incarnation
                AND expected_revision=current_root.revision AND expected_set_revision=current_set;
            IF NOT FOUND THEN RAISE EXCEPTION 'Projection fence or preparation is stale' USING
                ERRCODE='23514'; END IF;
        END $$;
        CREATE FUNCTION public.canon_projection_activate(j jsonb,token bigint,digest text,n integer)
            RETURNS void
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE candidate canon_revision.projection_targets; actual integer; matched integer;
        BEGIN
            PERFORM canon_revision.projection_scope(j->>'tenant_id',j->>'workspace_id');
            IF digest IS DISTINCT FROM j->>'manifest_digest' OR n IS DISTINCT FROM (j->>'record_count')::int
                OR NOT canon_revision.projection_route(j) THEN
                RAISE EXCEPTION 'Projection verification or route mismatch' USING ERRCODE='23514'; END IF;
            IF NOT canon_revision.hold_promotion(j->>'tenant_id',j->>'workspace_id',j->>'source_id',
                j->>'operation_id',
                j->>'attempt_id',j->>'descriptor_sha256',j->>'version_id',j->>'extraction_id') THEN
                RAISE EXCEPTION 'Current native promotion is required' USING ERRCODE='23514'; END IF;
            SELECT * INTO candidate FROM canon_revision.projection_targets
                WHERE generation_id=(j->>'generation_id')::uuid AND target=j AND state='prepared'
                AND fence=token AND lease_until>clock_timestamp() AND promotion_tx=pg_current_xact_id()
                    FOR UPDATE;
            IF NOT FOUND THEN RAISE EXCEPTION 'Projection lease expired or superseded' USING
                ERRCODE='23514'; END IF;
            PERFORM 1 FROM canon_revision.source_roots r JOIN canon_revision.promotions p USING(tenant_id,
                workspace_id,source_id)
                WHERE (p.tenant_id,p.workspace_id,p.operation_id,p.vector_set_id,r.incarnation)=
                    (candidate.tenant_id,candidate.workspace_id,candidate.operation_id,
                        j->>'embedding_set_id',candidate.source_incarnation)
                AND r.head_transaction=pg_current_xact_id();
            IF NOT FOUND THEN RAISE EXCEPTION 'Projection must commit with its exact native promotion'
                USING ERRCODE='23514'; END IF;
            WITH records AS (
                SELECT row.* FROM jsonb_to_recordset(candidate.payload::jsonb->'records')
                    AS row(id text,text text,metadata jsonb,embedding jsonb)
            )
            SELECT count(*),count(v.id) INTO actual,matched FROM public.canon_chunks c
                LEFT JOIN records r ON r.id=c.id
                LEFT JOIN public.canon_chunk_vectors v ON (v.id,v.set_id)=(c.id,j->>'embedding_set_id')
                    AND v.namespace='t/'||candidate.tenant_id||'/w/'||candidate.workspace_id
                    AND v.model=j->>'embedding_model' AND v.dim=(j->>'dimensions')::int
                    AND v.text=r.text AND v.metadata::jsonb=r.metadata
                    AND v.embedding::real[]=r.embedding::text::public.vector::real[]
                WHERE (c.tenant_id,c.workspace_id,c.source_id)=(candidate.tenant_id,
                    candidate.workspace_id,candidate.source_id);
            IF actual<>n OR matched<>n THEN RAISE EXCEPTION
                'Canonical vectors differ from verified projection'
                USING ERRCODE='23514'; END IF;
            UPDATE canon_revision.projection_targets SET state='retired'
                WHERE (tenant_id,workspace_id,source_id)=(candidate.tenant_id,candidate.workspace_id,
                    candidate.source_id)
                AND state='ready';
            UPDATE canon_revision.projection_targets SET state='ready',verified_at=clock_timestamp(),
                lease_until=NULL
                WHERE generation_id=candidate.generation_id AND lease_until>clock_timestamp();
            IF NOT FOUND THEN RAISE EXCEPTION 'Projection lease expired' USING ERRCODE='23514'; END IF;
        END $$;

        CREATE FUNCTION canon_revision.require_projection_activation() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            IF EXISTS(SELECT 1 FROM canon_revision.projection_targets
                WHERE (tenant_id,workspace_id,operation_id)=(NEW.tenant_id,NEW.workspace_id,NEW.operation_id)
                AND state<>'ready') THEN
                RAISE EXCEPTION 'Prepared projection must commit with its native promotion' USING
                    ERRCODE='23514';
            END IF;
            RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER require_projection_activation AFTER INSERT ON canon_revision.promotions
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION
                canon_revision.require_projection_activation();
    """)
    _read_leases()
    for signature in (
        "canon_revision.guard_projection_epoch()",
        "canon_revision.projection_scope(text,text)",
        "canon_revision.projection_route(jsonb)",
        "canon_revision.require_projection_activation()",
        "public.canon_projection_prepare(jsonb,text)",
        "public.canon_projection_lookup(text,text,text)",
        "public.canon_projection_claim(jsonb,integer)",
        "public.canon_projection_fail(jsonb,bigint,integer)",
        "public.canon_projection_pin(text,text,text[],bigint,text,integer)",
        "public.canon_projection_pin_valid(text,text,uuid)",
        "public.canon_projection_release(text,text,uuid)",
        "public.canon_projection_begin(jsonb,bigint)",
        "public.canon_projection_ready(jsonb)",
        "public.canon_projection_activate(jsonb,bigint,text,integer)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")


def _read_leases() -> None:
    op.execute("""
        CREATE FUNCTION public.canon_projection_pin(t text,w text,sources text[],epoch bigint,inc text,
            seconds integer)
        RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE lease uuid := gen_random_uuid(); expiry timestamptz; selected jsonb; number integer;
        BEGIN
            PERFORM canon_revision.projection_scope(t,w);
            IF cardinality(sources) IS NULL OR cardinality(sources) NOT BETWEEN 1 AND 10000
                OR array_ndims(sources)<>1 OR array_position(sources,NULL) IS NOT NULL
                OR seconds IS NULL OR seconds NOT BETWEEN 1 AND 300 THEN
                RAISE EXCEPTION 'Invalid projection read limits' USING ERRCODE='22023'; END IF;
            -- The caller supplies currently authorized, published source IDs. Every source must resolve.
            -- Acquire source locks in deterministic order before referencing its current active generation.
            PERFORM 1 FROM canon_revision.source_roots
                WHERE tenant_id=t AND workspace_id=w AND source_id=ANY(sources) ORDER BY source_id FOR SHARE;
            GET DIAGNOSTICS number=ROW_COUNT;
            IF number<>cardinality(sources) THEN
                RAISE EXCEPTION 'Search projection unavailable' USING ERRCODE='55000'; END IF;
            expiry := clock_timestamp()+make_interval(secs=>seconds);
            WITH eligible AS MATERIALIZED (
                SELECT generation_id,target,source_id FROM canon_revision.projection_targets
                WHERE tenant_id=t AND workspace_id=w AND source_id=ANY(sources) AND state='ready'
                AND (target->>'route_revision')::bigint=epoch AND target->>'collection_incarnation'=inc
                AND public.canon_projection_ready(target)
            ), pinned AS (
                INSERT INTO canon_revision.projection_readers(lease_id,generation_id,tenant_id,
                    workspace_id,expires_at)
                    SELECT lease,generation_id,t,w,expiry FROM eligible RETURNING generation_id
            )
            SELECT jsonb_agg(e.target ORDER BY e.source_id),count(*) INTO selected,number
                FROM eligible e JOIN pinned USING(generation_id);
            IF number<>cardinality(sources) OR expiry<=clock_timestamp() THEN
                RAISE EXCEPTION 'Search projection unavailable' USING ERRCODE='55000'; END IF;
            RETURN jsonb_build_object('lease_id',lease,'targets',selected);
        END $$;

        CREATE FUNCTION public.canon_projection_pin_valid(t text,w text,lease uuid) RETURNS boolean
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE result boolean;
        BEGIN
            PERFORM canon_revision.projection_scope(t,w);
            SELECT bool_and(r.expires_at>clock_timestamp() AND public.canon_projection_ready(p.target))
                INTO result FROM canon_revision.projection_readers r
                JOIN canon_revision.projection_targets p USING(generation_id)
                WHERE r.lease_id=lease AND r.tenant_id=t AND r.workspace_id=w;
            RETURN coalesce(result,false);
        END $$;
        CREATE FUNCTION public.canon_projection_release(t text,w text,lease uuid) RETURNS boolean
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            PERFORM canon_revision.projection_scope(t,w);
            DELETE FROM canon_revision.projection_readers WHERE lease_id=lease AND tenant_id=t AND
                workspace_id=w;
            RETURN FOUND;
        END $$;
    """)


def downgrade() -> None:
    raise RuntimeError("Disable the projection route and retain replay evidence; apply a forward fix")
