# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Hold the selected search generation until the primary acknowledgement commits."""

from alembic import op

revision = "0030_projection_ack"
down_revision = "0029_projection_journal"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        ALTER TABLE canon_revision.vector_scopes
            ADD COLUMN projection_enrolled boolean NOT NULL DEFAULT false;

        CREATE FUNCTION canon_revision.enroll_projection_workspace() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            -- The native hold already shares this scope row. First enrollment must write it,
            -- including when provisioning a route before the workspace is created.
            INSERT INTO canon_revision.vector_scopes(tenant_id,workspace_id,active_set_id,projection_enrolled)
                VALUES(NEW.tenant_id,NEW.workspace_id,
                    (SELECT active_embedding_set_id FROM public.canon_workspaces
                     WHERE (tenant_id,id)=(NEW.tenant_id,NEW.workspace_id)),true)
                ON CONFLICT (tenant_id,workspace_id) DO UPDATE SET projection_enrolled=true;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.enroll_projection_workspace() FROM PUBLIC;
        CREATE TRIGGER enroll_projection_workspace AFTER INSERT ON canon_revision.projection_routes
            FOR EACH ROW EXECUTE FUNCTION canon_revision.enroll_projection_workspace();

        INSERT INTO canon_revision.vector_scopes(tenant_id,workspace_id,active_set_id,projection_enrolled)
            SELECT r.tenant_id,r.workspace_id,w.active_embedding_set_id,true
            FROM canon_revision.projection_routes r LEFT JOIN public.canon_workspaces w
                ON (w.tenant_id,w.id)=(r.tenant_id,r.workspace_id)
            ON CONFLICT (tenant_id,workspace_id) DO UPDATE SET projection_enrolled=true;

        CREATE FUNCTION canon_revision.hold_acknowledged_projection(
            tenant text, workspace text, source text, operation text, attempt text, descriptor text,
            version text, extraction text, source_revision text, processor_revision text, chunks integer
        ) RETURNS boolean LANGUAGE plpgsql VOLATILE STRICT SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE enrolled boolean; embedding_set text; epoch bigint; route_incarnation text;
        BEGIN
            PERFORM canon_revision.projection_scope(tenant,workspace);
            SELECT s.projection_enrolled,s.active_set_id INTO enrolled,embedding_set
            FROM canon_revision.vector_scopes s
            WHERE (s.tenant_id,s.workspace_id)=(tenant,workspace) FOR SHARE;
            IF NOT FOUND THEN RETURN false; END IF;
            IF NOT enrolled THEN RETURN true; END IF;
            SELECT r.route_revision,r.collection_incarnation INTO epoch,route_incarnation
            FROM canon_revision.projection_routes r
            WHERE (r.tenant_id,r.workspace_id)=(tenant,workspace) AND r.enabled FOR SHARE;
            IF NOT FOUND THEN RETURN false; END IF;
            PERFORM 1 FROM canon_revision.projection_targets g
            JOIN canon_revision.promotions p USING (tenant_id,workspace_id,operation_id,source_id)
            WHERE (g.tenant_id,g.workspace_id,g.operation_id,g.source_id)=(tenant,workspace,operation,source)
              AND (p.attempt_id,p.descriptor_sha256,p.version_id,p.extraction_id,p.vector_set_id,
                   p.incarnation)=(attempt,descriptor,version,extraction,embedding_set,g.source_incarnation)
              AND g.state='ready' AND g.verified_at IS NOT NULL
              AND g.target @> jsonb_build_object(
                  'schema_version',1,'tenant_id',tenant,'workspace_id',workspace,'source_id',source,
                  'operation_id',operation,'attempt_id',attempt,'descriptor_sha256',descriptor,
                  'version_id',version,'extraction_id',extraction,'source_revision',source_revision,
                  'processor_revision',processor_revision,'record_count',chunks,'embedding_set_id',embedding_set,
                  'generation_id',g.generation_id,'route_revision',epoch,'collection_incarnation',route_incarnation)
            FOR SHARE OF g;
            RETURN FOUND;
        END $$;
        REVOKE ALL ON FUNCTION canon_revision.hold_acknowledged_projection(
            text,text,text,text,text,text,text,text,text,text,integer) FROM PUBLIC;
    """)


def downgrade() -> None:
    raise RuntimeError("Disable the Chroma route, keep enrollment and journal evidence, and repair forward")
