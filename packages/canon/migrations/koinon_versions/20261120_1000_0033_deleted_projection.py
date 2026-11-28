# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Retire published Chroma generations when their owning source is deleted.

Existing orphan generations are recognized by exact ID during operator release.
Deployment needs no journal backfill. A rollback of a source deletion also
rolls back retirement. Keep the revision installed and use hold to cancel an
unclaimed release, or apply a forward repair after a claim.
"""

from alembic import op

revision = "0033_deleted_projection"
down_revision = "0032_projection_retirement"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        CREATE FUNCTION canon_revision.retire_deleted_source() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            -- canon_touch_root already locked this root. At most one generation is ready.
            -- Failed historical rows are classified by ID on an explicit operator release.
            UPDATE canon_revision.projection_targets SET state='retired'
            WHERE (tenant_id,workspace_id,source_id)=(OLD.tenant_id,OLD.workspace_id,OLD.id)
              AND state='ready';
            RETURN OLD;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.retire_deleted_source() FROM PUBLIC;
        CREATE TRIGGER retire_deleted_source AFTER DELETE ON public.canon_sources
            FOR EACH ROW EXECUTE FUNCTION canon_revision.retire_deleted_source();

        CREATE FUNCTION canon_revision.projection_detached(
            t text,w text,src text,lifetime bigint,v text,e text,deleted_only boolean
        ) RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        DECLARE current_lifetime bigint;
        BEGIN
            -- The same root protects deletes, reincarnation and native head changes.
            SELECT incarnation INTO current_lifetime FROM canon_revision.source_roots
              WHERE (tenant_id,workspace_id,source_id)=(t,w,src) FOR SHARE;
            IF NOT FOUND OR current_lifetime<lifetime THEN RETURN false; END IF;

            IF NOT EXISTS (SELECT FROM public.canon_sources WHERE (tenant_id,workspace_id,id)=(t,w,src)) THEN
                -- Canon keeps historical lineage heads after physical source deletion.
                RETURN true;
            END IF;
            IF deleted_only AND current_lifetime=lifetime THEN RETURN false; END IF;
            -- Reuse of a logical ID by itself cannot authorize physical removal.
            RETURN EXISTS (SELECT FROM public.canon_source_heads
                WHERE (tenant_id,workspace_id,source_id)=(t,w,src)
                  AND version_id IS DISTINCT FROM v AND extraction_id IS DISTINCT FROM e
                  AND (current_lifetime=lifetime OR (version_id IS NOT NULL AND extraction_id IS NOT NULL))
                FOR SHARE);
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.projection_detached(text,text,text,bigint,text,text,boolean)
            FROM PUBLIC;

        CREATE OR REPLACE FUNCTION canon_revision.release_projection_retention(
            t text,w text,g uuid,revision bigint,inc text,collection uuid,after_time timestamptz)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE candidate record;
        BEGIN
            PERFORM canon_revision.projection_scope(t,w);
            SELECT target,source_id,source_incarnation,state INTO candidate
                FROM canon_revision.projection_targets
                WHERE (tenant_id,workspace_id,generation_id)=(t,w,g)
                  AND (target->>'route_revision')::bigint=revision AND target->>'collection_incarnation'=inc
                  AND (state IN ('ready','retired') OR (state='failed' AND invalidated_at IS NOT NULL));
            IF NOT FOUND THEN RETURN false; END IF;
            IF candidate.state <> 'retired' THEN
                -- A pre-upgrade deletion may have left its published generation active.
                IF NOT canon_revision.projection_detached(
                    t,w,candidate.source_id,candidate.source_incarnation,
                    candidate.target->>'version_id',candidate.target->>'extraction_id',true)
                THEN RETURN false; END IF;
                UPDATE canon_revision.projection_targets SET state='retired' WHERE generation_id=g
                    AND (state='ready' OR (state='failed' AND invalidated_at IS NOT NULL));
            END IF;
            PERFORM 1 FROM canon_revision.projection_targets
                WHERE generation_id=g AND state='retired' FOR SHARE;
            IF NOT FOUND THEN RETURN false; END IF;
            INSERT INTO canon_revision.projection_retirement AS r(generation_id,collection_id,release_after)
                VALUES (g,collection,after_time)
                ON CONFLICT (generation_id) DO UPDATE SET release_after=excluded.release_after
                WHERE r.fence=0 AND r.collection_id=excluded.collection_id;
            RETURN FOUND;
        END $$;

        CREATE OR REPLACE FUNCTION canon_revision.removable_projection(
            t text,w text,g uuid,revision bigint,inc text) RETURNS jsonb
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        DECLARE candidate record;
        BEGIN
            PERFORM canon_revision.projection_scope(t,w);
            SELECT source_id,source_incarnation,target INTO candidate FROM canon_revision.projection_targets
                WHERE (tenant_id,workspace_id,generation_id)=(t,w,g) AND state='retired'
                  AND (target->>'route_revision')::bigint=revision AND target->>'collection_incarnation'=inc;
            IF NOT FOUND OR NOT canon_revision.projection_detached(t,w,candidate.source_id,
                candidate.source_incarnation,candidate.target->>'version_id',
                candidate.target->>'extraction_id',false) THEN RETURN NULL; END IF;
            PERFORM 1 FROM canon_revision.projection_routes
                WHERE (tenant_id,workspace_id,route_revision,collection_incarnation)=(t,w,revision,inc)
                  AND enabled FOR SHARE;
            IF NOT FOUND THEN RETURN NULL; END IF;
            -- Retired targets are immutable. Hold the target through remote collection.
            PERFORM 1 FROM canon_revision.projection_targets
                WHERE generation_id=g AND state='retired' FOR SHARE;
            IF NOT FOUND THEN RETURN NULL; END IF;
            IF EXISTS (SELECT FROM canon_revision.projection_readers
                       WHERE generation_id=g AND expires_at>clock_timestamp())
                OR EXISTS (SELECT FROM canon_revision.projection_targets p
                           WHERE (p.tenant_id,p.workspace_id,p.source_id)=(t,w,candidate.source_id)
                             AND p.state IN ('prepared','failed')
                             AND (p.target->>'expected_version_id'=candidate.target->>'version_id' OR
                                  p.target->>'expected_extraction_id'=candidate.target->>'extraction_id'))
            THEN RETURN NULL; END IF;
            RETURN candidate.target;
        END $$;
    """)


def downgrade() -> None:
    raise RuntimeError("Keep deletion retirement fences in place and apply a forward repair.")
