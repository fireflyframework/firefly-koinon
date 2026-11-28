# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Keep paused folder compatibility receipts across worker and browser restarts.

Apply with the migration owner before provisioning the new process functions.
The existing synchronous path continues to work. On rollback, run the earlier
application and retain the private audit records. Repair this schema forward.
"""

import sqlalchemy as sa
from alembic import op

revision = "koinon_0094_paused_operation"
down_revision = "koinon_0093_first_replacement"


def _function(signature, returns, body, *, strict=True):
    # Create and revoke within the migration transaction, before any role refresh.
    op.execute(f"""
        CREATE FUNCTION koinon_adoption.{signature} RETURNS {returns}
        LANGUAGE plpgsql {"STRICT" if strict else ""} SECURITY DEFINER
        SET search_path=pg_catalog SET app.tenant_id='' SET app.workspace_id=''
        SET lock_timeout='2s' AS $fn$ {body} $fn$;
        REVOKE ALL ON FUNCTION koinon_adoption.{signature} FROM PUBLIC;
    """)


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("""
        CREATE TABLE koinon_adoption.operation_epochs(
            tenant_id text NOT NULL, mapping_id text NOT NULL, generation bigint NOT NULL,
            PRIMARY KEY(tenant_id,mapping_id)
        );
        CREATE TABLE koinon_adoption.operations(
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id text NOT NULL, owner_id text NOT NULL,
            mapping_id text NOT NULL, client_key uuid NOT NULL, session_hash text NOT NULL,
            validation_id uuid NOT NULL, initial_validation uuid NOT NULL, validated_request text NOT NULL, authority_sha256 text NOT NULL, manifest_sha256 text NOT NULL,
            baseline jsonb NOT NULL, request jsonb NOT NULL, population_epoch bigint NOT NULL,
            scan_bound integer NOT NULL CHECK(scan_bound BETWEEN 1 AND 1000000),
            state text NOT NULL DEFAULT 'enumerating' CHECK(state IN ('enumerating','verifying','ready','applied','needs_review',
                'access_required','canceled','expired')), inspected integer NOT NULL DEFAULT 0,
            cursor_id text, total integer NOT NULL DEFAULT 0, verified integer NOT NULL DEFAULT 0,
            manifest_digest text NOT NULL DEFAULT repeat('0',64), sealed boolean NOT NULL DEFAULT false,
            issue text, failed_id text, applied_validation uuid, applied_tx xid8,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(), expires_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp(), dispatched_at timestamptz,
            CHECK(verified BETWEEN 0 AND total AND total BETWEEN 0 AND inspected),
            CHECK(state<>'ready' OR (sealed AND verified=total)),
            UNIQUE(tenant_id,owner_id,mapping_id,client_key),
            FOREIGN KEY(tenant_id,mapping_id) REFERENCES koinon_adoption.operation_epochs
        );
        CREATE TABLE koinon_adoption.operation_tenants(
            tenant_id text PRIMARY KEY, active integer NOT NULL CHECK(active>=0),
            last_dispatched timestamptz NOT NULL DEFAULT '-infinity'
        );
        CREATE INDEX operation_tenant_turn ON koinon_adoption.operation_tenants(last_dispatched,tenant_id) WHERE active>0;
        CREATE UNIQUE INDEX operation_active_mapping ON koinon_adoption.operations(tenant_id,mapping_id)
            WHERE state IN ('enumerating','verifying','ready');
        CREATE INDEX operation_active_owner ON koinon_adoption.operations(tenant_id,owner_id,expires_at)
            WHERE state IN ('enumerating','verifying','ready');
        CREATE INDEX operation_dispatch ON koinon_adoption.operations
            (tenant_id,dispatched_at NULLS FIRST,id) WHERE state IN ('enumerating','verifying');
        CREATE TABLE koinon_adoption.operation_items(
            operation_id uuid NOT NULL REFERENCES koinon_adoption.operations, object_id text NOT NULL,
            attempts smallint NOT NULL DEFAULT 0, token bigint NOT NULL DEFAULT 0,
            available_at timestamptz NOT NULL DEFAULT '-infinity', verified boolean NOT NULL DEFAULT false,
            PRIMARY KEY(operation_id,object_id)
        );
        CREATE INDEX operation_pending ON koinon_adoption.operation_items(operation_id,available_at,object_id)
            WHERE NOT verified;
        CREATE TABLE koinon_adoption.operation_slots(
            slot smallint PRIMARY KEY CHECK(slot IN (1,2)), operation_id uuid, object_id text,
            token bigint, issued_at timestamptz, expires_at timestamptz NOT NULL DEFAULT '-infinity',
            FOREIGN KEY(operation_id,object_id) REFERENCES koinon_adoption.operation_items MATCH FULL
        );
        INSERT INTO koinon_adoption.operation_slots(slot) VALUES(1),(2);
        CREATE TABLE koinon_adoption.operation_receipts(
            operation_id uuid NOT NULL, object_id text NOT NULL, token bigint NOT NULL,
            candidate jsonb NOT NULL, stamp jsonb NOT NULL, complete_id text NOT NULL, complete_sha text NOT NULL,
            remote_sha text NOT NULL, remote_size bigint NOT NULL, observed_at timestamptz NOT NULL,
            recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(operation_id,object_id), FOREIGN KEY(operation_id,object_id)
                REFERENCES koinon_adoption.operation_items
        );
        CREATE TABLE koinon_adoption.operation_sessions(
            operation_id uuid NOT NULL REFERENCES koinon_adoption.operations,
            validation_id uuid NOT NULL, previous_hash text NOT NULL, new_hash text NOT NULL,
            rebound_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(operation_id,validation_id)
        );
        REVOKE ALL ON koinon_adoption.operation_epochs,koinon_adoption.operations,koinon_adoption.operation_items,
            koinon_adoption.operation_slots,koinon_adoption.operation_receipts,koinon_adoption.operation_sessions,
            koinon_adoption.operation_tenants
            FROM PUBLIC;
    """)
    _function(
        "operation_queue_membership()",
        "trigger",
        """
        DECLARE entering boolean:=NEW.state IN ('enumerating','verifying'); leaving boolean:=false;
        BEGIN
            IF TG_OP='UPDATE' THEN leaving:=OLD.state IN ('enumerating','verifying'); END IF;
            IF entering AND NOT leaving THEN
                INSERT INTO koinon_adoption.operation_tenants AS q(tenant_id,active) VALUES(NEW.tenant_id,1)
                    ON CONFLICT(tenant_id) DO UPDATE SET active=q.active+1;
            ELSIF leaving AND NOT entering THEN
                UPDATE koinon_adoption.operation_tenants SET active=active-1 WHERE tenant_id=NEW.tenant_id;
            END IF;
            RETURN NULL;
        END
    """,
    )
    op.execute("""CREATE TRIGGER operation_queue_membership AFTER INSERT OR UPDATE OF state ON koinon_adoption.operations
        FOR EACH ROW EXECUTE FUNCTION koinon_adoption.operation_queue_membership()""")
    for relation in ("operation_receipts", "operation_sessions"):
        op.execute(f"""CREATE TRIGGER immutable_operation_evidence BEFORE UPDATE OR DELETE OR TRUNCATE
            ON koinon_adoption.{relation} FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_reject_original_rewrite()""")
    _population_guards()
    _operation_lifecycle()
    _enumeration_and_claims()
    _verification()
    _finalization()


def _population_guards():
    # Only legacy mappings can enter this operation. Current folder writers avoid the
    # extra counter write, and batched legacy writes bump once per mapping.
    _function(
        "operation_mapping_removed()",
        "trigger",
        """
        BEGIN
            UPDATE koinon_adoption.operation_epochs e SET generation=e.generation+1
                FROM old_mappings m WHERE (e.tenant_id,e.mapping_id)=(m.tenant_id,m.id);
            RETURN NULL;
        END
    """,
    )
    op.execute("""CREATE TRIGGER operation_mapping_removed AFTER DELETE ON public.koinon_content_mappings
        REFERENCING OLD TABLE AS old_mappings FOR EACH STATEMENT EXECUTE FUNCTION koinon_adoption.operation_mapping_removed()""")
    for action, sources in (
        ("insert", ["new_rows"]),
        ("update", ["old_rows", "new_rows"]),
        ("delete", ["old_rows"]),
    ):
        keys = " UNION ".join("SELECT DISTINCT tenant_id,mapping_id FROM " + table for table in sources)
        name = "operation_object_" + action
        _function(
            name + "()",
            "trigger",
            f"""
            BEGIN
                INSERT INTO koinon_adoption.operation_epochs AS e
                    SELECT q.tenant_id,q.mapping_id,1 FROM ({keys}) q
                    JOIN public.koinon_content_mappings m ON (m.tenant_id,m.id)=(q.tenant_id,q.mapping_id)
                    WHERE m.schema_version=1 ORDER BY q.tenant_id,q.mapping_id
                    ON CONFLICT(tenant_id,mapping_id) DO UPDATE SET generation=e.generation+1;
                RETURN NULL;
            END
        """,
        )
        ref = " ".join(("OLD" if t == "old_rows" else "NEW") + " TABLE AS " + t for t in sources)
        op.execute(f"""CREATE TRIGGER {name} AFTER {action} ON public.koinon_content_objects
            REFERENCING {ref} FOR EACH STATEMENT EXECUTE FUNCTION koinon_adoption.{name}()""")
    _function(
        "operation_object_truncate()",
        "trigger",
        """
        BEGIN
            UPDATE koinon_adoption.operation_epochs SET generation=generation+1;
            RETURN NULL;
        END
    """,
    )
    op.execute("""CREATE TRIGGER operation_object_truncate AFTER TRUNCATE ON public.koinon_content_objects
        FOR EACH STATEMENT EXECUTE FUNCTION koinon_adoption.operation_object_truncate()""")
    # An append to retained history can make an otherwise unpublished object a member.
    _function(
        "operation_import_version()",
        "trigger",
        """
        BEGIN
            INSERT INTO koinon_adoption.operation_epochs AS e
                SELECT DISTINCT a.tenant_id,a.mapping_id,1 FROM new_versions v
                JOIN public.koinon_content_imports a ON (a.tenant_id,a.id)=(v.tenant_id,v.attempt_id)
                JOIN public.koinon_content_mappings m ON (m.tenant_id,m.id)=(a.tenant_id,a.mapping_id)
                WHERE m.schema_version=1 ORDER BY a.tenant_id,a.mapping_id
                ON CONFLICT(tenant_id,mapping_id) DO UPDATE SET generation=e.generation+1;
            RETURN NULL;
        END
    """,
    )
    op.execute("""CREATE TRIGGER operation_import_version AFTER INSERT ON public.koinon_content_imported_versions
        REFERENCING NEW TABLE AS new_versions FOR EACH STATEMENT EXECUTE FUNCTION koinon_adoption.operation_import_version()""")
    _function(
        "operation_view(h koinon_adoption.operations)",
        "jsonb",
        """
        BEGIN
            RETURN jsonb_build_object('operation_id',h.id,'state',CASE WHEN h.expires_at<=clock_timestamp()
                AND h.state IN ('enumerating','verifying','ready') THEN 'expired' ELSE h.state END,
                'total',h.total,'verified',h.verified,'failed',CASE WHEN h.failed_id IS NULL THEN 0 ELSE 1 END,
                'retry_after',CASE WHEN h.state='verifying' THEN
                    (SELECT CASE WHEN i.available_at<=clock_timestamp() THEN 0 ELSE
                        ceil(extract(epoch FROM i.available_at-clock_timestamp()))::integer END
                     FROM koinon_adoption.operation_items i WHERE i.operation_id=h.id AND NOT i.verified
                     ORDER BY i.available_at,i.object_id LIMIT 1) END,
                'sealed',h.sealed,'issue',h.issue,'object_id',h.failed_id,'updated_at',h.updated_at,'expires_at',h.expires_at);
        END
    """,
    )
    _function(
        "change_operation_state(opid uuid, new_state text, reason text, member text)",
        "jsonb",
        """
        DECLARE h koinon_adoption.operations;
        BEGIN
            UPDATE koinon_adoption.operations SET state=new_state,issue=reason,failed_id=member,updated_at=clock_timestamp()
              WHERE id=opid RETURNING * INTO h;
            UPDATE koinon_adoption.operation_slots SET expires_at='-infinity'
              WHERE operation_id=opid AND expires_at>clock_timestamp();
            RETURN koinon_adoption.operation_view(h);
        END
    """,
        strict=False,
    )
    _function(
        "operation_epoch_valid(h koinon_adoption.operations)",
        "boolean",
        """
        BEGIN
            RETURN EXISTS(SELECT FROM koinon_adoption.operation_epochs e WHERE
                (e.tenant_id,e.mapping_id,e.generation)=(h.tenant_id,h.mapping_id,h.population_epoch) FOR SHARE);
        END
    """,
    )


def _operation_lifecycle():
    _function(
        "operation_validation(t text, actor text, m text, v uuid, browser text, selection jsonb)",
        "public.koinon_content_mapping_validations",
        """
        DECLARE val public.koinon_content_mapping_validations; b jsonb;
        BEGIN
            PERFORM set_config('app.tenant_id',t,true);
            b:=koinon_adoption.paused_policy(t,m);
            SELECT * INTO val FROM public.koinon_content_mapping_validations WHERE id=v FOR SHARE;
            IF (val.tenant_id,val.owner,val.mapping_id,val.session_hash,val.api_version,val.state,val.root_kind,
                val.expected_revision,val.connection_id,val.connection_revision) IS DISTINCT FROM
                (t,actor,m,browser,2::smallint,'complete','folder',(b->>'mapping_revision')::integer,
                b->>'connection_id',(b->>'connection_revision')::integer) OR val.expires_at<=clock_timestamp()
                OR val.manifest_sha256 IS NULL OR NOT val.enumeration_complete OR NOT val.root_captured
                OR b->>'owner' IS DISTINCT FROM actor OR NOT koinon_adoption.workspace_writer(t,actor,b->>'workspace_id')
                OR (selection->>'source_kind',selection->>'connection_id',selection->>'drive_id',selection->>'root_id',
                    selection#>>'{destination,workspace_id}',selection#>>'{destination,project_id}',selection#>>'{destination,parent_id}')
                   IS DISTINCT FROM ('folder',b->>'connection_id',b->>'drive_id',b->>'root_id',b->>'workspace_id',
                       b->>'project_id',b->>'parent_id') THEN
                RAISE EXCEPTION 'paused validation changed' USING ERRCODE='23514';
            END IF;
            RETURN val;
        END
    """,
    )
    _function(
        "check_operation_capacity(t text,actor text,tenant_limit integer,owner_limit integer)",
        "void",
        """
        BEGIN
            -- These admissions can use different mappings and connections within one tenant.
            INSERT INTO koinon_adoption.operation_tenants(tenant_id,active) VALUES(t,0) ON CONFLICT DO NOTHING;
            PERFORM FROM koinon_adoption.operation_tenants WHERE tenant_id=t FOR NO KEY UPDATE;
            IF (SELECT count(*) FROM (SELECT FROM koinon_adoption.operations WHERE tenant_id=t
                AND state IN ('enumerating','verifying','ready') AND expires_at>clock_timestamp()
                LIMIT tenant_limit) bounded)>=tenant_limit OR
               (SELECT count(*) FROM (SELECT FROM koinon_adoption.operations WHERE tenant_id=t AND owner_id=actor
                AND state IN ('enumerating','verifying','ready') AND expires_at>clock_timestamp()
                LIMIT owner_limit) bounded)>=owner_limit THEN
                RAISE EXCEPTION 'folder operation capacity exhausted' USING ERRCODE='53300'; END IF;
        END
    """,
    )
    _function(
        "start_operation(t text, actor text, m text, v uuid, client uuid, browser text, selection jsonb, bound integer, lifetime integer)",
        "jsonb",
        """
        DECLARE h koinon_adoption.operations; b jsonb; val public.koinon_content_mapping_validations; generation bigint;
        BEGIN
            PERFORM set_config('app.tenant_id',t,true);
            SELECT * INTO h FROM koinon_adoption.operations WHERE (tenant_id,owner_id,mapping_id,client_key)=(t,actor,m,client);
            IF FOUND THEN
                PERFORM koinon_adoption.scoped_operation(t,actor,m,h.id,browser);
                IF (h.initial_validation,h.request,h.scan_bound) IS DISTINCT FROM (v,selection,bound) THEN
                    RAISE EXCEPTION 'operation key conflict' USING ERRCODE='23514'; END IF;
                RETURN koinon_adoption.operation_view(h);
            END IF;
            val:=koinon_adoption.operation_validation(t,actor,m,v,browser,selection);
            b:=koinon_adoption.paused_policy(t,m);
            IF bound NOT BETWEEN 1 AND val.scan_max_items OR bound>1000000 OR lifetime NOT BETWEEN 1 AND 604800 THEN
                RAISE EXCEPTION 'invalid operation budget' USING ERRCODE='23514'; END IF;
            INSERT INTO koinon_adoption.operation_epochs VALUES(t,m,0) ON CONFLICT DO NOTHING;
            SELECT e.generation INTO generation FROM koinon_adoption.operation_epochs e
                WHERE (e.tenant_id,e.mapping_id)=(t,m) FOR SHARE;
            UPDATE koinon_adoption.operations SET state='expired',updated_at=clock_timestamp()
                WHERE (tenant_id,mapping_id)=(t,m) AND state IN ('ready','enumerating','verifying')
                AND expires_at<=clock_timestamp();
            IF EXISTS(SELECT FROM koinon_adoption.operations WHERE (tenant_id,mapping_id)=(t,m)
                AND state IN ('ready','enumerating','verifying') AND client_key<>client) THEN
                RAISE EXCEPTION 'another folder review is active' USING ERRCODE='23514'; END IF;
            IF NOT EXISTS(SELECT FROM koinon_adoption.operations
                WHERE (tenant_id,owner_id,mapping_id,client_key)=(t,actor,m,client)) THEN
                PERFORM koinon_adoption.check_operation_capacity(t,actor,val.max_active_per_tenant,val.max_active_per_owner);
            END IF;
            INSERT INTO koinon_adoption.operations(tenant_id,owner_id,mapping_id,client_key,session_hash,validation_id,initial_validation,validated_request,
                authority_sha256,manifest_sha256,baseline,request,population_epoch,scan_bound,expires_at)
                VALUES(t,actor,m,client,browser,v,v,val.request_sha256,val.authority_sha256,val.manifest_sha256,b,selection,generation,bound,
                    clock_timestamp()+make_interval(secs=>lifetime)) ON CONFLICT DO NOTHING;
            SELECT * INTO STRICT h FROM koinon_adoption.operations WHERE (tenant_id,owner_id,mapping_id,client_key)=(t,actor,m,client);
            IF (h.validation_id,h.session_hash,h.request,h.baseline,h.scan_bound) IS DISTINCT FROM (v,browser,selection,b,bound) THEN
                RAISE EXCEPTION 'operation key conflict' USING ERRCODE='23514'; END IF;
            RETURN koinon_adoption.operation_view(h);
        END
    """,
    )
    _function(
        "scoped_operation(t text,actor text,m text,opid uuid,browser text)",
        "koinon_adoption.operations",
        """
        DECLARE h koinon_adoption.operations;
        BEGIN
            PERFORM set_config('app.tenant_id',t,true);
            SELECT h1.* INTO h FROM koinon_adoption.operations h1
              JOIN public.koinon_content_mappings live ON (live.tenant_id,live.owner,live.id)=(h1.tenant_id,h1.owner_id,h1.mapping_id)
              WHERE (h1.id,h1.tenant_id,h1.owner_id,h1.mapping_id,h1.session_hash)=(opid,t,actor,m,browser)
                AND koinon_adoption.workspace_writer(t,actor,live.workspace_id);
            IF h.id IS NULL THEN RAISE EXCEPTION 'operation unavailable' USING ERRCODE='42501'; END IF;
            RETURN h;
        END
    """,
    )
    _function(
        "operation_status(t text,actor text,m text,opid uuid,browser text)",
        "jsonb",
        """
        DECLARE h koinon_adoption.operations;
        BEGIN
            PERFORM koinon_adoption.scoped_operation(t,actor,m,opid,browser);
            SELECT * INTO h FROM koinon_adoption.operations WHERE id=opid AND session_hash=browser FOR UPDATE;
            IF h.id IS NULL THEN RAISE EXCEPTION 'operation unavailable' USING ERRCODE='42501'; END IF;
            IF h.state IN ('ready','enumerating','verifying') THEN
                IF h.expires_at<=clock_timestamp() THEN RETURN koinon_adoption.change_operation_state(opid,'expired','expired',NULL); END IF;
                IF NOT koinon_adoption.operation_epoch_valid(h) THEN
                    RETURN koinon_adoption.change_operation_state(opid,'needs_review','population_changed',NULL); END IF;
            END IF;
            RETURN koinon_adoption.operation_view(h);
        END
    """,
    )
    _function(
        "operation_items_page(t text,actor text,m text,opid uuid,browser text,after_id text,page_size integer)",
        "jsonb",
        """
        DECLARE status jsonb; items jsonb; continuation text;
        BEGIN
            status:=koinon_adoption.operation_status(t,actor,m,opid,browser);
            IF status IS NULL THEN RAISE EXCEPTION 'operation unavailable' USING ERRCODE='42501'; END IF;
            IF page_size IS NULL OR page_size NOT BETWEEN 1 AND 100 THEN
                RAISE EXCEPTION 'invalid page size' USING ERRCODE='23514'; END IF;
            WITH page AS MATERIALIZED (
                SELECT i.object_id,CASE WHEN i.verified THEN 'verified'
                    WHEN i.object_id=status->>'object_id' THEN status->>'state'
                    WHEN status->>'state' IN ('expired','canceled','needs_review','access_required') THEN 'stopped'
                    WHEN EXISTS(SELECT FROM koinon_adoption.operation_slots s
                        WHERE (s.operation_id,s.object_id,s.token)=(opid,i.object_id,i.token)
                          AND s.expires_at>clock_timestamp()) THEN 'checking'
                    WHEN i.attempts>0 THEN 'retrying' ELSE 'pending' END AS state
                FROM koinon_adoption.operation_items i WHERE i.operation_id=opid
                    AND (after_id IS NULL OR i.object_id>after_id) ORDER BY i.object_id LIMIT page_size+1),
                 visible AS (SELECT * FROM page ORDER BY object_id LIMIT page_size)
            SELECT coalesce(jsonb_agg(jsonb_build_object('object_id',object_id,'state',state) ORDER BY object_id),'[]'),
                CASE WHEN (SELECT count(*) FROM page)>page_size THEN max(object_id) END
                INTO items,continuation FROM visible;
            RETURN jsonb_build_object('items',items,'next_after',continuation);
        END
        """,
        strict=False,
    )
    _function(
        "cancel_operation(t text,actor text,m text,opid uuid,browser text)",
        "jsonb",
        """
        DECLARE h koinon_adoption.operations;
        BEGIN
            PERFORM koinon_adoption.scoped_operation(t,actor,m,opid,browser);
            SELECT * INTO h FROM koinon_adoption.operations WHERE id=opid AND session_hash=browser FOR UPDATE;
            IF h.id IS NULL THEN RAISE EXCEPTION 'operation unavailable' USING ERRCODE='42501'; END IF;
            IF h.state IN ('applied','canceled','expired') THEN RETURN koinon_adoption.operation_view(h); END IF;
            IF h.expires_at<=clock_timestamp() AND h.state IN ('ready','enumerating','verifying') THEN
                RETURN koinon_adoption.change_operation_state(opid,'expired','expired',NULL); END IF;
            RETURN koinon_adoption.change_operation_state(opid,'canceled',NULL,NULL);
        END
    """,
    )
    _function(
        "renew_operation(opid uuid,t text,actor text,m text,v uuid,browser text,selection jsonb)",
        "jsonb",
        """
        DECLARE h koinon_adoption.operations; val public.koinon_content_mapping_validations; b jsonb;
        BEGIN
            val:=koinon_adoption.operation_validation(t,actor,m,v,browser,selection);
            b:=koinon_adoption.paused_policy(t,m);
            SELECT * INTO h FROM koinon_adoption.operations WHERE (id,tenant_id,mapping_id,owner_id)=(opid,t,m,actor) FOR UPDATE;
            IF h.id IS NULL OR h.expires_at<=clock_timestamp() OR h.state NOT IN ('ready','enumerating','verifying')
               OR (h.baseline,h.request,h.authority_sha256,h.validated_request) IS DISTINCT FROM
                  (b,selection,val.authority_sha256,val.request_sha256)
               OR NOT koinon_adoption.operation_epoch_valid(h) THEN
                RAISE EXCEPTION 'operation renewal changed' USING ERRCODE='23514'; END IF;
            IF h.session_hash<>browser OR h.validation_id<>v THEN
                INSERT INTO koinon_adoption.operation_sessions VALUES(opid,v,h.session_hash,browser,clock_timestamp());
                UPDATE koinon_adoption.operations SET session_hash=browser,validation_id=v,manifest_sha256=val.manifest_sha256 WHERE id=opid RETURNING * INTO h;
            END IF;
            RETURN koinon_adoption.operation_view(h);
        END
    """,
    )


def _enumeration_and_claims():
    _function(
        "next_operation()",
        "uuid",
        """
        DECLARE opid uuid; tenant text; slots_available boolean;
        BEGIN
            SELECT EXISTS(SELECT FROM koinon_adoption.operation_slots WHERE expires_at<=clock_timestamp()) INTO slots_available;
            SELECT q.tenant_id,picked.id INTO tenant,opid FROM koinon_adoption.operation_tenants q
                CROSS JOIN LATERAL (SELECT h.id FROM koinon_adoption.operations h
                    WHERE h.tenant_id=q.tenant_id AND h.state IN ('enumerating','verifying') AND
                    (h.expires_at<=clock_timestamp() OR h.state='enumerating' OR (slots_available AND EXISTS
                       (SELECT FROM koinon_adoption.operation_items i WHERE i.operation_id=h.id AND NOT i.verified
                         AND i.available_at<=clock_timestamp())))
                    ORDER BY h.dispatched_at NULLS FIRST,h.id LIMIT 1) picked
                WHERE q.active>0 ORDER BY q.last_dispatched,q.tenant_id LIMIT 1 FOR UPDATE OF q SKIP LOCKED;
            IF NOT EXISTS(SELECT FROM koinon_adoption.operations WHERE id=opid AND state IN ('enumerating','verifying')
                FOR UPDATE SKIP LOCKED) THEN RETURN NULL; END IF;
            UPDATE koinon_adoption.operation_tenants SET last_dispatched=clock_timestamp() WHERE tenant_id=tenant;
            UPDATE koinon_adoption.operations SET dispatched_at=clock_timestamp(),
                state=CASE WHEN expires_at<=clock_timestamp() THEN 'expired' ELSE state END,
                issue=CASE WHEN expires_at<=clock_timestamp() THEN 'expired' ELSE issue END WHERE id=opid;
            RETURN opid;
        END
    """,
    )
    _function(
        "enumerate_operation(opid uuid,page_size integer)",
        "jsonb",
        """
        DECLARE h koinon_adoption.operations; entry record; n integer:=0;
        BEGIN
            IF page_size NOT BETWEEN 1 AND 256 THEN RAISE EXCEPTION 'invalid page size' USING ERRCODE='23514'; END IF;
            SELECT * INTO h FROM koinon_adoption.operations WHERE id=opid FOR UPDATE;
            IF h.id IS NULL THEN RETURN NULL; END IF;
            IF h.state<>'enumerating' THEN RETURN koinon_adoption.operation_view(h); END IF;
            IF h.expires_at<=clock_timestamp() THEN RETURN koinon_adoption.change_operation_state(opid,'expired','expired',NULL); END IF;
            PERFORM set_config('app.tenant_id',h.tenant_id,true);
            IF NOT koinon_adoption.operation_epoch_valid(h) THEN
                RETURN koinon_adoption.change_operation_state(opid,'needs_review','population_changed',NULL); END IF;
            FOR entry IN SELECT o.id, ((o.remote_kind IS DISTINCT FROM 'folder' AND
                     (o.published_native_version_id IS NOT NULL OR o.published_local_revision IS NOT NULL))
                 OR EXISTS(SELECT FROM public.koinon_content_imports a JOIN public.koinon_content_imported_versions v
                     ON (v.tenant_id,v.attempt_id)=(a.tenant_id,a.id)
                     WHERE (a.tenant_id,a.mapping_id,a.object_id)=(h.tenant_id,h.mapping_id,o.id))) AS retained
                FROM public.koinon_content_objects o WHERE (o.tenant_id,o.mapping_id)=(h.tenant_id,h.mapping_id)
                AND (h.cursor_id IS NULL OR o.id>h.cursor_id) ORDER BY o.id LIMIT page_size LOOP
                n:=n+1; h.inspected:=h.inspected+1;
                IF h.inspected>least(h.scan_bound,1024) THEN
                    UPDATE koinon_adoption.operations SET inspected=h.inspected,total=h.total,cursor_id=h.cursor_id,
                        manifest_digest=h.manifest_digest WHERE id=opid;
                    RETURN koinon_adoption.change_operation_state(opid,'needs_review','population_limit',NULL); END IF;
                h.cursor_id:=entry.id;
                IF entry.retained THEN
                    INSERT INTO koinon_adoption.operation_items(operation_id,object_id) VALUES(opid,entry.id);
                    h.total:=h.total+1;
                    h.manifest_digest:=encode(sha256(convert_to(jsonb_build_array(h.manifest_digest,entry.id)::text,'UTF8')),'hex');
                END IF;
            END LOOP;
            UPDATE koinon_adoption.operations SET inspected=h.inspected,total=h.total,cursor_id=h.cursor_id,
                manifest_digest=h.manifest_digest,sealed=(n<page_size),updated_at=clock_timestamp(),
                state=CASE WHEN n=page_size THEN 'enumerating' WHEN h.total=0 THEN 'ready' ELSE 'verifying' END
                WHERE id=opid RETURNING * INTO h;
            RETURN koinon_adoption.operation_view(h);
        END
    """,
    )
    _function(
        "claim_operation(opid uuid)",
        "jsonb",
        """
        DECLARE h koinon_adoption.operations; i koinon_adoption.operation_items; free_slot integer; deadline timestamptz;
        BEGIN
            SELECT * INTO h FROM koinon_adoption.operations WHERE id=opid FOR UPDATE;
            IF h.id IS NULL OR h.state<>'verifying' OR NOT h.sealed THEN RETURN NULL; END IF;
            IF h.expires_at<=clock_timestamp() OR NOT koinon_adoption.operation_epoch_valid(h) THEN
                PERFORM koinon_adoption.change_operation_state(opid,CASE WHEN h.expires_at<=clock_timestamp()
                    THEN 'expired' ELSE 'needs_review' END,CASE WHEN h.expires_at<=clock_timestamp()
                    THEN 'expired' ELSE 'population_changed' END,NULL); RETURN NULL; END IF;
            SELECT slot INTO free_slot FROM koinon_adoption.operation_slots WHERE expires_at<=clock_timestamp()
                ORDER BY slot LIMIT 1 FOR UPDATE SKIP LOCKED;
            IF free_slot IS NULL THEN RETURN NULL; END IF;
            SELECT * INTO i FROM koinon_adoption.operation_items WHERE operation_id=opid AND NOT verified
                AND available_at<=clock_timestamp() ORDER BY available_at,object_id LIMIT 1 FOR UPDATE;
            IF i.object_id IS NULL THEN RETURN NULL; END IF;
            IF i.attempts>=5 THEN
                PERFORM koinon_adoption.change_operation_state(opid,'needs_review','retry_exhausted',i.object_id);
                RETURN NULL;
            END IF;
            deadline:=least(h.expires_at,clock_timestamp()+interval '2 minutes');
            UPDATE koinon_adoption.operation_items SET token=token+1,attempts=attempts+1,available_at=deadline
                WHERE (operation_id,object_id)=(opid,i.object_id) RETURNING * INTO i;
            UPDATE koinon_adoption.operation_slots SET operation_id=opid,object_id=i.object_id,token=i.token,
                issued_at=clock_timestamp(),expires_at=deadline WHERE slot=free_slot;
            RETURN jsonb_build_object('operation_id',opid,'object_id',i.object_id,'lease',i.token,'expires_at',deadline);
        END
    """,
    )
    _function(
        "operation_live_lease(opid uuid,objid text,lease bigint)",
        "boolean",
        """
        BEGIN
            RETURN EXISTS(SELECT FROM koinon_adoption.operation_slots s JOIN koinon_adoption.operations h
                ON h.id=s.operation_id JOIN koinon_adoption.operation_epochs e ON
                    (e.tenant_id,e.mapping_id,e.generation)=(h.tenant_id,h.mapping_id,h.population_epoch)
                WHERE (s.operation_id,s.object_id,s.token)=(opid,objid,lease)
                  AND s.expires_at>clock_timestamp() AND h.expires_at>clock_timestamp() AND h.state='verifying'
                  AND h.sealed);
        END
    """,
    )
    _function(
        "hold_operation_lease(opid uuid,objid text,lease bigint)",
        "boolean",
        """
        DECLARE h koinon_adoption.operations;
        BEGIN
            SELECT * INTO h FROM koinon_adoption.operations WHERE id=opid FOR SHARE;
            IF NOT FOUND OR h.state<>'verifying' OR NOT h.sealed OR h.expires_at<=clock_timestamp()
                OR NOT koinon_adoption.operation_epoch_valid(h) THEN RETURN false; END IF;
            PERFORM FROM koinon_adoption.operation_slots WHERE (operation_id,object_id,token)=(opid,objid,lease)
                FOR SHARE;
            RETURN FOUND AND koinon_adoption.operation_live_lease(opid,objid,lease);
        END
    """,
    )
    _function(
        "fail_operation_item(opid uuid,objid text,lease bigint,reason text)",
        "jsonb",
        """
        DECLARE h koinon_adoption.operations;
        BEGIN
            SELECT * INTO h FROM koinon_adoption.operations WHERE id=opid FOR UPDATE;
            IF reason NOT IN ('denied','changed','unavailable','retryable') THEN
                RAISE EXCEPTION 'invalid verification result' USING ERRCODE='23514'; END IF;
            IF NOT koinon_adoption.hold_operation_lease(opid,objid,lease) THEN RETURN NULL; END IF;
            IF reason IN ('unavailable','retryable') THEN
                UPDATE koinon_adoption.operation_slots SET expires_at='-infinity'
                    WHERE (operation_id,object_id,token)=(opid,objid,lease);
                UPDATE koinon_adoption.operation_items SET available_at=clock_timestamp()+make_interval(secs=>least(60,attempts*5))
                    WHERE (operation_id,object_id,token)=(opid,objid,lease);
                UPDATE koinon_adoption.operations SET updated_at=clock_timestamp() WHERE id=opid RETURNING * INTO h;
                RETURN koinon_adoption.operation_view(h);
            END IF;
            RETURN koinon_adoption.change_operation_state(opid,CASE WHEN reason='denied' THEN 'access_required' ELSE 'needs_review' END,reason,objid);
        END
    """,
    )


def _body(signature):
    # Reuse the installed and pinned producer/observation predicates from 0091.
    body = op.get_bind().scalar(
        sa.text("SELECT prosrc FROM pg_catalog.pg_proc WHERE oid=pg_catalog.to_regprocedure(:signature)"),
        {"signature": signature},
    )
    if body is None:
        raise RuntimeError(f"Required predecessor function is missing: {signature}")
    return body


def _fragment(body, begin, end):
    if body.count(begin) != 1 or body.count(end) != 1:
        raise RuntimeError("Unrecognized paused verification SQL; keep the previous application running")
    return body[body.index(begin) : body.index(end)]


def _verification():
    candidate = _fragment(
        _body("koinon_adoption.paused_candidate(uuid,text)"),
        "SELECT jsonb_build_object",
        "RETURN result;",
    )
    # Bind the approval held at start independently of browser expiration. Renewing a browser
    # validation must not change the identity of a previously verified representation.
    select = _fragment(
        candidate,
        "SELECT jsonb_build_object",
        "FROM public.koinon_content_mapping_validations",
    )
    select = (
        select.replace("v.connection_revision", "(b->>'connection_revision')::integer")
        .replace("v.authority_sha256", "h.authority_sha256")
        .replace("v.id", "h.id")
    )
    joins = _fragment(candidate, "JOIN public.koinon_content_objects", "WHERE (v.id,v.revision")
    predicates = candidate[candidate.index("AND p.proof->>'retained_version_id'") :]
    _function(
        "current_operation_candidate(ch uuid,objid text)",
        "jsonb",
        """
        DECLARE h koinon_adoption.operations; b jsonb; result jsonb;
        BEGIN
            SELECT * INTO h FROM koinon_adoption.operations WHERE id=ch;
            IF h.id IS NULL OR NOT EXISTS (SELECT FROM koinon_adoption.operation_items
                WHERE (operation_id,object_id)=(ch,objid)) THEN RETURN NULL; END IF;
            PERFORM set_config('app.tenant_id',h.tenant_id,true);
            b:=koinon_adoption.paused_policy(h.tenant_id,h.mapping_id);
            IF b IS DISTINCT FROM h.baseline OR NOT koinon_adoption.workspace_writer(h.tenant_id,h.owner_id,b->>'workspace_id') THEN
                RETURN NULL; END IF;
        """
        + select
        + " FROM public.koinon_content_mappings m "
        + joins
        + " WHERE (m.tenant_id,m.id,m.owner)=(h.tenant_id,h.mapping_id,h.owner_id) "
        + predicates
        + """
            RETURN result;
        END
    """,
    )
    _function(
        "operation_candidate(ch uuid,objid text,lease bigint)",
        "jsonb",
        """
        DECLARE candidate jsonb;
        BEGIN
            IF NOT koinon_adoption.operation_live_lease(ch,objid,lease) THEN RETURN NULL; END IF;
            candidate:=koinon_adoption.current_operation_candidate(ch,objid);
            IF candidate IS NULL OR NOT koinon_adoption.hold_operation_lease(ch,objid,lease) THEN RETURN NULL; END IF;
            RETURN candidate;
        END
    """,
    )
    _function(
        "operation_workbook(ch uuid,objid text,lease bigint)",
        "jsonb",
        """
        BEGIN RETURN koinon_adoption.current_workbook(koinon_adoption.operation_candidate(ch,objid,lease)); END
    """,
    )
    observation = _body("koinon_adoption.paused_observation(uuid,text)")
    _function(
        "operation_observation(ch uuid,objid text,lease bigint)",
        "jsonb",
        observation.replace(
            "koinon_adoption.paused_candidate(ch,objid)",
            "koinon_adoption.operation_candidate(ch,objid,lease)",
        ).replace("koinon_adoption.paused_challenges", "koinon_adoption.operations"),
    )
    _function(
        """finish_operation_item(opid uuid,objid text,lease bigint,expected jsonb,native_stamp jsonb,
              completion text,digest text,remote_digest text,remote_length bigint,observed timestamptz)""",
        "jsonb",
        """
        DECLARE h koinon_adoption.operations; r koinon_adoption.operation_receipts; current_candidate jsonb;
        BEGIN
            -- Acquire the existing mapping/policy fences before the operation row for new receipts.
            -- Replays still succeed after this mapping has switched and paused_policy no longer accepts it.
            IF NOT EXISTS(SELECT FROM koinon_adoption.operation_receipts WHERE (operation_id,object_id)=(opid,objid)) THEN
                BEGIN
                    current_candidate:=koinon_adoption.current_operation_candidate(opid,objid);
                EXCEPTION WHEN check_violation THEN
                    IF NOT EXISTS(SELECT FROM koinon_adoption.operation_receipts
                        WHERE (operation_id,object_id)=(opid,objid)) THEN RAISE; END IF;
                END;
            END IF;
            SELECT * INTO h FROM koinon_adoption.operations WHERE id=opid FOR UPDATE;
            SELECT * INTO r FROM koinon_adoption.operation_receipts WHERE (operation_id,object_id)=(opid,objid);
            IF FOUND THEN
                IF (r.token,r.candidate,r.stamp,r.complete_id,r.complete_sha,r.remote_sha,r.remote_size,r.observed_at)
                  IS DISTINCT FROM (lease,expected,native_stamp,completion,digest,remote_digest,remote_length,observed) THEN
                    RAISE EXCEPTION 'conflicting receipt' USING ERRCODE='23514'; END IF;
                RETURN koinon_adoption.operation_view(h);
            END IF;
            IF NOT koinon_adoption.operation_live_lease(opid,objid,lease) OR current_candidate IS DISTINCT FROM expected
                OR current_candidate IS NULL OR NOT EXISTS(SELECT FROM koinon_adoption.operation_slots
                    WHERE (operation_id,object_id,token)=(opid,objid,lease) AND issued_at<=observed)
                OR observed>clock_timestamp() OR observed<clock_timestamp()-interval '30 seconds'
                OR jsonb_typeof(native_stamp)<>'object' OR
                (expected#>>'{producer,sha256}',(expected#>>'{producer,size_bytes}')::bigint) IS DISTINCT FROM (remote_digest,remote_length)
                OR remote_length NOT BETWEEN 1 AND 134217728 THEN
                RAISE EXCEPTION 'stale verification' USING ERRCODE='23514'; END IF;
            PERFORM koinon_adoption.checked_witness(current_candidate,native_stamp,completion,digest);
            IF NOT koinon_adoption.hold_operation_lease(opid,objid,lease) OR observed<clock_timestamp()-interval '30 seconds' THEN
                RAISE EXCEPTION 'expired verification' USING ERRCODE='23514'; END IF;
            INSERT INTO koinon_adoption.operation_receipts(operation_id,object_id,token,candidate,stamp,complete_id,complete_sha,
                remote_sha,remote_size,observed_at) VALUES(opid,objid,lease,current_candidate,native_stamp,completion,digest,
                remote_digest,remote_length,observed);
            UPDATE koinon_adoption.operation_items SET verified=true WHERE (operation_id,object_id)=(opid,objid);
            UPDATE koinon_adoption.operation_slots SET expires_at='-infinity' WHERE (operation_id,object_id,token)=(opid,objid,lease);
            UPDATE koinon_adoption.operations SET verified=verified+1,updated_at=clock_timestamp(),
                state=CASE WHEN verified+1=total THEN 'ready' ELSE 'verifying' END WHERE id=opid RETURNING * INTO h;
            RETURN koinon_adoption.operation_view(h);
        END
    """,
    )


def _finalization():
    _function(
        "consume_operation(opid uuid,t text,actor text,m text,v uuid,browser text,selection jsonb,stage text)",
        "jsonb",
        """
        DECLARE h koinon_adoption.operations; val public.koinon_content_mapping_validations; b jsonb;
            r koinon_adoption.operation_receipts; current_candidate jsonb; exact_ids text[]; seen integer:=0;
        BEGIN
            IF stage NOT IN ('review','apply') THEN RAISE EXCEPTION 'invalid operation stage' USING ERRCODE='23514'; END IF;
            PERFORM set_config('app.tenant_id',t,true);
            b:=koinon_adoption.paused_policy(t,m);
            val:=koinon_adoption.operation_validation(t,actor,m,v,browser,selection);
            SELECT * INTO h FROM koinon_adoption.operations WHERE id=opid FOR UPDATE;
            IF h.id IS NULL OR (h.tenant_id,h.owner_id,h.mapping_id,h.session_hash,h.validation_id,h.baseline,
                h.request,h.authority_sha256,h.manifest_sha256) IS DISTINCT FROM
                (t,actor,m,browser,v,b,selection,val.authority_sha256,val.manifest_sha256)
                OR h.state<>'ready' OR h.expires_at<=clock_timestamp() OR NOT h.sealed OR h.total<>h.verified
                OR NOT koinon_adoption.operation_epoch_valid(h) THEN
                RAISE EXCEPTION 'operation not ready' USING ERRCODE='23514'; END IF;
            exact_ids:=koinon_adoption.paused_objects(t,m,least(h.scan_bound,1024));
            IF exact_ids IS DISTINCT FROM ARRAY(SELECT object_id FROM koinon_adoption.operation_items
                WHERE operation_id=opid ORDER BY object_id) THEN
                RAISE EXCEPTION 'folder population changed' USING ERRCODE='23514'; END IF;
            FOR r IN SELECT * FROM koinon_adoption.operation_receipts WHERE operation_id=opid ORDER BY object_id LOOP
                current_candidate:=koinon_adoption.current_operation_candidate(opid,r.object_id);
                IF current_candidate IS DISTINCT FROM r.candidate THEN
                    RAISE EXCEPTION 'folder candidate changed' USING ERRCODE='23514'; END IF;
                PERFORM koinon_adoption.checked_witness(current_candidate,r.stamp,r.complete_id,r.complete_sha);
                seen:=seen+1;
            END LOOP;
            IF h.expires_at<=clock_timestamp() OR val.expires_at<=clock_timestamp() THEN
                RAISE EXCEPTION 'expired operation or validation' USING ERRCODE='23514'; END IF;
            IF seen<>h.total THEN RAISE EXCEPTION 'missing receipt' USING ERRCODE='23514'; END IF;
            IF stage='apply' THEN
                UPDATE koinon_adoption.operations SET state='applied',applied_tx=pg_current_xact_id(),
                    applied_validation=v,updated_at=clock_timestamp() WHERE id=opid RETURNING * INTO h;
            END IF;
            RETURN koinon_adoption.operation_view(h);
        END
    """,
    )
    _function(
        "confirm_operation_apply()",
        "trigger",
        """
        BEGIN
            IF NOT EXISTS(SELECT FROM koinon_adoption.upgrades u
                JOIN public.koinon_content_mappings m ON (m.tenant_id,m.id)=(u.tenant_id,u.mapping_id)
                JOIN public.koinon_content_policies p ON (p.tenant_id,p.mapping_id,p.id)=(m.tenant_id,m.id,u.policy_id)
                JOIN public.koinon_content_sync_states s ON (s.tenant_id,s.mapping_id)=(m.tenant_id,m.id)
                WHERE (u.tenant_id,u.mapping_id,u.transaction_id)=(NEW.tenant_id,NEW.mapping_id,NEW.applied_tx)
                AND NEW.applied_tx=pg_current_xact_id() AND NEW.expires_at>clock_timestamp() AND m.schema_version=2 AND m.status='paused'
                AND s.accepted_policy_id=p.id AND NOT s.enabled AND p.accepted_at IS NOT NULL AND p.accepted_by=NEW.owner_id
                AND p.policy_json::jsonb->'request'=NEW.request AND m.request_json::jsonb=NEW.request) THEN
                RAISE EXCEPTION 'operation requires the completed paused policy switch' USING ERRCODE='23514'; END IF;
            RETURN NULL;
        END
    """,
    )
    op.execute("""CREATE CONSTRAINT TRIGGER confirm_operation_apply AFTER UPDATE ON koinon_adoption.operations
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.state='applied' AND OLD.state<>'applied')
        EXECUTE FUNCTION koinon_adoption.confirm_operation_apply()""")


def downgrade():
    raise RuntimeError("Repair forward to preserve completed folder compatibility receipts.")
