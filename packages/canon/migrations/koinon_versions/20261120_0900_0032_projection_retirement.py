# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Fence operator-approved physical retirement while preserving the canonical replay journal."""

from alembic import op

revision = "0032_projection_retirement"
down_revision = "0031_projection_recovery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        CREATE TABLE canon_revision.projection_retirement (
            generation_id uuid PRIMARY KEY REFERENCES canon_revision.projection_targets,
            collection_id uuid NOT NULL,
            release_after timestamptz NOT NULL,
            fence bigint NOT NULL DEFAULT 0,
            lease_until timestamptz,
            removed_at timestamptz
        );
        REVOKE ALL ON canon_revision.projection_retirement FROM PUBLIC;

        CREATE FUNCTION canon_revision.protect_retired_target() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            IF OLD.state='retired' AND NEW IS DISTINCT FROM OLD THEN
                RAISE EXCEPTION 'Retired projection targets are immutable' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER protect_retired_target BEFORE UPDATE ON canon_revision.projection_targets
            FOR EACH ROW EXECUTE FUNCTION canon_revision.protect_retired_target();

        CREATE FUNCTION canon_revision.release_projection_retention(
            t text,w text,g uuid,revision bigint,inc text,collection uuid,after_time timestamptz)
        RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            PERFORM canon_revision.projection_scope(t,w);
            PERFORM 1 FROM canon_revision.projection_targets
                WHERE (tenant_id,workspace_id,generation_id)=(t,w,g) AND state='retired'
                  AND (target->>'route_revision')::bigint=revision
                  AND target->>'collection_incarnation'=inc
                FOR SHARE;
            IF NOT FOUND THEN RETURN false; END IF;
            INSERT INTO canon_revision.projection_retirement AS r(generation_id,collection_id,release_after)
                VALUES (g,collection,after_time)
                ON CONFLICT (generation_id) DO UPDATE SET release_after=excluded.release_after
                WHERE r.fence=0 AND r.collection_id=excluded.collection_id;
            RETURN FOUND;
        END $$;

        CREATE FUNCTION canon_revision.hold_projection_retention(t text,w text,g uuid) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            PERFORM canon_revision.projection_scope(t,w);
            DELETE FROM canon_revision.projection_retirement r USING canon_revision.projection_targets p
                WHERE r.generation_id=g AND r.fence=0 AND p.generation_id=g AND
                      (p.tenant_id,p.workspace_id)=(t,w);
            RETURN FOUND;
        END $$;

        CREATE FUNCTION canon_revision.removable_projection(
            t text,w text,g uuid,revision bigint,inc text) RETURNS jsonb
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        DECLARE j jsonb;
        BEGIN
            PERFORM canon_revision.projection_scope(t,w);
            SELECT p.target INTO j FROM canon_revision.projection_targets p
                WHERE (p.tenant_id,p.workspace_id,p.generation_id)=(t,w,g) AND p.state='retired';
            IF NOT FOUND THEN RETURN NULL; END IF;
            -- Follow the publication lock order before rechecking the route and generation.
            PERFORM 1 FROM canon_revision.source_roots r JOIN public.canon_source_heads h
                USING (tenant_id,workspace_id,source_id)
                WHERE (r.tenant_id,r.workspace_id,r.source_id)=(t,w,j->>'source_id')
                  AND h.version_id IS DISTINCT FROM j->>'version_id'
                  AND h.extraction_id IS DISTINCT FROM j->>'extraction_id' FOR SHARE OF r,h;
            IF NOT FOUND THEN RETURN NULL; END IF;
            PERFORM 1 FROM canon_revision.projection_routes
                WHERE (tenant_id,workspace_id,route_revision,collection_incarnation)=(t,w,revision,inc)
                      AND enabled FOR SHARE;
            IF NOT FOUND THEN RETURN NULL; END IF;
            SELECT p.target INTO j FROM canon_revision.projection_targets p
                WHERE (p.tenant_id,p.workspace_id,p.generation_id)=(t,w,g) AND p.state='retired'
                  AND (p.target->>'route_revision')::bigint=revision
                  AND p.target->>'collection_incarnation'=inc FOR SHARE;
            IF NOT FOUND THEN RETURN NULL; END IF;
            IF EXISTS (SELECT FROM canon_revision.projection_readers
                       WHERE generation_id=g AND expires_at>clock_timestamp())
                OR EXISTS (SELECT FROM canon_revision.projection_targets p
                           WHERE (tenant_id,workspace_id,source_id)=(t,w,j->>'source_id')
                             AND state IN ('prepared','failed')
                             AND (p.target->>'expected_version_id'=j->>'version_id' OR
                                  p.target->>'expected_extraction_id'=j->>'extraction_id'))
            THEN RETURN NULL; END IF;
            RETURN j;
        END $$;
        CREATE INDEX projection_replay_predecessors ON canon_revision.projection_targets
            (tenant_id,workspace_id,source_id) WHERE state IN ('prepared','failed');

        CREATE FUNCTION canon_revision.claim_projection_retirement(
            t text,w text,g uuid,revision bigint,inc text,collection uuid) RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE token bigint;
        BEGIN
            IF canon_revision.removable_projection(t,w,g,revision,inc) IS NULL THEN RETURN NULL; END IF;
            UPDATE canon_revision.projection_retirement SET fence=fence+1,
                         lease_until=clock_timestamp()+interval '2 minutes'
                WHERE generation_id=g AND collection_id=collection AND removed_at IS NULL
                  AND release_after<=clock_timestamp()
                  AND (lease_until IS NULL OR lease_until<=clock_timestamp())
                RETURNING fence INTO token;
            RETURN token;
        END $$;

        CREATE FUNCTION canon_revision.open_projection_retirement(
            t text,w text,g uuid,revision bigint,inc text,collection uuid,token bigint) RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE j jsonb; keys jsonb;
        BEGIN
            j := canon_revision.removable_projection(t,w,g,revision,inc);
            IF j IS NULL THEN RETURN NULL; END IF;
            PERFORM 1 FROM canon_revision.projection_retirement WHERE generation_id=g AND fence=token
                AND collection_id=collection AND removed_at IS NULL AND lease_until>clock_timestamp()
                AND release_after<=clock_timestamp() FOR UPDATE;
            IF NOT FOUND THEN RETURN NULL; END IF;
            SELECT coalesce(jsonb_agg(e.value->>'id'),'[]'::jsonb) INTO keys
              FROM canon_revision.projection_targets p,
                   LATERAL jsonb_array_elements(p.payload::jsonb->'records') e(value)
              WHERE p.generation_id=g;
            RETURN jsonb_build_object('ids',keys,'record_count',(j->>'record_count')::integer);
        END $$;

        CREATE FUNCTION canon_revision.finish_projection_retirement(
            t text,w text,g uuid,revision bigint,inc text,collection uuid,token bigint) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            IF canon_revision.removable_projection(t,w,g,revision,inc) IS NULL THEN RETURN false; END IF;
            UPDATE canon_revision.projection_retirement SET removed_at=clock_timestamp(),lease_until=NULL
                WHERE generation_id=g AND fence=token AND token>0 AND collection_id=collection
                  AND removed_at IS NULL AND lease_until>clock_timestamp();
            RETURN FOUND;
        END $$;
    """)
    for signature in (
        "protect_retired_target()",
        "release_projection_retention(text,text,uuid,bigint,text,uuid,timestamptz)",
        "hold_projection_retention(text,text,uuid)",
        "removable_projection(text,text,uuid,bigint,text)",
        "claim_projection_retirement(text,text,uuid,bigint,text,uuid)",
        "open_projection_retirement(text,text,uuid,bigint,text,uuid,bigint)",
        "finish_projection_retirement(text,text,uuid,bigint,text,uuid,bigint)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION canon_revision.{signature} FROM PUBLIC")


def downgrade() -> None:
    raise RuntimeError("Retain retirement fences and canonical history and apply a forward repair")
