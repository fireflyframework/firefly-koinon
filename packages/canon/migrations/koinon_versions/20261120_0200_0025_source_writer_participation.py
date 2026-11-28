# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Install transaction-scoped writer participation for canon publication roots.

The new guards are dormant until the administrator explicitly enables them after
upgrading all writers. Changing enforcement takes the protected tables' DDL
locks and begins a fresh evidence epoch. Earlier receipts are never backfilled.
"""
from alembic import op

revision = "0025_source_writer_participation"
down_revision = "0024_source_head_revisions"
branch_labels = None
depends_on = None

TABLES = (
    "canon_sources",
    "canon_source_heads",
    "canon_source_artifacts",
    "canon_source_versions",
    "canon_source_extractions",
    "canon_source_parts",
    "canon_source_transform_steps",
    "canon_source_lineage_events",
    "canon_chunks",
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        CREATE TABLE canon_revision.writer_policy (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
            epoch uuid
        );
        INSERT INTO canon_revision.writer_policy DEFAULT VALUES;
        ALTER TABLE canon_revision.promotions ADD COLUMN writer_epoch uuid;

        -- PostgreSQL recycles backend slots. One indexed entry per slot bounds
        -- storage even across connection churn. A PID alone would be reusable.
        CREATE TABLE canon_revision.writer_sets (
            slot integer PRIMARY KEY, pid integer NOT NULL, tx xid8 NOT NULL,
            tenant text NOT NULL, workspace text NOT NULL, roots text[] NOT NULL,
            UNIQUE (pid,tx)
        );
        CREATE FUNCTION public.canon_claim_source_writes(
            scoped_tenant text, scoped_workspace text, root_ids text[]
        ) RETURNS void LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE
            ordered text[];
            root_key text;
            previous canon_revision.writer_sets;
            current_slot integer;
        BEGIN
            IF (SELECT epoch IS NULL FROM canon_revision.writer_policy) THEN RETURN; END IF;
            IF scoped_tenant IS NULL OR scoped_workspace IS NULL OR scoped_tenant = ''
               OR scoped_tenant IS DISTINCT FROM current_setting('app.tenant_id',true)
               OR scoped_workspace::text IS DISTINCT FROM current_setting('app.workspace_id',true)
            THEN RAISE EXCEPTION 'Writer scope does not match the transaction' USING ERRCODE='42501';
            END IF;
            IF root_ids IS NULL OR cardinality(root_ids) NOT BETWEEN 1 AND 1024
               OR array_ndims(root_ids) <> 1 OR array_position(root_ids,NULL) IS NOT NULL
            THEN RAISE EXCEPTION 'Invalid native writer root set' USING ERRCODE='22023'; END IF;
            SELECT array_agg(k ORDER BY k) INTO ordered FROM (SELECT DISTINCT unnest(root_ids) AS k) keys;
            SELECT * INTO previous FROM canon_revision.writer_sets
                WHERE pid=pg_backend_pid() AND tx=pg_current_xact_id();
            IF FOUND THEN
                IF (previous.tenant,previous.workspace) IS DISTINCT FROM (scoped_tenant,scoped_workspace)
                   OR NOT ordered <@ previous.roots
                THEN RAISE EXCEPTION 'Declare all native roots before writing' USING ERRCODE='55000'; END IF;
                RETURN;
            END IF;

            FOREACH root_key IN ARRAY ordered LOOP
                INSERT INTO canon_revision.source_roots
                    (tenant_id,workspace_id,source_id,incarnation,revision)
                    VALUES (scoped_tenant,scoped_workspace,root_key,1,1) ON CONFLICT DO NOTHING;
                PERFORM 1 FROM canon_revision.source_roots
                    WHERE (tenant_id,workspace_id,source_id)=(scoped_tenant,scoped_workspace,root_key)
                    FOR UPDATE;
            END LOOP;
            SELECT id INTO STRICT current_slot FROM pg_stat_get_backend_idset() id
                WHERE pg_stat_get_backend_pid(id)=pg_backend_pid();
            INSERT INTO canon_revision.writer_sets VALUES
                (current_slot,pg_backend_pid(),pg_current_xact_id(),scoped_tenant,scoped_workspace,ordered)
            ON CONFLICT (slot) DO UPDATE SET
                pid=excluded.pid,tx=excluded.tx,tenant=excluded.tenant,
                workspace=excluded.workspace,roots=excluded.roots;
        END $$;
        REVOKE ALL ON FUNCTION public.canon_claim_source_writes(text,text,text[]) FROM PUBLIC;
    """)
    op.execute("""
        CREATE FUNCTION canon_revision.check_writer() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE
            claim canon_revision.writer_sets;
            row_key text;
        BEGIN
            IF TG_OP='TRUNCATE' THEN
                RAISE EXCEPTION 'Use root-scoped removal' USING ERRCODE='55000';
            END IF;
            SELECT * INTO claim FROM canon_revision.writer_sets
                WHERE pid=pg_backend_pid() AND tx=pg_current_xact_id_if_assigned();
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Declare all native roots before writing' USING ERRCODE='55000';
            END IF;
            IF TG_LEVEL='STATEMENT' THEN RETURN NULL; END IF;
            IF TG_OP <> 'INSERT' THEN
                IF TG_TABLE_NAME='canon_sources' THEN row_key:=OLD.id;
                ELSE row_key:=OLD.source_id; END IF;
                IF (OLD.tenant_id,OLD.workspace_id) IS DISTINCT FROM (claim.tenant,claim.workspace)
                    OR row_key IS NULL OR NOT row_key=ANY(claim.roots)
                THEN RAISE EXCEPTION 'Old native root was not declared' USING ERRCODE='55000'; END IF;
            END IF;
            IF TG_OP <> 'DELETE' THEN
                IF TG_TABLE_NAME='canon_sources' THEN row_key:=NEW.id;
                ELSE row_key:=NEW.source_id; END IF;
                IF (NEW.tenant_id,NEW.workspace_id) IS DISTINCT FROM (claim.tenant,claim.workspace)
                    OR row_key IS NULL OR NOT row_key=ANY(claim.roots)
                THEN RAISE EXCEPTION 'New native root was not declared' USING ERRCODE='55000'; END IF;
                RETURN NEW;
            END IF;
            RETURN OLD;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.check_writer() FROM PUBLIC;
        CREATE FUNCTION canon_revision.stamp_writer_epoch() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            SELECT epoch INTO NEW.writer_epoch FROM canon_revision.writer_policy;
            RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.stamp_writer_epoch() FROM PUBLIC;
        CREATE TRIGGER stamp_writer_epoch BEFORE INSERT ON canon_revision.promotions
            FOR EACH ROW EXECUTE FUNCTION canon_revision.stamp_writer_epoch();
    """)
    for name in TABLES:
        op.execute(f"""
            CREATE TRIGGER guard_writer_statement BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE
                ON public.{name} FOR EACH STATEMENT EXECUTE FUNCTION canon_revision.check_writer();
            CREATE TRIGGER guard_writer_row BEFORE INSERT OR UPDATE OR DELETE
                ON public.{name} FOR EACH ROW EXECUTE FUNCTION canon_revision.check_writer();
            ALTER TABLE public.{name} DISABLE TRIGGER guard_writer_statement;
            ALTER TABLE public.{name} DISABLE TRIGGER guard_writer_row;
        """)
    names = ",".join("'" + name + "'" for name in sorted(TABLES))
    op.execute(f"""
        CREATE FUNCTION canon_revision.enforce_writers(enabled boolean) RETURNS void
        LANGUAGE plpgsql VOLATILE STRICT SECURITY INVOKER SET search_path=pg_catalog
        SET lock_timeout='5s' AS $$
        DECLARE
            relation_name text;
            trigger_mode text := CASE WHEN enabled THEN 'ENABLE ALWAYS' ELSE 'DISABLE' END;
        BEGIN
            -- Acquire every protected relation before changing any trigger or
            -- publishing the new epoch. A busy installation can retry later.
            FOREACH relation_name IN ARRAY ARRAY[{names}] LOOP
                EXECUTE format('LOCK TABLE public.%I IN ACCESS EXCLUSIVE MODE', relation_name);
            END LOOP;
            IF (SELECT (epoch IS NOT NULL)=enabled FROM canon_revision.writer_policy) THEN
                RETURN;
            END IF;
            FOREACH relation_name IN ARRAY ARRAY[{names}] LOOP
                EXECUTE format('ALTER TABLE public.%I %s TRIGGER guard_writer_statement',
                    relation_name,trigger_mode);
                EXECUTE format('ALTER TABLE public.%I %s TRIGGER guard_writer_row',
                    relation_name,trigger_mode);
            END LOOP;
            UPDATE canon_revision.writer_policy SET epoch=CASE WHEN enabled THEN gen_random_uuid() END;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.enforce_writers(boolean) FROM PUBLIC;
    """)
    op.execute("""
        CREATE OR REPLACE FUNCTION canon_revision.hold_promotion(
            tenant text, workspace text, source text, operation text, attempt text,
            descriptor text, version text, extraction text
        ) RETURNS boolean LANGUAGE plpgsql VOLATILE STRICT SECURITY INVOKER
        SET search_path=pg_catalog AS $$
        BEGIN
            PERFORM 1 FROM canon_revision.promotions proof
            JOIN canon_revision.source_roots root USING (tenant_id,workspace_id,source_id)
            WHERE (proof.tenant_id,proof.workspace_id,proof.source_id,proof.operation_id,
                   proof.attempt_id,proof.descriptor_sha256,proof.version_id,proof.extraction_id) =
                  (tenant,workspace,source,operation,attempt,descriptor,version,extraction)
              AND (root.incarnation,root.revision)=(proof.incarnation,proof.revision)
              AND NOT EXISTS (SELECT 1 FROM canon_revision.writer_policy p
                  WHERE p.epoch IS NOT NULL AND p.epoch IS DISTINCT FROM proof.writer_epoch)
            FOR SHARE OF root;
            RETURN FOUND;
        END $$;
    """)


def downgrade() -> None:
    raise RuntimeError("Retain native publication evidence and apply a forward migration")
