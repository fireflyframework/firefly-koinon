# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bind newly committed source receipts to their exact native dataset membership.

Build the bounded membership index online. A retry replaces an interrupted index
build. Guard installation is atomic and never backfills historical attestations.
Retain issued evidence on rollback and apply corrections in a forward migration.

Keep the comparison owner-only until writers pre-acquire all affected dataset
roots before locking child tuples. Row triggers alone cannot enforce that order.
"""

import sqlalchemy as sa
from alembic import op

revision = "0027_dataset_membership_revision"
down_revision = "0026_live_table_names"
INDEX = "ix_flyquery_live_file_members"
MEMBERS = ("flyquery_datasets", "flyquery_files", "flyquery_tables", "flyquery_schema_snapshots")


def _index_members():
    index = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT indisvalid, pg_get_indexdef(indexrelid) FROM pg_index "
                "WHERE indexrelid=to_regclass('public.ix_flyquery_live_file_members')"
            )
        )
        .one_or_none()
    )
    if index is not None:
        definition = (
            f"CREATE INDEX {INDEX} ON public.flyquery_tables USING btree "
            "(tenant_id, workspace_id, dataset_id, source_file_id) WHERE is_active"
        )
        if index[1] != definition:
            raise RuntimeError("The live file membership index has an unexpected definition")
        if index[0]:
            return
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout='5s'")
        try:
            if index is not None:
                op.execute(f"DROP INDEX CONCURRENTLY public.{INDEX}")
            op.execute(f"""CREATE INDEX CONCURRENTLY {INDEX}
                ON public.flyquery_tables(tenant_id,workspace_id,dataset_id,source_file_id)
                WHERE is_active""")
        finally:
            op.execute("RESET lock_timeout")


def upgrade():
    _index_members()
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("""
        CREATE SCHEMA structured_revision;
        REVOKE ALL ON SCHEMA structured_revision FROM PUBLIC;
        CREATE TABLE structured_revision.dataset_roots (
            tenant_id text NOT NULL, workspace_id uuid NOT NULL, dataset_id uuid NOT NULL,
            incarnation bigint NOT NULL CHECK (incarnation > 0),
            revision bigint NOT NULL CHECK (revision > 0),
            PRIMARY KEY (tenant_id,workspace_id,dataset_id)
        );
        CREATE TABLE structured_revision.publications (
            operation_id uuid PRIMARY KEY, tenant_id text NOT NULL, workspace_id uuid NOT NULL,
            dataset_id uuid NOT NULL, file_id uuid NOT NULL, source_attempt_id text NOT NULL,
            descriptor_sha256 text NOT NULL, receipt_sha256 text NOT NULL,
            incarnation bigint NOT NULL, revision bigint NOT NULL,
            FOREIGN KEY (tenant_id,workspace_id,dataset_id) REFERENCES structured_revision.dataset_roots
        );
        CREATE FUNCTION structured_revision.touch_dataset() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE
            previous_tenant text; previous_workspace uuid; previous_dataset uuid;
            next_tenant text; next_workspace uuid; next_dataset uuid;
            born boolean := false;
            scope record;
        BEGIN
            IF TG_OP <> 'INSERT' THEN
                previous_tenant := OLD.tenant_id; previous_workspace := OLD.workspace_id;
                IF TG_TABLE_NAME = 'flyquery_datasets' THEN previous_dataset := OLD.id;
                ELSE previous_dataset := OLD.dataset_id; END IF;
            END IF;
            IF TG_OP <> 'DELETE' THEN
                next_tenant := NEW.tenant_id; next_workspace := NEW.workspace_id;
                IF TG_TABLE_NAME = 'flyquery_datasets' THEN
                    next_dataset := NEW.id;
                    born := (next_tenant,next_workspace,next_dataset) IS DISTINCT FROM
                            (previous_tenant,previous_workspace,previous_dataset);
                ELSE next_dataset := NEW.dataset_id; END IF;
            END IF;
            FOR scope IN
                SELECT tenant,workspace,dataset,bool_or(creation) AS created FROM (VALUES
                    (previous_tenant,previous_workspace,previous_dataset,false),
                    (next_tenant,next_workspace,next_dataset,born)
                ) AS roots(tenant,workspace,dataset,creation)
                WHERE dataset IS NOT NULL GROUP BY tenant,workspace,dataset ORDER BY tenant,workspace,dataset
            LOOP
                INSERT INTO structured_revision.dataset_roots AS active
                    VALUES (scope.tenant,scope.workspace,scope.dataset,1,1)
                ON CONFLICT (tenant_id,workspace_id,dataset_id) DO UPDATE
                    SET revision=active.revision+1, incarnation=active.incarnation+scope.created::int;
            END LOOP;
            IF TG_OP='DELETE' THEN RETURN OLD; END IF;
            RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION structured_revision.touch_dataset() FROM PUBLIC;
        CREATE FUNCTION structured_revision.prevent_truncate() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN RAISE EXCEPTION 'Dataset membership requires guarded row retirement'
            USING ERRCODE='55000'; END $$;
        REVOKE ALL ON FUNCTION structured_revision.prevent_truncate() FROM PUBLIC;
    """)
    for table in MEMBERS:
        op.execute(f"""
            CREATE TRIGGER structured_touch_dataset BEFORE INSERT OR UPDATE OR DELETE ON public.{table}
                FOR EACH ROW EXECUTE FUNCTION structured_revision.touch_dataset();
            CREATE TRIGGER structured_preserve_revision BEFORE TRUNCATE ON public.{table}
                EXECUTE FUNCTION structured_revision.prevent_truncate()
        """)
    op.execute("""
        CREATE TRIGGER structured_lock_commit BEFORE UPDATE ON public.flyquery_bulk_operations
            FOR EACH ROW WHEN (NEW.source_attempt_id IS NOT NULL AND
                               OLD.status='prepared' AND NEW.status='committed')
            EXECUTE FUNCTION structured_revision.touch_dataset()
    """)
    _record_publication()
    op.execute("""
        CREATE FUNCTION structured_revision.hold_publication(
            tenant text,workspace uuid,dataset uuid,operation uuid,file uuid,attempt text,
            descriptor text,receipt jsonb
        ) RETURNS boolean LANGUAGE plpgsql VOLATILE STRICT SECURITY INVOKER SET search_path=pg_catalog AS $$
        BEGIN
            PERFORM 1 FROM structured_revision.publications proof
            JOIN structured_revision.dataset_roots root USING (tenant_id,workspace_id,dataset_id)
            WHERE (proof.tenant_id,proof.workspace_id,proof.dataset_id,proof.operation_id,
                   proof.file_id,proof.source_attempt_id,proof.descriptor_sha256,proof.receipt_sha256) =
                  (tenant,workspace,dataset,operation,file,attempt,descriptor,
                   public.koinon_json_sha256(receipt))
              AND (root.incarnation,root.revision)=(proof.incarnation,proof.revision)
            FOR SHARE OF root;
            RETURN FOUND;
        END $$;
        REVOKE ALL ON FUNCTION structured_revision.hold_publication(text,uuid,uuid,uuid,uuid,text,text,jsonb)
            FROM PUBLIC;
    """)


def _record_publication():
    op.execute("""
        CREATE FUNCTION structured_revision.record_publication() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE
            receipt jsonb := NEW.receipt_json::jsonb;
            expected jsonb := receipt->'tables';
            n int;
        BEGIN
            IF jsonb_typeof(expected) IS DISTINCT FROM 'array' THEN RETURN NULL; END IF;
            n := jsonb_array_length(expected);
            IF n NOT BETWEEN 1 AND 16 OR expected IS DISTINCT FROM NEW.prepared_json::jsonb
               OR (receipt->>'dataset_id',receipt->>'file_id',receipt->>'sha256',receipt->'size_bytes')
                  IS DISTINCT FROM (NEW.dataset_id::text,NEW.file_id::text,NEW.sha256,
                                    to_jsonb(NEW.size_bytes))
            THEN RETURN NULL; END IF;
            WITH live AS MATERIALIZED (
                SELECT id, current_snapshot_id, name, qualified_name, sheet_or_json_path, archived_at
                FROM public.flyquery_tables WHERE tenant_id=NEW.tenant_id AND workspace_id=NEW.workspace_id
                    AND dataset_id=NEW.dataset_id AND source_file_id=NEW.file_id AND is_active LIMIT 17
            ), matching AS (
                SELECT DISTINCT l.id FROM live l
                JOIN public.flyquery_schema_snapshots s
                  ON (s.id,s.table_id,s.dataset_id,s.tenant_id,s.workspace_id)
                    = (l.current_snapshot_id,l.id,NEW.dataset_id,NEW.tenant_id,NEW.workspace_id)
                JOIN jsonb_array_elements(expected) member ON
                    (member->>'table_id',member->>'snapshot_id',member->>'name',member->>'schema_sha256',
                     member->>'parquet_key',member->'parquet_byte_size',member->'n_columns',
                     member->'n_rows_actual')
                    = (l.id::text,s.id::text,l.name,s.snapshot_hash,s.parquet_object_key,
                       to_jsonb(s.parquet_byte_size),to_jsonb(s.n_columns),to_jsonb(s.n_rows_actual))
                WHERE s.status='READY' AND l.archived_at IS NULL
                  AND (member->>'qualified_name' IS NULL OR (member->>'qualified_name',
                       member->>'sheet_or_json_path') IS NOT DISTINCT FROM
                       (l.qualified_name,l.sheet_or_json_path))
            )
            INSERT INTO structured_revision.publications
            SELECT NEW.id, root.tenant_id, root.workspace_id, root.dataset_id, NEW.file_id,
                NEW.source_attempt_id,
                NEW.source_publication_sha256,public.koinon_json_sha256(receipt),
                root.incarnation,root.revision
            FROM structured_revision.dataset_roots root
            JOIN public.flyquery_datasets d ON (d.id,d.tenant_id,d.workspace_id) =
                (root.dataset_id,root.tenant_id,root.workspace_id)
            JOIN public.flyquery_files f ON (f.id,f.tenant_id,f.workspace_id,f.dataset_id) =
                (NEW.file_id,d.tenant_id,d.workspace_id,d.id)
            WHERE (root.tenant_id,root.workspace_id,root.dataset_id)=
                  (NEW.tenant_id,NEW.workspace_id,NEW.dataset_id)
              AND d.status='ACTIVE' AND f.status='PARSED' AND f.content_hash_sha256=NEW.sha256
              AND f.size_bytes=NEW.size_bytes AND f.object_store_key=receipt->>'object_key'
              AND (SELECT count(*) FROM live)=n AND (SELECT count(*) FROM matching)=n;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION structured_revision.record_publication() FROM PUBLIC;
        CREATE CONSTRAINT TRIGGER structured_record_publication
            AFTER UPDATE ON public.flyquery_bulk_operations
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (
                NEW.source_attempt_id IS NOT NULL AND NEW.status='committed' AND OLD.status='prepared'
            ) EXECUTE FUNCTION structured_revision.record_publication();
    """)


def downgrade():
    raise RuntimeError("Retain dataset membership evidence and apply a reviewed forward migration")
