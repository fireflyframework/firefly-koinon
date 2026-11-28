# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bind a product document promotion to its source and head revision.

Install in one transaction. Existing versions retain their original bytes and
never receive retrospective evidence. A failed installation rolls back. After
evidence has been issued, corrections require a forward migration.
"""

from alembic import op

revision = "0024_source_head_revisions"
down_revision = "0023_source_publication_baseline"


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Provisioning grants runtime roles access to prefixed public tables only.
    # Keep guards, their functions and the owning transaction's comparison private.
    op.execute("""
        CREATE SCHEMA canon_revision;
        REVOKE ALL ON SCHEMA canon_revision FROM PUBLIC;
        CREATE TABLE canon_revision.source_roots (
            tenant_id text NOT NULL, workspace_id text NOT NULL, source_id text NOT NULL,
            incarnation bigint NOT NULL CHECK (incarnation > 0),
            revision bigint NOT NULL CHECK (revision > 0),
            head_transaction xid8,
            PRIMARY KEY (tenant_id, workspace_id, source_id)
        );
        CREATE TABLE canon_revision.promotions (
            tenant_id text NOT NULL, workspace_id text NOT NULL, source_id text NOT NULL,
            operation_id text NOT NULL, attempt_id text NOT NULL, descriptor_sha256 text NOT NULL,
            version_id text NOT NULL, extraction_id text NOT NULL, event_id text NOT NULL,
            incarnation bigint NOT NULL, revision bigint NOT NULL,
            PRIMARY KEY (tenant_id, workspace_id, operation_id),
            FOREIGN KEY (tenant_id, workspace_id, source_id)
                REFERENCES canon_revision.source_roots (tenant_id, workspace_id, source_id)
        );
        ALTER TABLE public.canon_source_versions
            ADD COLUMN guard_eligible boolean NOT NULL DEFAULT false;
        ALTER TABLE public.canon_source_versions ALTER COLUMN guard_eligible SET DEFAULT true;
    """)
    op.execute("""
        CREATE FUNCTION canon_revision.touch_source() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        DECLARE
            old_tenant text; old_workspace text; old_root text;
            new_tenant text; new_workspace text; new_root text;
            new_incarnation boolean := false;
            promoted boolean := false;
            target record;
        BEGIN
            IF TG_OP <> 'INSERT' THEN
                old_tenant := OLD.tenant_id;
                old_workspace := OLD.workspace_id;
                IF TG_TABLE_NAME = 'canon_sources' THEN old_root := OLD.id;
                ELSE old_root := OLD.source_id; END IF;
            END IF;
            IF TG_OP <> 'DELETE' THEN
                new_tenant := NEW.tenant_id;
                new_workspace := NEW.workspace_id;
                IF TG_TABLE_NAME = 'canon_sources' THEN
                    new_root := NEW.id;
                    new_incarnation := (new_tenant,new_workspace,new_root)
                        IS DISTINCT FROM (old_tenant,old_workspace,old_root);
                ELSE
                    new_root := NEW.source_id;
                    IF NEW.extraction_id IS NOT NULL THEN
                        promoted := TG_OP = 'INSERT' OR
                            (NEW.version_id,NEW.extraction_id) IS DISTINCT FROM
                            (OLD.version_id,OLD.extraction_id);
                    END IF;
                END IF;
            END IF;
            FOR target IN
                SELECT t, w, r, bool_or(born) AS born FROM (VALUES
                    (old_tenant,old_workspace,old_root,false),
                    (new_tenant,new_workspace,new_root,new_incarnation)
                ) keys(t,w,r,born) WHERE r IS NOT NULL
                GROUP BY t,w,r ORDER BY t,w,r
            LOOP
                INSERT INTO canon_revision.source_roots AS root
                    (tenant_id,workspace_id,source_id,incarnation,revision,head_transaction)
                VALUES (target.t,target.w,target.r,1,1,
                    CASE WHEN promoted THEN pg_current_xact_id() END)
                ON CONFLICT (tenant_id,workspace_id,source_id) DO UPDATE
                    SET revision=root.revision+1,
                        incarnation=root.incarnation+target.born::int,
                        head_transaction=coalesce(EXCLUDED.head_transaction,root.head_transaction);
            END LOOP;
            IF TG_OP='DELETE' THEN RETURN OLD; END IF;
            RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.touch_source() FROM PUBLIC;
    """)
    for relation in ("canon_sources", "canon_source_heads"):
        op.execute(f"""CREATE TRIGGER canon_touch_root BEFORE INSERT OR UPDATE OR DELETE
            ON public.{relation} FOR EACH ROW EXECUTE FUNCTION canon_revision.touch_source()""")
    op.execute("""
        CREATE FUNCTION canon_revision.record_promotion() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        DECLARE
            native_version record;
        BEGIN
            -- Reading a complete document records its own extraction without promoting a new head.
            IF NOT EXISTS (
                SELECT 1 FROM public.canon_source_extractions e
                WHERE (e.tenant_id,e.workspace_id,e.source_id,e.version_id,e.id) =
                      (NEW.tenant_id,NEW.workspace_id,NEW.source_id,NEW.version_id,NEW.extraction_id)
                  AND e.purpose = 'ingestion'
            ) THEN
                RETURN NULL;
            END IF;
            SELECT operation_id,source_publication_json,guard_eligible INTO STRICT native_version
            FROM public.canon_source_versions
            WHERE (id,tenant_id,workspace_id,source_id) =
                  (NEW.version_id,NEW.tenant_id,NEW.workspace_id,NEW.source_id);
            IF NOT native_version.guard_eligible OR native_version.source_publication_json IS NULL THEN
                RETURN NULL;
            END IF;
            INSERT INTO canon_revision.promotions
                (tenant_id,workspace_id,source_id,operation_id,attempt_id,descriptor_sha256,
                 version_id,extraction_id,event_id,incarnation,revision)
            SELECT NEW.tenant_id,NEW.workspace_id,NEW.source_id,native_version.operation_id,
                   native_version.source_publication_json->>'attempt_id',
                   native_version.source_publication_json->>'descriptor_sha256',
                   NEW.version_id,NEW.extraction_id,NEW.id,root.incarnation,root.revision
            FROM canon_revision.source_roots root
            JOIN public.canon_source_heads head USING (tenant_id,workspace_id,source_id)
            JOIN public.canon_sources source ON
                (source.tenant_id,source.workspace_id,source.id) =
                (root.tenant_id,root.workspace_id,root.source_id)
            WHERE (root.tenant_id,root.workspace_id,root.source_id) =
                  (NEW.tenant_id,NEW.workspace_id,NEW.source_id)
              AND root.head_transaction = pg_current_xact_id()
              AND (head.version_id,head.extraction_id) = (NEW.version_id,NEW.extraction_id)
            ON CONFLICT (tenant_id,workspace_id,operation_id) DO NOTHING;
            IF NOT FOUND AND NOT EXISTS (
                SELECT 1 FROM canon_revision.promotions proof
                WHERE (proof.tenant_id,proof.workspace_id,proof.source_id,proof.operation_id,
                       proof.version_id,proof.extraction_id) =
                      (NEW.tenant_id,NEW.workspace_id,NEW.source_id,native_version.operation_id,
                       NEW.version_id,NEW.extraction_id)
            ) THEN
                RAISE EXCEPTION 'Source promotion must commit with its exact native head'
                    USING ERRCODE='23514';
            END IF;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.record_promotion() FROM PUBLIC;
        CREATE TRIGGER canon_record_promotion AFTER INSERT ON public.canon_source_lineage_events
            FOR EACH ROW WHEN (NEW.status='committed')
            EXECUTE FUNCTION canon_revision.record_promotion();
    """)
    op.execute("""
        CREATE FUNCTION canon_revision.hold_promotion(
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
            FOR SHARE OF root;
            RETURN FOUND;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.hold_promotion(text,text,text,text,text,text,text,text)
            FROM PUBLIC;
    """)


def downgrade():
    raise RuntimeError("Retain native promotion evidence; apply a reviewed forward migration")
