# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Account for retained intake separately from unacknowledged batch history.

Keep the ledger and frozen evidence on rollback. Pause intake or retain a
capacity-aware writer until a forward repair can safely resume admission.
"""

from alembic import op

revision = "koinon_0097_intake_capacity"
down_revision = "koinon_0096_folder_generations"


def _ddl(sql):
    op.get_bind().exec_driver_sql(sql, execution_options={"no_parameters": True})


def _function(signature, returns, body, *, language="plpgsql", stable=False):
    volatility = "STABLE" if stable else "VOLATILE"
    _ddl(f"""
        CREATE FUNCTION intake_capacity.{signature} RETURNS {returns}
        LANGUAGE {language} {volatility} SECURITY DEFINER SET search_path=pg_catalog
        AS $function$ {body} $function$;
        REVOKE ALL ON FUNCTION intake_capacity.{signature} FROM PUBLIC
    """)


def _schema():
    _ddl("""
        CREATE SCHEMA intake_capacity;
        REVOKE ALL ON SCHEMA intake_capacity FROM PUBLIC;
        CREATE TABLE intake_capacity.charges(
            batch_id text PRIMARY KEY REFERENCES public.koinon_bulk_batches(id),
            tenant_id text NOT NULL REFERENCES public.lattice_tenants(id),
            retained_item_count integer NOT NULL CHECK (retained_item_count BETWEEN 1 AND 100),
            released_attempt_id text REFERENCES public.koinon_content_imports(id),
            released_acknowledgement_sha256 text CHECK (released_acknowledgement_sha256 ~ '^[0-9a-f]{64}$'),
            CHECK ((released_attempt_id IS NULL) = (released_acknowledgement_sha256 IS NULL))
        );
        CREATE INDEX charged_tenant_batch ON intake_capacity.charges(tenant_id,batch_id)
            WHERE released_attempt_id IS NULL;
        CREATE TABLE intake_capacity.tenant_usage(
            tenant_id text PRIMARY KEY REFERENCES public.lattice_tenants(id),
            retained_items bigint NOT NULL CHECK (retained_items>=0)
        );
        CREATE TABLE intake_capacity.policy(
            singleton boolean PRIMARY KEY CHECK (singleton),
            retained_item_limit bigint NOT NULL CHECK (retained_item_limit>0)
        );
        INSERT INTO intake_capacity.policy VALUES(true,100000);
        CREATE TABLE intake_capacity.policy_audit(
            changed_at timestamptz NOT NULL DEFAULT clock_timestamp(), principal name NOT NULL,
            previous_limit bigint NOT NULL, new_limit bigint NOT NULL, reason text NOT NULL
        );
        REVOKE ALL ON ALL TABLES IN SCHEMA intake_capacity FROM PUBLIC
    """)


def _charge_identity():
    _function(
        "guard_charge()",
        "trigger",
        """
        BEGIN
            IF TG_OP='INSERT' THEN
                IF NEW.released_attempt_id IS NOT NULL OR NOT EXISTS (
                    SELECT 1 FROM public.koinon_bulk_batches b
                    WHERE (b.id,b.tenant_id)=(NEW.batch_id,NEW.tenant_id)
                ) THEN RAISE EXCEPTION 'Invalid initial intake charge' USING ERRCODE='23514'; END IF;
            ELSIF (NEW.batch_id,NEW.tenant_id,NEW.retained_item_count) IS DISTINCT FROM
                  (OLD.batch_id,OLD.tenant_id,OLD.retained_item_count)
               OR (OLD.released_attempt_id IS NOT NULL AND
                  (NEW.released_attempt_id,NEW.released_acknowledgement_sha256) IS DISTINCT FROM
                  (OLD.released_attempt_id,OLD.released_acknowledgement_sha256)) THEN
                RAISE EXCEPTION 'Intake charge identity is immutable' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END
        """,
    )
    _ddl("""
        CREATE TRIGGER intake_charge_identity BEFORE INSERT OR UPDATE ON intake_capacity.charges
            FOR EACH ROW EXECUTE FUNCTION intake_capacity.guard_charge()
    """)


def _usage():
    _function(
        "usage(p_tenant text,p_subject text)",
        "TABLE(charged_batches bigint,active_tenant_batches bigint,active_subject_batches bigint,"
        "retained_items bigint,retained_item_limit bigint)",
        """
        WITH charged AS MATERIALIZED (
            SELECT c.batch_id FROM intake_capacity.charges c
            WHERE c.tenant_id=p_tenant AND c.released_attempt_id IS NULL
        ), activity AS MATERIALIZED (
            SELECT b.subject, NOT b.cancelled AND ((NOT b.submitted AND b.expires_at>statement_timestamp())
                OR coalesce((SELECT true FROM public.koinon_bulk_items i WHERE i.batch_id=c.batch_id
                             AND i.status IN ('queued','running','reconciling') LIMIT 1),false)) AS active
            FROM charged c CROSS JOIN LATERAL (
                SELECT b.subject,b.cancelled,b.submitted,b.expires_at FROM public.koinon_bulk_batches b
                WHERE b.id=c.batch_id OFFSET 0
            ) b
        )
        SELECT count(*),count(*) FILTER (WHERE active),count(*) FILTER (WHERE active AND subject=p_subject),
               coalesce((SELECT u.retained_items FROM intake_capacity.tenant_usage u
                         WHERE u.tenant_id=p_tenant),0),
               (SELECT p.retained_item_limit FROM intake_capacity.policy p WHERE singleton)
        FROM activity
        """,
        language="sql",
        stable=True,
    )
    _function(
        "inspect_usage(p_tenant text)",
        "TABLE(charged_batches bigint,retained_items bigint,retained_item_limit bigint,"
        "reserved_bytes bigint)",
        """
        SELECT (SELECT count(*) FROM intake_capacity.charges c
                WHERE c.tenant_id=p_tenant AND c.released_attempt_id IS NULL),
               coalesce((SELECT u.retained_items FROM intake_capacity.tenant_usage u
                         WHERE u.tenant_id=p_tenant),0),
               p.retained_item_limit,
               coalesce((SELECT q.reserved_bytes FROM public.koinon_bulk_quotas q
                         WHERE q.id='tenant:'||p_tenant),0)
        FROM intake_capacity.policy p WHERE singleton
        """,
        language="sql",
        stable=True,
    )
    _function(
        "configure_retained_item_limit(p_limit bigint,p_reason text)",
        "bigint",
        """
        DECLARE prior bigint;
        BEGIN
            IF p_limit IS NULL OR p_limit<1 OR p_reason IS NULL OR p_reason !~ '[^[:space:]]' THEN
                RAISE EXCEPTION 'A positive retained item limit and reason are required'
                    USING ERRCODE='23514';
            END IF;
            SELECT retained_item_limit INTO STRICT prior FROM intake_capacity.policy
                WHERE singleton FOR UPDATE;
            IF p_limit<>prior THEN
                UPDATE intake_capacity.policy SET retained_item_limit=p_limit WHERE singleton;
                INSERT INTO intake_capacity.policy_audit(principal,previous_limit,new_limit,reason)
                    VALUES(session_user,prior,p_limit,p_reason);
            END IF;
            RETURN prior;
        END
        """,
    )


def _admission():
    _function(
        "manifest_count(p_tenant text,p_batch text)",
        "integer",
        """
        DECLARE manifest jsonb; actual integer; last_ordinal integer;
        BEGIN
            SELECT b.request_json::jsonb->'items' INTO manifest FROM public.koinon_bulk_batches b
            WHERE (b.id,b.tenant_id)=(p_batch,p_tenant);
            IF jsonb_typeof(manifest) IS DISTINCT FROM 'array' THEN
                RAISE EXCEPTION 'Invalid intake batch tenant or manifest' USING ERRCODE='23514';
            END IF;
            SELECT count(*),max(i.ordinal) INTO actual,last_ordinal FROM public.koinon_bulk_items i
            WHERE i.batch_id=p_batch;
            IF actual NOT BETWEEN 1 AND 100 OR actual<>jsonb_array_length(manifest)
                OR last_ordinal<>actual-1 THEN
                RAISE EXCEPTION 'Intake manifest item count differs' USING ERRCODE='23514';
            END IF;
            RETURN actual;
        END
        """,
        stable=True,
    )
    _function(
        "charge_batch(p_tenant text,p_batch text)",
        "boolean",
        """
        DECLARE actual integer; prior intake_capacity.charges; ceiling bigint; current_items bigint;
        BEGIN
            PERFORM 1 FROM public.koinon_bulk_quotas WHERE id='tenant:'||p_tenant FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Missing intake tenant quota' USING ERRCODE='23514';
            END IF;
            actual := intake_capacity.manifest_count(p_tenant,p_batch);
            SELECT * INTO prior FROM intake_capacity.charges WHERE batch_id=p_batch;
            IF FOUND THEN
                IF (prior.tenant_id,prior.retained_item_count) IS DISTINCT FROM (p_tenant,actual) THEN
                    RAISE EXCEPTION 'Existing intake charge differs' USING ERRCODE='23514';
                END IF;
                RETURN false;
            END IF;
            SELECT retained_item_limit INTO STRICT ceiling FROM intake_capacity.policy
                WHERE singleton FOR SHARE;
            INSERT INTO intake_capacity.tenant_usage VALUES(p_tenant,0) ON CONFLICT DO NOTHING;
            UPDATE intake_capacity.tenant_usage SET retained_items=retained_items+actual
            WHERE tenant_id=p_tenant AND retained_items<=ceiling-actual;
            IF NOT FOUND THEN
                SELECT retained_items INTO current_items FROM intake_capacity.tenant_usage
                    WHERE tenant_id=p_tenant;
                RAISE EXCEPTION 'Retained item capacity exceeded (% of %)', current_items,ceiling
                  USING ERRCODE='23514', CONSTRAINT='intake_retained_item_limit',
                        DETAIL='BULK_RETAINED_ITEM_LIMIT';
            END IF;
            INSERT INTO intake_capacity.charges(batch_id,tenant_id,retained_item_count)
                VALUES(p_batch,p_tenant,actual);
            RETURN true;
        END
        """,
    )
    _function(
        "require_charge()",
        "trigger",
        """
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM intake_capacity.charges c WHERE c.batch_id=NEW.id
                AND c.tenant_id=NEW.tenant_id
                AND c.retained_item_count=intake_capacity.manifest_count(NEW.tenant_id,NEW.id)) THEN
                RAISE EXCEPTION 'Every committed intake batch requires an exact charge' USING ERRCODE='23514';
            END IF;
            RETURN NULL;
        END
        """,
    )
    # A valid charge covers every ordinal in the immutable batch manifest. A
    # later insertion cannot occupy one of those ordinals (existing unique key).
    _function(
        "require_manifest_slot()",
        "trigger",
        """
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM public.koinon_bulk_batches b WHERE b.id=NEW.batch_id
                AND jsonb_typeof(b.request_json::jsonb->'items')='array'
                AND NEW.ordinal<jsonb_array_length(b.request_json::jsonb->'items')) THEN
                RAISE EXCEPTION 'Item is outside the retained manifest' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END
        """,
    )


def _settlement():
    # Read the closed transaction and immutable historical baseline, never the
    # object's current pointer: a later dataset replacement legitimately moves it.
    _function(
        "verified_publication(p_tenant text,p_batch text,p_attempt text,p_ack text)",
        "boolean",
        """
        SELECT EXISTS (
            SELECT 1 FROM public.koinon_content_imports a
            JOIN public.koinon_bulk_items i ON i.id=a.intake_item_id
            JOIN public.koinon_bulk_batches b ON b.id=i.batch_id
            JOIN public.koinon_content_publication_baselines h ON h.attempt_id=a.id
            JOIN public.koinon_content_publication_transactions tx ON tx.attempt_id=a.id
            JOIN public.koinon_content_imported_assets marker ON marker.initial_attempt_id=a.id
            JOIN public.koinon_content_imported_versions v ON v.attempt_id=a.id
            JOIN public.koinon_content_original_reservations reservation ON reservation.attempt_id=a.id
            JOIN public.koinon_content_original_versions original
              ON original.attempt_id=reservation.attempt_id
            JOIN public.koinon_content_sync_observations o
              ON o.id=h.descriptor_json#>>'{observation,observation_id}'
            JOIN public.koinon_content_sync_work w ON w.id=o.work_id
            JOIN public.koinon_content_sync_runs r ON r.id=o.run_id
            JOIN public.koinon_content_mappings m ON m.id=a.mapping_id
            JOIN public.lattice_jobs j ON j.id=i.job_id
            WHERE a.id=p_attempt AND b.id=p_batch AND a.tenant_id=p_tenant AND b.tenant_id=p_tenant
              AND a.content_operation_id IS NULL AND a.committed_at IS NOT NULL
              AND b.submitted AND NOT b.cancelled AND b.token_id IS NULL AND i.ordinal=0
              AND i.status='succeeded' AND i.error_code IS NULL
              AND (a.source_id,a.asset_id,a.sha256,a.size_bytes)=
                  (i.source_id,i.asset_id,i.sha256,i.size_bytes)
              AND (marker.tenant_id,marker.source_id,marker.asset_id)=(a.tenant_id,a.source_id,a.asset_id)
              AND (h.tenant_id,h.mapping_id,h.object_id,h.source_id,h.asset_id,h.workspace_id,h.project_id)=
                  (a.tenant_id,a.mapping_id,a.object_id,i.source_id,i.asset_id,b.workspace_id,b.project_id)
              AND h.producer_kind='initial_'||i.mode AND h.previous_attempt_id IS NULL
              AND h.descriptor_json#>>'{producer,intake_item_id}'=i.id
              AND h.descriptor_json#>>'{observation,run_id}'=r.id
              AND h.descriptor_json#>>'{observation,work_id}'=w.id
              AND h.acknowledgement_sha256=p_ack AND h.acknowledgement_json->>'attempt_id'=a.id
              AND h.acknowledgement_json->>'descriptor_sha256'=h.descriptor_sha256
              AND tx.closed AND tx.native_receipt=h.acknowledgement_json->'native_receipt'
              AND tx.native_receipt=i.receipt_json::jsonb AND tx.native_receipt=a.receipt_json::jsonb
              AND tx.native_receipt->>'source_attempt_id'=a.id
              AND tx.native_receipt->>'source_publication_sha256'=h.descriptor_sha256
              AND tx.native_receipt->>'sha256'=a.sha256
              AND tx.native_receipt->'size_bytes'=to_jsonb(a.size_bytes)
              AND (v.tenant_id,v.source_id,v.asset_id)=(a.tenant_id,i.source_id,i.asset_id)
              AND (v.domain,v.native_workspace_id,v.native_source_id,v.native_asset_id)=
                  (tx.native_receipt->>'domain',tx.native_receipt->>'native_workspace_id',
                   tx.native_receipt->>'native_source_id',tx.native_receipt->>'native_asset_id')
              AND (i.native_workspace_id,i.native_id)=(v.native_workspace_id,v.native_asset_id)
              AND v.native_version_id=CASE WHEN i.mode='document' AND v.domain='canon'
                    THEN tx.native_receipt->>'source_version_id'
                    WHEN i.mode='dataset' AND v.domain='structured'
                    THEN tx.native_receipt->>'file_version_id' END
              AND v.extraction_id IS NOT DISTINCT FROM tx.native_receipt->>'extraction_id'
              AND j.status='succeeded' AND j.kind='knowledge.bulk.intake' AND j.tenant_id=p_tenant
              AND j.resource_id=i.asset_id AND j.worker_id IS NULL AND j.lease_until IS NULL
              AND j.progress=100
              AND j.payload::jsonb=jsonb_build_object('batch_id',b.id,'item_id',i.id)
              AND j.result::jsonb=jsonb_build_object(
                  'batch_id',b.id,'item_id',i.id,'source_id',i.source_id,'asset_id',i.asset_id)
              AND w.status='imported' AND w.error_code IS NULL AND w.attempt_id=a.id
              AND (w.tenant_id,w.mapping_id,w.object_id,w.generation)=
                  (p_tenant,a.mapping_id,a.object_id,a.generation)
              AND (o.tenant_id,o.mapping_id,o.object_id,o.generation,o.remote_version)=
                  (p_tenant,a.mapping_id,a.object_id,a.generation,a.remote_version)
              AND (r.tenant_id,r.mapping_id,r.mapping_revision)=(p_tenant,a.mapping_id,a.mapping_revision)
              AND (m.tenant_id,m.owner)=(p_tenant,b.subject)
              AND b.request_json::jsonb->'items'=jsonb_build_array(jsonb_build_object(
                  'client_item_id',i.client_item_id,'filename',i.filename,'mode',i.mode,
                  'size_bytes',i.size_bytes,'sha256',i.sha256))
              AND b.request_json::jsonb->'_source_admission'=jsonb_build_object(
                  'tenant_id',p_tenant,'owner',b.subject,'mapping_id',a.mapping_id,
                  'mapping_revision',a.mapping_revision,
                  'connection_revision',r.connection_revision,'run_id',r.id,
                  'destination',jsonb_build_array(b.workspace_id,b.project_id,b.parent_id),
                  'items',jsonb_build_array(jsonb_build_object(
                      'object_id',a.object_id,'generation',a.generation,
                      'remote_version',a.remote_version,'observation_id',o.id,'work_id',w.id,
                      'page_sequence',o.page_sequence,'item_sequence',o.item_sequence,
                      'event_sha256',o.event_sha256)))
              AND NOT EXISTS (SELECT 1 FROM public.koinon_bulk_uploads u
                  LEFT JOIN public.koinon_bulk_upload_states s ON s.upload_id=u.id
                  WHERE u.item_id=i.id AND (u.permit_held OR u.status<>'verified' OR s.operation<>'closed'))
              AND NOT EXISTS (SELECT 1 FROM public.koinon_bulk_uploads u
                  JOIN public.koinon_bulk_recoveries recovery ON recovery.upload_id=u.id
                  WHERE u.item_id=i.id AND (recovery.permit_held OR NOT recovery.completed))
              AND NOT EXISTS (SELECT 1 FROM public.koinon_bulk_recoveries recovery
                  WHERE recovery.batch_id=b.id
                  AND (recovery.permit_held OR NOT recovery.completed))
        )
        """,
        language="sql",
        stable=True,
    )
    _function(
        "settle_source_batch(p_tenant text,p_batch text,p_attempt text,p_acknowledgement_sha256 text)",
        "boolean",
        """
        DECLARE prior intake_capacity.charges;
        BEGIN
            SELECT * INTO prior FROM intake_capacity.charges WHERE batch_id=p_batch FOR UPDATE;
            IF NOT FOUND OR prior.tenant_id IS DISTINCT FROM p_tenant THEN
                RAISE EXCEPTION 'Missing exact intake charge' USING ERRCODE='23514';
            END IF;
            IF prior.released_attempt_id IS NOT NULL THEN
                IF (prior.released_attempt_id,prior.released_acknowledgement_sha256)
                    IS DISTINCT FROM (p_attempt,p_acknowledgement_sha256) THEN
                    RAISE EXCEPTION 'Existing release identity differs' USING ERRCODE='23514';
                END IF;
                RETURN false;
            END IF;
            IF prior.retained_item_count<>1 OR NOT intake_capacity.verified_publication(
                p_tenant,p_batch,p_attempt,p_acknowledgement_sha256) THEN
                RAISE EXCEPTION 'Exact retained source publication required' USING ERRCODE='23514';
            END IF;
            UPDATE intake_capacity.charges SET released_attempt_id=p_attempt,
                released_acknowledgement_sha256=p_acknowledgement_sha256 WHERE batch_id=p_batch;
            RETURN true;
        END
        """,
    )


def _guard_reopening():
    # An insert or state change capable of reopening work serializes with the
    # settlement of this charge. Neither path takes a tenant quota lock.
    _function(
        "require_unsettled()",
        "trigger",
        """
        DECLARE batch text; released text;
        BEGIN
            CASE TG_RELID
                WHEN 'public.koinon_bulk_batches'::regclass THEN batch := NEW.id;
                WHEN 'public.koinon_bulk_recoveries'::regclass THEN
                    SELECT i.batch_id INTO batch FROM public.koinon_bulk_items i
                    JOIN public.koinon_bulk_uploads u ON u.item_id=i.id WHERE u.id=NEW.upload_id;
                    IF batch IS DISTINCT FROM NEW.batch_id THEN
                        RAISE EXCEPTION 'Recovery upload belongs to another batch' USING ERRCODE='23514';
                    END IF;
                WHEN 'public.koinon_bulk_uploads'::regclass THEN
                    SELECT i.batch_id INTO batch FROM public.koinon_bulk_items i WHERE i.id=NEW.item_id;
                WHEN 'public.koinon_bulk_upload_states'::regclass THEN
                    SELECT i.batch_id INTO batch FROM public.koinon_bulk_items i
                    JOIN public.koinon_bulk_uploads u ON i.id=u.item_id WHERE u.id=NEW.upload_id;
                WHEN 'public.lattice_jobs'::regclass THEN
                    SELECT i.batch_id INTO batch FROM public.koinon_bulk_items i WHERE i.job_id=NEW.id;
            END CASE;
            -- Write the tuple, so a concurrent REPEATABLE READ settlement with
            -- an older snapshot retries instead of missing newly opened work.
            UPDATE intake_capacity.charges SET retained_item_count=retained_item_count
            WHERE batch_id=batch RETURNING released_attempt_id INTO released;
            IF released IS NOT NULL THEN
                RAISE EXCEPTION 'Acknowledged intake cannot be reopened' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END
        """,
    )
    for table, event, condition in (
        ("koinon_bulk_batches", "UPDATE OF cancelled", "NEW.cancelled AND NOT OLD.cancelled"),
        ("koinon_bulk_recoveries", "INSERT OR UPDATE", "NEW.permit_held OR NOT NEW.completed"),
        ("koinon_bulk_uploads", "INSERT OR UPDATE", "NEW.permit_held OR NEW.status<>'verified'"),
        ("koinon_bulk_upload_states", "INSERT OR UPDATE", "NEW.operation<>'closed'"),
        (
            "lattice_jobs",
            "UPDATE OF status,worker_id,lease_until",
            "OLD.status='succeeded' AND (NEW.status<>'succeeded' OR NEW.worker_id IS NOT NULL "
            "OR NEW.lease_until IS NOT NULL)",
        ),
    ):
        _ddl(f"""
            CREATE TRIGGER intake_capacity_reopen BEFORE {event} ON public.{table} FOR EACH ROW
                WHEN ({condition}) EXECUTE FUNCTION intake_capacity.require_unsettled()
        """)


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Intake capacity requires PostgreSQL")
    _ddl("SET LOCAL lock_timeout='5s'; SET LOCAL statement_timeout='120s'")
    # The CREATE TRIGGER locks exclude competing writes until initial counters
    # are visible. Acquire all of them before taking the backfill snapshot.
    _schema()
    _charge_identity()
    _usage()
    _admission()
    _settlement()
    _ddl("""CREATE INDEX intake_open_recovery_upload ON public.koinon_bulk_recoveries(upload_id)
            WHERE permit_held OR NOT completed""")
    _guard_reopening()
    _ddl("""
        CREATE CONSTRAINT TRIGGER intake_capacity_batch AFTER INSERT ON public.koinon_bulk_batches
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION intake_capacity.require_charge();
        CREATE TRIGGER intake_capacity_item BEFORE INSERT ON public.koinon_bulk_items
            FOR EACH ROW EXECUTE FUNCTION intake_capacity.require_manifest_slot();
        INSERT INTO intake_capacity.charges(batch_id,tenant_id,retained_item_count)
            SELECT b.id,b.tenant_id,intake_capacity.manifest_count(b.tenant_id,b.id)
            FROM public.koinon_bulk_batches b ORDER BY b.tenant_id,b.id;
        INSERT INTO intake_capacity.tenant_usage(tenant_id,retained_items)
            SELECT tenant_id,sum(retained_item_count) FROM intake_capacity.charges
            GROUP BY tenant_id ORDER BY tenant_id;
        UPDATE intake_capacity.charges c SET released_attempt_id=a.id,
            released_acknowledgement_sha256=h.acknowledgement_sha256
            FROM public.koinon_content_imports a JOIN public.koinon_bulk_items i ON i.id=a.intake_item_id
            JOIN public.koinon_content_publication_baselines h ON h.attempt_id=a.id
            WHERE i.batch_id=c.batch_id AND c.retained_item_count=1 AND h.acknowledgement_sha256 IS NOT NULL
              AND intake_capacity.verified_publication(c.tenant_id,c.batch_id,a.id,h.acknowledgement_sha256)
    """)


def downgrade():
    raise RuntimeError("Preserve admission charges and immutable publication evidence; repair forward")
