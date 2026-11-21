# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bind native document promotion to its selected embedding set and source vectors.

Private clocks survive deletes and set switches. Existing receipts have no vector
witness and cannot be retroactively certified. No vector payload is backfilled.
"""

from alembic import op

revision = "0028_vector_publication"
down_revision = "0027_writer_policy_cutover"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        CREATE TABLE canon_revision.vector_scopes (
            tenant_id text NOT NULL, workspace_id text NOT NULL, active_set_id text,
            revision bigint NOT NULL DEFAULT 1,
            PRIMARY KEY (tenant_id, workspace_id)
        );
        CREATE TABLE canon_revision.vector_sources (
            tenant_id text NOT NULL, workspace_id text NOT NULL,
            set_id text NOT NULL, source_id text NOT NULL, revision bigint NOT NULL DEFAULT 1,
            PRIMARY KEY (tenant_id, workspace_id, set_id, source_id)
        );
        ALTER TABLE canon_revision.promotions ADD COLUMN vector_scope_revision bigint,
            ADD COLUMN vector_set_id text, ADD COLUMN vector_revision bigint;

        CREATE FUNCTION canon_revision.track_vector_scope() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND (NEW.tenant_id,NEW.id,NEW.active_embedding_set_id)
                IS NOT DISTINCT FROM (OLD.tenant_id,OLD.id,OLD.active_embedding_set_id) THEN
                RETURN NULL;
            END IF;
            IF TG_OP <> 'INSERT' AND (TG_OP='DELETE' OR (OLD.tenant_id,OLD.id)
                    IS DISTINCT FROM (NEW.tenant_id,NEW.id)) THEN
                INSERT INTO canon_revision.vector_scopes AS s (tenant_id,workspace_id,active_set_id)
                    VALUES (OLD.tenant_id,OLD.id,NULL)
                    ON CONFLICT (tenant_id,workspace_id) DO UPDATE
                    SET active_set_id=NULL,revision=s.revision+1;
            END IF;
            IF TG_OP <> 'DELETE' THEN
                INSERT INTO canon_revision.vector_scopes AS s (tenant_id,workspace_id,active_set_id)
                    VALUES (NEW.tenant_id,NEW.id,NEW.active_embedding_set_id)
                    ON CONFLICT (tenant_id,workspace_id) DO UPDATE
                    SET active_set_id=excluded.active_set_id,revision=s.revision+1;
            END IF;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.track_vector_scope() FROM PUBLIC;
        CREATE TRIGGER track_vector_scope AFTER INSERT OR UPDATE OR DELETE ON public.canon_workspaces
            FOR EACH ROW EXECUTE FUNCTION canon_revision.track_vector_scope();

        CREATE FUNCTION canon_revision.track_set_definition() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            -- Before the first post-upgrade promotion the workspace clock can
            -- still be absent. Create it even for a writer that later rolls back.
            IF TG_OP <> 'INSERT' THEN
                INSERT INTO canon_revision.vector_scopes (tenant_id,workspace_id,active_set_id)
                    SELECT tenant_id,id,active_embedding_set_id FROM public.canon_workspaces
                    WHERE (tenant_id,id)=(OLD.tenant_id,OLD.workspace_id) ON CONFLICT DO NOTHING;
                UPDATE canon_revision.vector_scopes SET revision=revision+1
                 WHERE (tenant_id,workspace_id,active_set_id)=(OLD.tenant_id,OLD.workspace_id,OLD.id);
            END IF;
            IF TG_OP='INSERT' OR (TG_OP='UPDATE' AND (OLD.tenant_id,OLD.workspace_id,OLD.id)
                        IS DISTINCT FROM (NEW.tenant_id,NEW.workspace_id,NEW.id)) THEN
                INSERT INTO canon_revision.vector_scopes (tenant_id,workspace_id,active_set_id)
                    SELECT tenant_id,id,active_embedding_set_id FROM public.canon_workspaces
                    WHERE (tenant_id,id)=(NEW.tenant_id,NEW.workspace_id) ON CONFLICT DO NOTHING;
                UPDATE canon_revision.vector_scopes SET revision=revision+1
                 WHERE (tenant_id,workspace_id,active_set_id)=(NEW.tenant_id,NEW.workspace_id,NEW.id);
            END IF;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.track_set_definition() FROM PUBLIC;
        CREATE TRIGGER track_set_definition AFTER INSERT OR DELETE OR UPDATE OF
            tenant_id,workspace_id,id,provider,model,dimensions,status,config_fingerprint,index_name
            ON public.canon_embedding_sets FOR EACH ROW
            EXECUTE FUNCTION canon_revision.track_set_definition();

        CREATE FUNCTION canon_revision.track_vector_rows() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE inputs text; target record;
        BEGIN
            inputs := CASE TG_OP WHEN 'DELETE' THEN 'SELECT * FROM old_vectors'
                      WHEN 'INSERT' THEN 'SELECT * FROM new_vectors'
                      ELSE 'SELECT * FROM old_vectors UNION ALL SELECT * FROM new_vectors' END;
            -- Bind IDs to canonical chunk membership. Missing or inconsistent ownership
            -- invalidates the workspace clock instead of trusting vector metadata.
            FOR target IN EXECUTE
                'SELECT DISTINCT split_part(v.namespace,''/'',2) AS tenant, '
                'split_part(v.namespace,''/'',4) AS workspace, v.set_id, '
                'CASE WHEN (v.metadata->>''doc_id'' IS NULL OR v.metadata->>''doc_id''=c.source_id) '
                'AND (v.metadata->>''source_id'' IS NULL OR v.metadata->>''source_id''=c.source_id) '
                'THEN c.source_id END AS source FROM (' || inputs || ') v '
                'LEFT JOIN LATERAL (SELECT source_id FROM public.canon_chunks WHERE id=v.id AND '
                'tenant_id=split_part(v.namespace,''/'',2) AND workspace_id=split_part(v.namespace,''/'',4) '
                'FOR SHARE) c ON true '
                'ORDER BY tenant,workspace,source NULLS FIRST,set_id'
            LOOP
                IF target.source IS NULL THEN
                    INSERT INTO canon_revision.vector_scopes AS s (tenant_id,workspace_id,active_set_id)
                        VALUES (target.tenant,target.workspace,(SELECT active_embedding_set_id
                            FROM public.canon_workspaces
                            WHERE tenant_id=target.tenant AND id=target.workspace))
                        ON CONFLICT (tenant_id,workspace_id) DO UPDATE SET revision=s.revision+1;
                ELSE
                    INSERT INTO canon_revision.vector_sources AS v
                        (tenant_id,workspace_id,set_id,source_id)
                        VALUES (target.tenant,target.workspace,target.set_id,target.source)
                        ON CONFLICT (tenant_id,workspace_id,set_id,source_id)
                        DO UPDATE SET revision=v.revision+1;
                END IF;
            END LOOP;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.track_vector_rows() FROM PUBLIC;
    """)
    op.execute("""
        CREATE FUNCTION canon_revision.track_chunk_membership() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE inputs text; member record;
        BEGIN
            inputs := CASE TG_OP
                WHEN 'DELETE' THEN 'SELECT tenant_id,workspace_id,source_id FROM old_chunks'
                WHEN 'INSERT' THEN 'SELECT tenant_id,workspace_id,source_id FROM new_chunks'
                ELSE 'SELECT tenant_id,workspace_id,source_id FROM old_chunks UNION ALL '
                     'SELECT tenant_id,workspace_id,source_id FROM new_chunks' END;
            FOR member IN EXECUTE 'SELECT DISTINCT * FROM (' || inputs || ') c ORDER BY 1,2,3'
            LOOP
                UPDATE canon_revision.source_roots SET revision=revision+1
                    WHERE (tenant_id,workspace_id,source_id)=
                          (member.tenant_id,member.workspace_id,member.source_id);
            END LOOP;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.track_chunk_membership() FROM PUBLIC;
    """)
    for operation, changes in (
        ("INSERT", "NEW TABLE AS new_vectors"),
        ("DELETE", "OLD TABLE AS old_vectors"),
        ("UPDATE", "OLD TABLE AS old_vectors NEW TABLE AS new_vectors"),
    ):
        op.execute(
            f"CREATE TRIGGER track_vectors_{operation.lower()} AFTER {operation} "
            f"ON public.canon_chunk_vectors REFERENCING {changes} "
            "FOR EACH STATEMENT EXECUTE FUNCTION canon_revision.track_vector_rows()"
        )
        chunk_changes = changes.replace("vectors", "chunks")
        op.execute(
            f"CREATE TRIGGER track_chunk_membership_{operation.lower()} AFTER {operation} "
            f"ON public.canon_chunks REFERENCING {chunk_changes} "
            "FOR EACH STATEMENT EXECUTE FUNCTION canon_revision.track_chunk_membership()"
        )
    op.execute("""
        CREATE FUNCTION canon_revision.stamp_vector_revision() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE expected integer; actual bigint; indexed bigint;
        BEGIN
            INSERT INTO canon_revision.vector_scopes (tenant_id,workspace_id,active_set_id)
                VALUES (NEW.tenant_id,NEW.workspace_id,(SELECT active_embedding_set_id
                    FROM public.canon_workspaces
                    WHERE tenant_id=NEW.tenant_id AND id=NEW.workspace_id))
                ON CONFLICT (tenant_id,workspace_id) DO NOTHING;
            SELECT active_set_id,revision INTO STRICT NEW.vector_set_id,NEW.vector_scope_revision
                FROM canon_revision.vector_scopes
                WHERE tenant_id=NEW.tenant_id AND workspace_id=NEW.workspace_id
                FOR SHARE;
            IF NEW.vector_set_id IS NOT NULL THEN
                INSERT INTO canon_revision.vector_sources (tenant_id,workspace_id,set_id,source_id)
                    VALUES (NEW.tenant_id,NEW.workspace_id,NEW.vector_set_id,NEW.source_id)
                    ON CONFLICT DO NOTHING;
                SELECT revision INTO STRICT NEW.vector_revision FROM canon_revision.vector_sources
                    WHERE (tenant_id,workspace_id,set_id,source_id)=
                        (NEW.tenant_id,NEW.workspace_id,NEW.vector_set_id,NEW.source_id) FOR SHARE;
            END IF;
            SELECT n_chunks INTO STRICT expected FROM public.canon_sources
                WHERE (tenant_id,workspace_id,id)=(NEW.tenant_id,NEW.workspace_id,NEW.source_id);
            SELECT count(*), count(v.id) INTO actual,indexed FROM public.canon_chunks c
                LEFT JOIN public.canon_embedding_sets e
                    ON (e.tenant_id,e.workspace_id,e.id)=(c.tenant_id,c.workspace_id,NEW.vector_set_id)
                    AND e.status='active'
                LEFT JOIN public.canon_chunk_vectors v
                    ON (v.set_id,v.id)=(e.id,c.id) AND v.namespace='t/'||c.tenant_id||'/w/'||c.workspace_id
                    AND v.dim=e.dimensions AND v.text=c.content AND v.metadata->>'source_id'=c.source_id
                    AND v.metadata->>'doc_id'=c.source_id
                WHERE (c.tenant_id,c.workspace_id,c.source_id)=(NEW.tenant_id,NEW.workspace_id,NEW.source_id);
            IF expected IS DISTINCT FROM actual OR actual<>indexed THEN
                RAISE EXCEPTION 'Incomplete source vector projection' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.stamp_vector_revision() FROM PUBLIC;
        CREATE TRIGGER stamp_vector_revision BEFORE INSERT ON canon_revision.promotions
            FOR EACH ROW EXECUTE FUNCTION canon_revision.stamp_vector_revision();

        CREATE OR REPLACE FUNCTION canon_revision.hold_promotion(
            tenant text, workspace text, source text, operation text, attempt text,
            descriptor text, version text, extraction text
        ) RETURNS boolean LANGUAGE plpgsql VOLATILE STRICT SECURITY INVOKER SET search_path=pg_catalog AS $$
        DECLARE selected_set text; selected_revision bigint;
        BEGIN
            SELECT proof.vector_set_id,proof.vector_revision INTO selected_set,selected_revision
            FROM canon_revision.promotions proof
            JOIN canon_revision.source_roots root USING (tenant_id,workspace_id,source_id)
            JOIN canon_revision.vector_scopes vector_scope USING (tenant_id,workspace_id)
            WHERE (proof.tenant_id,proof.workspace_id,proof.source_id,proof.operation_id,
                   proof.attempt_id,proof.descriptor_sha256,proof.version_id,proof.extraction_id) =
                  (tenant,workspace,source,operation,attempt,descriptor,version,extraction)
              AND (root.incarnation,root.revision)=(proof.incarnation,proof.revision)
              AND proof.vector_scope_revision=vector_scope.revision
              AND proof.vector_set_id IS NOT DISTINCT FROM vector_scope.active_set_id
              AND NOT EXISTS (SELECT 1 FROM canon_revision.writer_policy p
                  WHERE p.epoch IS NOT NULL AND p.epoch IS DISTINCT FROM proof.writer_epoch)
            FOR SHARE OF root,vector_scope;
            IF NOT FOUND THEN RETURN false; END IF;
            IF selected_set IS NULL THEN RETURN true; END IF;
            PERFORM 1 FROM canon_revision.vector_sources v
                WHERE (v.tenant_id,v.workspace_id,v.set_id,v.source_id,v.revision)=
                      (tenant,workspace,selected_set,source,selected_revision) FOR SHARE;
            RETURN FOUND;
        END $$;
    """)


def downgrade() -> None:
    raise RuntimeError("Preserve vector publication evidence and use a forward migration")
