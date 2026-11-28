"""Bind folder readiness to the selected workspace and its live document projection.

Expand before updating the API and worker. Existing observation rows describe canonical
pgvector. Enrolled workspaces require a refreshed observation from a projected worker.
"""

from alembic import op

revision = "koinon_0075_projection_route"
down_revision = "koinon_0074_projection_ack"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        ALTER TABLE public.koinon_folder_worker_readiness ADD COLUMN worker_projection jsonb,
        ADD CONSTRAINT ck_folder_worker_projection CHECK (worker_projection IS NULL OR (
            jsonb_typeof(worker_projection)='object' AND pg_column_size(worker_projection)<=2048
            AND worker_projection ?& ARRAY['route_revision','collection_incarnation']
            AND worker_projection - 'route_revision' - 'collection_incarnation'='{}'::jsonb
            AND jsonb_typeof(worker_projection->'route_revision')='number'
            AND (worker_projection->>'route_revision') ~ '^[1-9][0-9]{0,18}$'
            AND (worker_projection->'route_revision') <= to_jsonb(9223372036854775807::bigint)
            AND jsonb_typeof(worker_projection->'collection_incarnation')='string'
            AND length(worker_projection->>'collection_incarnation') BETWEEN 1 AND 256
        )) NOT VALID
    """)
    op.execute("""
        CREATE FUNCTION public.koinon_folder_projection_matches(
            tenant text, catalog_workspace text, worker_projection jsonb
        ) RETURNS boolean LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path=pg_catalog SET lock_timeout='2s' SET app.tenant_id='' SET app.workspace_id='' AS $$
        DECLARE
            inspect_only boolean := current_setting('transaction_read_only')::boolean;
            share_clause text := CASE WHEN inspect_only THEN '' ELSE ' FOR SHARE' END;
            existing_binding boolean := false;
            catalog_lock text := '';
            catalog_row boolean;
            binding record;
            native_live boolean;
            enrolled boolean;
            route jsonb;
        BEGIN
            IF tenant IS NULL OR catalog_workspace IS NULL OR pg_column_size(worker_projection)>2048 OR
                (worker_projection IS NOT NULL AND (worker_projection->>'route_revision')
                    !~ '^[1-9][0-9]{0,18}$') OR (NOT inspect_only AND
                current_setting('transaction_isolation') NOT IN ('read committed','read uncommitted'))
            THEN RETURN false; END IF;
            -- The FK on catalog_id takes KEY SHARE on insert. An exclusive row lock guards the
            -- absence of a domain binding as well as a move into this exact catalog workspace.
            IF NOT inspect_only THEN
                SELECT EXISTS(SELECT FROM public.lattice_domain_bindings
                    WHERE tenant_id=tenant AND catalog_id=catalog_workspace AND domain='canon') INTO existing_binding;
                catalog_lock := CASE WHEN existing_binding THEN ' FOR SHARE' ELSE ' FOR UPDATE' END;
            END IF;
            EXECUTE 'SELECT true FROM public.lattice_catalog WHERE id=$1 AND tenant_id=$2
                    AND kind=''workspace'' AND workspace_id=id AND parent_id IS NULL AND project_id IS NULL'
                ||catalog_lock
                INTO catalog_row USING catalog_workspace,tenant;
            IF catalog_row IS NOT TRUE THEN RETURN false; END IF;
            EXECUTE 'SELECT native_id,native_workspace_id,workspace_id,entity_kind FROM
                    public.lattice_domain_bindings WHERE tenant_id=$1 AND catalog_id=$2 AND domain=''canon'''
                ||share_clause INTO binding USING tenant,catalog_workspace;
            IF binding.native_id IS NULL THEN RETURN NOT existing_binding AND worker_projection IS NULL; END IF;
            IF binding.entity_kind<>'workspace' OR binding.workspace_id<>catalog_workspace
                OR binding.native_workspace_id<>binding.native_id THEN RETURN false; END IF;
            IF to_regclass('canon_revision.projection_routes') IS NULL OR
                to_regclass('canon_revision.vector_scopes') IS NULL THEN RETURN false; END IF;
            PERFORM set_config('app.tenant_id',tenant,true),set_config('app.workspace_id',binding.native_id,true);
            EXECUTE 'SELECT true FROM public.canon_workspaces WHERE tenant_id=$1 AND id=$2'
                ||share_clause INTO native_live USING tenant,binding.native_id;
            IF native_live IS NOT TRUE THEN RETURN false; END IF;
            EXECUTE 'SELECT projection_enrolled FROM canon_revision.vector_scopes WHERE tenant_id=$1 AND workspace_id=$2'
                ||share_clause INTO enrolled USING tenant,binding.native_id;
            IF enrolled IS NULL AND NOT inspect_only THEN
                -- A workspace predating vector tracking can lack its scope row. On this rare path
                -- fence the first route insertion and re-read the scope under READ COMMITTED.
                LOCK TABLE canon_revision.projection_routes IN SHARE MODE;
                SELECT s.projection_enrolled INTO enrolled FROM canon_revision.vector_scopes s
                    WHERE s.tenant_id=tenant AND s.workspace_id=binding.native_id FOR SHARE;
            END IF;
            IF enrolled IS NOT TRUE THEN RETURN worker_projection IS NULL; END IF;
            EXECUTE 'SELECT jsonb_build_object(''route_revision'',route_revision,
                      ''collection_incarnation'',collection_incarnation)
                      FROM canon_revision.projection_routes WHERE tenant_id=$1 AND workspace_id=$2 AND enabled'
                ||share_clause INTO route USING tenant,binding.native_id;
            RETURN route IS NOT NULL AND worker_projection IS NOT NULL AND route=worker_projection;
        END $$;
        REVOKE ALL ON FUNCTION public.koinon_folder_projection_matches(text,text,jsonb) FROM PUBLIC;
    """)


def downgrade():
    raise RuntimeError("Disable projected folder activation and repair the workspace route forward")
