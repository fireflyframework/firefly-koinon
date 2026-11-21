# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Publish bounded worker observations and retain one private sentinel per storage route."""

from alembic import op

revision = "koinon_0072_folder_readiness"
down_revision = "koinon_0071_adoption_producer"


def _native_trigger_rows():
    rows = []
    for domain, tables, evidence in (
        (
            "canon",
            (
                "canon_sources",
                "canon_source_heads",
                "canon_source_artifacts",
                "canon_source_versions",
                "canon_source_extractions",
                "canon_source_parts",
                "canon_source_transform_steps",
                "canon_source_lineage_events",
                "canon_chunks",
            ),
            "promotions",
        ),
        (
            "structured",
            (
                "flyquery_datasets",
                "flyquery_files",
                "flyquery_tables",
                "flyquery_schema_snapshots",
                "flyquery_bulk_operations",
                "flyquery_lineage_artifacts",
                "flyquery_lineage_runs",
                "flyquery_lineage_steps",
                "flyquery_snapshot_lineage",
            ),
            "publications",
        ),
    ):
        schema = domain + "_revision"

        def trigger(relation, name, function, domain=domain, schema=schema):
            rows.append((domain, relation, name, schema + "." + function + "()"))

        trigger(
            schema + ".writer_policy",
            "fence_writer_policy_cutover",
            "fence_writer_policy_cutover",
        )
        trigger(schema + "." + evidence, "stamp_writer_epoch", "stamp_writer_epoch")
        for name in tables:
            for guard in ("guard_writer_statement", "guard_writer_row"):
                trigger("public." + name, guard, "check_writer")
        if domain == "canon":
            for name in ("canon_sources", "canon_source_heads"):
                trigger("public." + name, "canon_touch_root", "touch_source")
            trigger(
                "public.canon_source_lineage_events",
                "canon_record_promotion",
                "record_promotion",
            )
            trigger(
                schema + ".promotions", "stamp_vector_revision", "stamp_vector_revision"
            )
            trigger(
                "public.canon_workspaces", "track_vector_scope", "track_vector_scope"
            )
            trigger(
                "public.canon_embedding_sets",
                "track_set_definition",
                "track_set_definition",
            )
            for action in ("insert", "update", "delete"):
                trigger(
                    "public.canon_chunk_vectors",
                    "track_vectors_" + action,
                    "track_vector_rows",
                )
                trigger(
                    "public.canon_chunks",
                    "track_chunk_membership_" + action,
                    "track_chunk_membership",
                )
        else:
            for name in (
                "flyquery_datasets",
                "flyquery_files",
                "flyquery_tables",
                "flyquery_schema_snapshots",
            ):
                trigger("public." + name, "structured_touch_dataset", "touch_dataset")
                trigger(
                    "public." + name, "structured_preserve_revision", "prevent_truncate"
                )
            trigger(
                "public.flyquery_bulk_operations",
                "structured_lock_commit",
                "touch_dataset",
            )
            trigger(
                "public.flyquery_bulk_operations",
                "structured_record_publication",
                "record_publication",
            )
    # These literals come exclusively from the migration's fixed catalog of installed objects.
    return ", ".join(
        "(" + ", ".join(repr(value) for value in row) + ")" for row in rows
    )


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Folder worker observations require PostgreSQL")
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    op.execute("""
        CREATE TABLE public.koinon_folder_retention_probes (
            route_sha256 text PRIMARY KEY CHECK (route_sha256 ~ '^[0-9a-f]{64}$'),
            operation_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
            reference jsonb CHECK (jsonb_typeof(reference)='object' AND pg_column_size(reference)<=16384),
            created_at timestamptz, verified_at timestamptz,
            CHECK (created_at IS NULL OR reference IS NOT NULL)
        );
        CREATE TABLE public.koinon_folder_worker_readiness (
            instance_id uuid PRIMARY KEY, observation_id uuid NOT NULL UNIQUE,
            protocol integer NOT NULL DEFAULT 1 CHECK(protocol=1), worker_login name NOT NULL,
            database_oid oid NOT NULL, observed_at timestamptz NOT NULL, expires_at timestamptz NOT NULL,
            reason text CHECK (reason IN ('installation_unavailable','processing_changed',
                'retention_unavailable','native_publication_unavailable','worker_unavailable')),
            routing_revision text CHECK(routing_revision ~ '^[0-9a-f]{64}$'),
            route_sha256 text REFERENCES public.koinon_folder_retention_probes(route_sha256),
            processors jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(processors)='object'
                AND pg_column_size(processors)<=1024),
            native_epochs jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(native_epochs)='object'
                AND pg_column_size(native_epochs)<=512),
            native_logins jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(native_logins)='object'
                AND pg_column_size(native_logins)<=512),
            CHECK(reason IS NOT NULL OR (route_sha256 IS NOT NULL AND routing_revision IS NOT NULL
                AND native_epochs <> '{}'::jsonb AND processors <> '{}'::jsonb AND native_logins <> '{}'::jsonb))
        );
        CREATE INDEX ix_folder_worker_expiry ON public.koinon_folder_worker_readiness(expires_at);
        REVOKE ALL ON public.koinon_folder_worker_readiness,public.koinon_folder_retention_probes FROM PUBLIC;
        CREATE FUNCTION public.koinon_stamp_folder_readiness() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            IF TG_OP='DELETE' THEN
                PERFORM pg_advisory_xact_lock(hashtextextended(OLD.instance_id::text,7521));
                RETURN OLD;
            END IF;
            IF TG_OP='UPDATE' AND NEW.instance_id <> OLD.instance_id THEN
                RAISE EXCEPTION 'Worker identity changed' USING ERRCODE='23514';
            END IF;
            PERFORM pg_advisory_xact_lock(hashtextextended(NEW.instance_id::text,7521));
            IF NEW.reason IS NULL AND NOT EXISTS (
                SELECT FROM public.koinon_folder_retention_probes p WHERE p.route_sha256=NEW.route_sha256
                AND p.reference IS NOT NULL AND p.verified_at > clock_timestamp()-interval '90 seconds'
            ) THEN RAISE EXCEPTION 'Retained probe has no fresh read verification' USING ERRCODE='23514'; END IF;
            NEW.observation_id=gen_random_uuid();
            NEW.observed_at=clock_timestamp();
            NEW.expires_at=NEW.observed_at+interval '90 seconds';
            NEW.worker_login=current_user;
            SELECT oid INTO STRICT NEW.database_oid FROM pg_database WHERE datname=current_database();
            RETURN NEW;
        END $$;
        CREATE TRIGGER stamp_folder_readiness BEFORE INSERT OR UPDATE OR DELETE
            ON public.koinon_folder_worker_readiness FOR EACH ROW EXECUTE FUNCTION public.koinon_stamp_folder_readiness();
        CREATE FUNCTION public.koinon_guard_folder_probe() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            IF TG_OP='INSERT' THEN
                NEW.created_at=NULL; NEW.verified_at=NULL; NEW.reference=NULL;
            ELSIF (NEW.route_sha256,NEW.operation_id) IS DISTINCT FROM (OLD.route_sha256,OLD.operation_id)
                OR (OLD.reference IS NOT NULL AND NEW.reference IS DISTINCT FROM OLD.reference) THEN
                RAISE EXCEPTION 'Retained worker probe cannot be replaced' USING ERRCODE='23514';
            ELSIF NEW.reference IS NOT NULL THEN
                IF OLD.reference IS NOT NULL OR NEW.created_at IS NULL THEN NEW.created_at=OLD.created_at;
                ELSE NEW.created_at=clock_timestamp(); END IF;
                NEW.verified_at=clock_timestamp();
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER guard_folder_probe BEFORE INSERT OR UPDATE ON public.koinon_folder_retention_probes
            FOR EACH ROW EXECUTE FUNCTION public.koinon_guard_folder_probe();
        REVOKE ALL ON FUNCTION public.koinon_guard_folder_probe(),public.koinon_stamp_folder_readiness() FROM PUBLIC;
    """)
    op.execute(
        """
        CREATE FUNCTION public.koinon_folder_publication_epochs() RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE result jsonb:='{}'; domain text; mode text; epoch uuid; hold regprocedure; policy regclass;
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner
                JOIN pg_trigger t ON t.tgfoid=p.oid
                WHERE p.oid=to_regprocedure('public.koinon_hold_claimed_native_publication()')
                  AND p.prosecdef AND r.rolname=current_user
                  AND NOT EXISTS (SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
                      WHERE a.grantee<>p.proowner AND a.privilege_type='EXECUTE')
                  AND NOT EXISTS (SELECT FROM pg_database d WHERE d.datdba=r.oid)
                  AND NOT EXISTS (SELECT FROM pg_namespace n WHERE n.nspowner=r.oid)
                  AND NOT EXISTS (SELECT FROM pg_class c WHERE c.relowner=r.oid)
                  AND NOT
                    (r.rolcanlogin OR r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls)
                  AND NOT EXISTS (SELECT FROM pg_auth_members m WHERE m.member=r.oid OR m.roleid=r.oid)
                  AND t.tgrelid=to_regclass('public.koinon_content_publication_transactions')
                  AND t.tgname='koinon_hold_claimed_native_publication' AND t.tgenabled IN ('A','O')
            ) THEN RETURN result; END IF;
            FOREACH domain IN ARRAY ARRAY['canon','structured'] LOOP
                mode=CASE domain WHEN 'canon' THEN 'document' ELSE 'dataset' END;
                IF to_regnamespace(domain||'_revision') IS NULL THEN CONTINUE; END IF;
                hold=to_regprocedure(CASE domain WHEN 'canon' THEN
                    'canon_revision.hold_promotion(text,text,text,text,text,text,text,text)'
                    ELSE 'structured_revision.hold_publication(text,uuid,uuid,uuid,uuid,text,text,jsonb)' END);
                policy=to_regclass(domain||'_revision.writer_policy');
                IF hold IS NULL OR policy IS NULL OR NOT has_function_privilege(current_user,hold,'EXECUTE')
                    OR NOT has_column_privilege(current_user,policy,'epoch','SELECT') THEN CONTINUE; END IF;
                IF domain='structured' AND has_function_privilege(current_user,
                    to_regprocedure('public.koinon_json_sha256(jsonb)'),'EXECUTE') IS NOT TRUE THEN CONTINUE; END IF;
                IF EXISTS (
                    SELECT FROM (VALUES
                        ('primary','public.koinon_content_publication_baselines','SELECT',
                         'attempt_id evidence_version processing_resolution_id tenant_id descriptor_sha256'),
                        ('primary','public.koinon_content_imports','SELECT',
                         'id tenant_id source_id content_operation_id intake_item_id'),
                        ('canon','public.canon_source_versions','SELECT',
                         'id tenant_id workspace_id source_id artifact_id logical_key operation_id'),
                        ('canon','public.canon_source_artifacts','SELECT',
                         'id tenant_id workspace_id source_id object_key sha256 bytes'),
                        ('canon','public.canon_source_extractions','SELECT',
                         'id tenant_id workspace_id source_id version_id purpose projection'),
                        ('canon','canon_revision.source_roots','SELECT','*'),
                        ('canon','canon_revision.source_roots','UPDATE','revision'),
                        ('canon','canon_revision.promotions','SELECT','*'),
                        ('canon','canon_revision.vector_scopes','SELECT','tenant_id workspace_id active_set_id revision'),
                        ('canon','canon_revision.vector_scopes','UPDATE','revision'),
                        ('canon','canon_revision.vector_sources','SELECT','tenant_id workspace_id set_id source_id revision'),
                        ('canon','canon_revision.vector_sources','UPDATE','revision'),
                        ('structured','public.flyquery_bulk_operations','SELECT',
                         'id tenant_id workspace_id dataset_id file_id catalog_file_version_id receipt_json status'),
                        ('structured','structured_revision.dataset_roots','SELECT','*'),
                        ('structured','structured_revision.dataset_roots','UPDATE','revision'),
                        ('structured','structured_revision.publications','SELECT','*')
                    ) required(backend,relation,privilege,columns)
                    CROSS JOIN LATERAL unnest(string_to_array(required.columns,' ')) AS needed(col)
                    WHERE required.backend IN ('primary',domain) AND CASE WHEN needed.col='*'
                      THEN has_table_privilege(current_user,to_regclass(required.relation),required.privilege)
                      ELSE has_column_privilege(current_user,to_regclass(required.relation),needed.col,required.privilege)
                      END IS NOT TRUE
                ) THEN CONTINUE; END IF;
                IF NOT has_schema_privilege(current_user,domain||'_revision','USAGE') OR EXISTS (
                    SELECT FROM (VALUES NATIVE_TRIGGER_ROWS) AS required(backend,relation,name,function)
                    WHERE required.backend=domain AND NOT EXISTS (SELECT FROM pg_trigger t
                        WHERE t.tgrelid=to_regclass(required.relation) AND t.tgname=required.name
                            AND t.tgfoid=to_regprocedure(required.function) AND t.tgenabled IN ('A','O'))
                ) THEN CONTINUE; END IF;
                EXECUTE format('SELECT epoch FROM %I.writer_policy',domain||'_revision') INTO STRICT epoch;
                IF epoch IS NOT NULL THEN result=result||jsonb_build_object(mode,epoch); END IF;
            END LOOP;
            RETURN result;
        END $$;
        REVOKE ALL ON FUNCTION public.koinon_folder_publication_epochs() FROM PUBLIC;
    """.replace("NATIVE_TRIGGER_ROWS", _native_trigger_rows())
    )


def downgrade():
    raise RuntimeError(
        "Keep retained sentinel identities and correct worker readiness forward"
    )
