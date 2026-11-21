# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Retain verified original Memory authority and attachment identities.

Apply before upgrading publisher, API and maintenance processes, then reprovision
their existing roles. Existing answers keep their original hashes. A trusted
maintenance pass may supply a translation when the original material still matches.
"""

from alembic import op

revision = "koinon_0077_memory_originals"
down_revision = "koinon_0076_folder_visibility"
OWNER = "koinon_release_proof_owner"


def private_function(signature, definition):
    op.execute(definition)
    op.execute(f"ALTER FUNCTION public.{signature} OWNER TO {OWNER}")
    op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    op.execute("""
        CREATE TABLE public.koinon_memory_attachment_attestations (
            release_result_id varchar(64) NOT NULL,
            release_projection_version integer NOT NULL CHECK (release_projection_version=1),
            memory_projection_version integer NOT NULL CHECK (memory_projection_version=1),
            generation_id varchar(64) NOT NULL,
            dependency_run_id varchar(64) NOT NULL,
            original_attachment_sha256 varchar(64) NOT NULL CHECK (original_attachment_sha256 ~ '^[0-9a-f]{64}$'),
            native_snapshot_sha256 varchar(64) NOT NULL CHECK (native_snapshot_sha256 ~ '^[0-9a-f]{64}$'),
            links jsonb NOT NULL CHECK (jsonb_typeof(links)='array' AND jsonb_array_length(links)<=10),
            PRIMARY KEY(release_result_id,release_projection_version,memory_projection_version,dependency_run_id),
            FOREIGN KEY(release_result_id,release_projection_version,memory_projection_version)
                REFERENCES public.koinon_answer_memory_attestations
        )
    """)
    private_function(
        "koinon_original_memory_immutable()",
        """
        CREATE FUNCTION public.koinon_original_memory_immutable() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $$
        BEGIN
            IF TG_OP<>'INSERT' OR current_user<>'koinon_release_proof_owner' THEN
                RAISE EXCEPTION 'original Memory evidence is immutable' USING ERRCODE='42501'; END IF;
            RETURN NEW;
        END $$
    """,
    )
    # The old generic child trigger references NEW.release_result_id. An origin is keyed by
    # generation and has no such column, even when its table-name condition is false.
    op.execute(
        "DROP TRIGGER memory_immutable ON public.koinon_memory_origin_attestations"
    )
    op.execute(
        "DROP TRIGGER memory_no_truncate ON public.koinon_memory_origin_attestations"
    )
    for table in (
        "koinon_memory_origin_attestations",
        "koinon_memory_attachment_attestations",
    ):
        op.execute(
            f"CREATE TRIGGER original_immutable BEFORE INSERT OR UPDATE OR DELETE ON public.{table} "
            "FOR EACH ROW EXECUTE FUNCTION public.koinon_original_memory_immutable()"
        )
        op.execute(
            f"CREATE TRIGGER original_no_truncate BEFORE TRUNCATE ON public.{table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_original_memory_immutable()"
        )
    op.execute("REVOKE ALL ON public.koinon_memory_attachment_attestations FROM PUBLIC")
    op.execute(
        f"GRANT SELECT,INSERT ON public.koinon_memory_attachment_attestations TO {OWNER}"
    )
    op.execute(f"GRANT SELECT ON public.koinon_chat_attachment_links TO {OWNER}")
    # The isolated NOLOGIN proof owner reads all links of an already admitted run, including
    # malformed links that must prevent attesting an empty set. No runtime login gets this policy.
    op.execute(
        f"GRANT SELECT (id,tenant_id,subject,thread_id) ON public.koinon_chat_attachments TO {OWNER}"
    )
    op.execute(
        f"CREATE POLICY proof_original_links ON public.koinon_chat_attachment_links FOR SELECT TO {OWNER} USING (true)"
    )
    op.execute("""
        CREATE TRIGGER original_attachment_integrity_revision
        BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE ON public.koinon_memory_attachment_attestations
        FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_release_integrity_mutation()
    """)
    private_function(
        "koinon_original_attachment_groups(jsonb,boolean)",
        """
        CREATE FUNCTION public.koinon_original_attachment_groups(memories jsonb, bodies boolean)
        RETURNS TABLE(release_id text,association jsonb,originals jsonb) LANGUAGE sql STABLE
        SET search_path=pg_catalog SET TimeZone='UTC' AS $$
        WITH deps AS MATERIALIZED (
            SELECT m->>'release_id' AS key,m#>>'{manifest,generation_id}' AS generation,
                   d->>'run_id' AS run_id,d->>'attachment_sha256' AS original
            FROM jsonb_array_elements(memories) m,LATERAL jsonb_array_elements(m->'dependencies') d
        ), selected AS MATERIALIZED (
            SELECT l.run_id,l.ordinal,jsonb_build_object('run_id',l.run_id,'message_id',l.message_id,
                     'attachment_id',l.attachment_id,'tenant_id',l.tenant_id,'subject',l.subject,
                     'thread_id',l.thread_id,'ordinal',l.ordinal,'sha256',l.sha256,
                     'revision',l.revision,'snapshot',l.snapshot) AS link
              FROM (SELECT DISTINCT run_id FROM deps) r JOIN public.koinon_chat_attachment_links l USING(run_id)
            LIMIT 2001
        ), limits AS (
            SELECT count(*)<=2000 AND coalesce(sum(octet_length(link::text)),0)<=
                CASE WHEN bodies THEN 8388608 ELSE 33554432 END AS ok FROM selected
        ), projected AS MATERIALIZED (
            SELECT s.*,jsonb_build_object(
                'native_sha256',public.koinon_release_native_hash('original-attachment-link-v1',link),
                'filename_native_sha256',public.koinon_release_native_hash('original-attachment-name-v1',
                    link->'snapshot'->'filename'),
                'expires_at',link->'snapshot'->'expires_at','media_type',link->'snapshot'->'media_type',
                'size_bytes',link->'snapshot'->'size_bytes','kind',link->'snapshot'->'kind'
            ) || (link-'snapshot') AS identity
            FROM selected s WHERE (SELECT ok FROM limits)
        ), grouped AS (
            SELECT d.key,d.generation,d.run_id,d.original,coalesce(jsonb_agg(p.identity ORDER BY p.ordinal)
                FILTER(WHERE p.link IS NOT NULL),'[]') AS links,
                CASE WHEN bodies THEN coalesce(jsonb_agg(p.link ORDER BY p.ordinal)
                    FILTER(WHERE p.link IS NOT NULL),'[]') END AS originals
            FROM deps d LEFT JOIN projected p USING(run_id) WHERE (SELECT ok FROM limits)
            GROUP BY d.key,d.generation,d.run_id,d.original HAVING count(p.link)<=10
        )
        SELECT key,jsonb_build_object('memory_projection_version',1,'generation_id',generation,
            'dependency_run_id',run_id,'original_attachment_sha256',original,'links',links,
            'native_snapshot_sha256',public.koinon_release_native_hash('original-attachment-group-v1',links)),
            originals FROM grouped ORDER BY key,run_id
        $$
    """,
    )
    install_origin_material()
    private_function(
        "koinon_matching_memory_originals(jsonb,text,boolean,text)",
        """
        CREATE FUNCTION public.koinon_matching_memory_originals(memories jsonb,deployment text,managed boolean,issuer text)
        RETURNS TABLE(release_id text,memory_origin jsonb,memory_attachments jsonb)
        LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
        WITH memories_by_key AS MATERIALIZED (
            SELECT value->>'release_id' AS key,value->'manifest' AS manifest FROM jsonb_array_elements(memories)
        ), origins AS (
            SELECT m.key,jsonb_build_object('memory_projection_version',a.memory_projection_version,
                'material_schema_version',a.material_schema_version,'generation_id',a.generation_id,
                'manifest_sha256',a.manifest_sha256,'original_authority_sha256',a.original_authority_sha256,
                'native_material_sha256',encode(a.native_material_sha256,'hex')) AS identity
            FROM memories_by_key m JOIN public.koinon_original_origin_material(memories,deployment,managed,issuer,false) n
                ON n.release_id=m.key JOIN public.koinon_memory_origin_attestations a
                ON a.generation_id=m.manifest->>'generation_id' AND a.manifest_sha256=m.manifest->>'manifest_sha256'
                AND a.original_authority_sha256=m.manifest->>'authority_sha256'
                AND a.memory_projection_version=1 AND a.material_schema_version=1
                AND a.native_material_sha256=decode(n.native_sha256,'hex')
        ), attached AS (
            SELECT g.release_id,jsonb_agg(g.association ORDER BY a.dependency_run_id) AS identities
            FROM public.koinon_original_attachment_groups(memories,false) g
            JOIN public.koinon_memory_attachment_attestations a ON a.release_result_id=g.release_id
             AND a.dependency_run_id=g.association->>'dependency_run_id'
             AND (to_jsonb(a)-'release_result_id'-'release_projection_version')=g.association GROUP BY g.release_id
        )
        SELECT m.key,o.identity,coalesce(a.identities,'[]'::jsonb) FROM memories_by_key m
          LEFT JOIN origins o USING(key) LEFT JOIN attached a ON a.release_id=m.key
        $$
    """,
    )

    private_function(
        "koinon_prepare_memory_originals(text,text,text,integer,text,integer,boolean)",
        """
        CREATE FUNCTION public.koinon_prepare_memory_originals(release_key text,job text,claim text,
            job_revision integer,worker text,attempt_no integer,bodies boolean)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE memory jsonb; result jsonb;
        BEGIN
            memory:=public.koinon_prepare_release_memory(release_key,job,claim,job_revision,worker,attempt_no);
            IF memory IS NULL THEN RAISE EXCEPTION 'memory capture unavailable' USING ERRCODE='P5503'; END IF;
            IF (SELECT coalesce(sum(octet_length(l.snapshot::text)),0)>8388608
                FROM jsonb_array_elements(memory->'dependencies') d
                JOIN public.koinon_chat_attachment_links l ON l.run_id=d->>'run_id') THEN
                RAISE EXCEPTION 'attachment body budget' USING ERRCODE='P5501'; END IF;
            SELECT coalesce(jsonb_agg(jsonb_build_object('association',association,'originals',originals)),'[]')
              INTO result FROM public.koinon_original_attachment_groups(jsonb_build_array(memory),bodies);
            IF octet_length(result::text)>8388608 THEN
                RAISE EXCEPTION 'attachment capture budget' USING ERRCODE='P5501'; END IF;
            RETURN result;
        END $$
    """,
    )
    private_function(
        "koinon_publish_memory_originals(jsonb,jsonb,text,text,integer,text,integer)",
        """
        CREATE FUNCTION public.koinon_publish_memory_originals(expected jsonb, translations jsonb,
            job text,claim text,job_revision integer,worker text,attempt_no integer)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE memory jsonb; proposed jsonb; matched jsonb; stored jsonb; material text;
                attachments jsonb:=translations->'attachments'; origin jsonb:=translations->'origin';
                env jsonb:=translations->'environment'; groups jsonb;
        BEGIN
            memory:=public.koinon_publish_release_memory(expected,job,claim,job_revision,worker,attempt_no);
            IF jsonb_typeof(attachments) IS DISTINCT FROM 'array' OR jsonb_array_length(attachments)>128 THEN
                RAISE EXCEPTION 'invalid original attachment set' USING ERRCODE='P5503'; END IF;
            IF jsonb_array_length(attachments)>0 THEN
                SELECT jsonb_object_agg(association->>'dependency_run_id',association) INTO groups
                FROM public.koinon_original_attachment_groups(jsonb_build_array(memory),false);
            END IF;
            FOR proposed IN SELECT value FROM jsonb_array_elements(attachments) LOOP
                matched:=groups->(proposed->>'dependency_run_id');
                IF matched IS NULL OR matched->>'native_snapshot_sha256' IS DISTINCT FROM
                    proposed->>'native_snapshot_sha256' OR matched->>'original_attachment_sha256'
                    IS DISTINCT FROM proposed->>'original_attachment_sha256' OR matched->>'generation_id'
                    IS DISTINCT FROM proposed->>'generation_id' THEN
                    RAISE EXCEPTION 'original attachment association changed' USING ERRCODE='P5503'; END IF;
                INSERT INTO public.koinon_memory_attachment_attestations
                    SELECT memory->>'release_id',1,1,matched->>'generation_id',matched->>'dependency_run_id',
                           matched->>'original_attachment_sha256',matched->>'native_snapshot_sha256',matched->'links'
                    ON CONFLICT DO NOTHING;
                SELECT to_jsonb(a)-'release_result_id'-'release_projection_version' INTO stored
                    FROM public.koinon_memory_attachment_attestations a WHERE a.release_result_id=memory->>'release_id'
                    AND a.dependency_run_id=matched->>'dependency_run_id';
                IF stored IS DISTINCT FROM matched THEN
                    RAISE EXCEPTION 'original attachment evidence is immutable' USING ERRCODE='P5503'; END IF;
            END LOOP;
            IF origin IS NOT NULL AND origin<>'null'::jsonb THEN
                SELECT native_sha256 INTO material FROM public.koinon_original_origin_material(
                    jsonb_build_array(memory),env->>'deployment',(env->>'managed')::boolean,env->>'issuer',false);
                IF material IS NULL OR material IS DISTINCT FROM origin->>'native_material_sha256'
                    OR origin->>'generation_id' IS DISTINCT FROM memory#>>'{manifest,generation_id}'
                    OR origin->>'manifest_sha256' IS DISTINCT FROM memory#>>'{manifest,manifest_sha256}'
                    OR origin->>'original_authority_sha256' IS DISTINCT FROM memory#>>'{manifest,authority_sha256}' THEN
                    RAISE EXCEPTION 'original Memory authority changed' USING ERRCODE='P5503'; END IF;
                INSERT INTO public.koinon_memory_origin_attestations(memory_projection_version,generation_id,
                    manifest_sha256,original_authority_sha256,material_schema_version,native_material_sha256)
                    VALUES(1,origin->>'generation_id',origin->>'manifest_sha256',
                        origin->>'original_authority_sha256',1,decode(material,'hex')) ON CONFLICT DO NOTHING;
                IF NOT EXISTS(SELECT FROM public.koinon_memory_origin_attestations a WHERE a.memory_projection_version=1
                    AND a.material_schema_version=1 AND a.generation_id=origin->>'generation_id'
                    AND a.manifest_sha256=origin->>'manifest_sha256' AND
                    a.original_authority_sha256=origin->>'original_authority_sha256'
                    AND a.native_material_sha256=decode(material,'hex')) THEN
                    RAISE EXCEPTION 'original Memory authority is immutable' USING ERRCODE='P5503'; END IF;
            END IF;
            RETURN memory;
        END $$
    """,
    )


def downgrade():
    raise RuntimeError("Repair forward to preserve original Memory evidence")


# These ordered columns are versioned alongside the Python partition_material contract.
# Keeping the version-one layout fixed prevents a newly added column changing an old attestation.
def origin_row(tag, columns, relation):
    parts = [f"({value})::text" for value in columns.split()]
    parts.extend(["NULL::text"] * (20 - len(parts)))
    return f"SELECT m.key,ARRAY['{tag}'::text,{','.join(parts)}] AS fields {relation}"


def original_origin_rows_sql():
    select_rows = [
        origin_row("deployment", "deployment", "FROM manifests m"),
        origin_row(
            "target_origin",
            "r.id r.access_token_id r.scope",
            "FROM manifests m JOIN public.koinon_chat_runs r ON r.id=m.run_id AND r.tenant_id=m.tenant",
        ),
        origin_row(
            "thread",
            "t.id t.tenant_id t.subject t.folder_id t.scope t.archived_at t.deleted_at",
            "FROM threads m JOIN public.koinon_chat_threads t ON t.id=m.id AND t.tenant_id=m.tenant",
        ),
        origin_row(
            "thread_private",
            "t.id hidden.value",
            """FROM threads m JOIN public.koinon_chat_threads t ON t.id=m.id AND t.tenant_id=m.tenant
                   CROSS JOIN LATERAL (SELECT EXISTS(SELECT FROM public.koinon_chat_runs r
                       JOIN public.koinon_chat_tool_results z ON z.run_id=r.id
                       WHERE r.thread_id=t.id AND z.kind='attachment') AS value) AS hidden""",
        ),
        origin_row(
            "folder",
            "f.id f.tenant_id f.subject f.name f.scope f.parent_id f.revision f.memory_enabled f.created_at f.updated_at",
            """FROM manifests m JOIN public.koinon_chat_folders f ON f.id=m.manifest->>'folder_id'
                   WHERE EXISTS (SELECT FROM threads h JOIN public.koinon_chat_threads t ON t.id=h.id
                       WHERE h.key=m.key AND t.folder_id=f.id AND t.tenant_id=m.tenant)""",
        ),
        origin_row(
            "org_policy",
            "o.tenant_id o.default_agent_id o.memory_policy_json o.revision o.updated_by o.updated_at",
            "FROM manifests m JOIN public.koinon_organization_chat_settings o ON o.tenant_id=m.tenant",
        ),
        origin_row(
            "run",
            "r.id r.thread_id r.tenant_id r.user_message_id r.message_id r.status r.scope r.access_token_id r.sequence",
            "FROM runs m JOIN public.koinon_chat_runs r ON r.id=m.id AND r.tenant_id=m.tenant",
        ),
        origin_row(
            "message",
            "r.id r.thread_id r.role r.text r.status r.answer_policy r.created_at",
            "FROM messages m JOIN public.koinon_chat_messages r ON r.id=m.id",
        ),
        origin_row(
            "result",
            "r.id r.run_id r.kind r.payload r.payload->>'origin_token_id'",
            "FROM pins m JOIN public.koinon_chat_tool_results r ON r.id=m.id",
        ),
        origin_row(
            "manifest",
            "r.generation_id r.manifest_sha256 r.run_id",
            "FROM generations m JOIN public.koinon_chat_memory_manifests r ON r.generation_id=m.id",
        ),
        origin_row(
            "entry",
            "e.id e.tenant_id e.workspace_id e.project_id e.parent_id e.kind e.status e.updated_at",
            "FROM ancestors m JOIN public.lattice_catalog e ON e.id=m.id AND e.tenant_id=m.tenant",
        ),
        origin_row(
            "binding",
            "b.id b.tenant_id b.catalog_id b.workspace_id b.domain b.entity_kind b.native_id b.native_workspace_id b.details_json b.created_by b.created_at",
            "FROM ancestors m JOIN public.lattice_domain_bindings b ON b.catalog_id=m.id AND b.tenant_id=m.tenant",
        ),
        origin_row(
            "curated_state",
            "s.item_id s.tenant_id s.workspace_id s.native_item_id s.native_workspace_id s.head_version s.head_version_id s.head_operation_id s.serving_version s.serving_version_id s.serving_operation_id s.root_count",
            "FROM assets m JOIN public.koinon_curated_catalog_state s ON s.item_id=m.id AND s.tenant_id=m.tenant",
        ),
        origin_row(
            "curated_root",
            "m.id m.tenant_id m.item_id m.native_version_id m.source_asset_id",
            "FROM roots m",
        ),
        origin_row(
            "token",
            "m.id m.subject m.tenant_id m.purpose m.authorized_application_id m.scopes m.workspace_ids m.asset_ids m.resource_ids m.expires_at",
            "FROM tokens m",
        ),
        origin_row(
            "application",
            "m.id m.subject m.client_id m.tenant_id m.workspace_id m.scopes m.resource m.client_registration m.expires_at",
            "FROM apps m",
        ),
        origin_row(
            "registration",
            "r.id r.tenant_id r.client_id r.enabled r.revision r.name r.redirect_uris r.scopes r.client_secret_hash",
            "FROM clients m JOIN public.koinon_mcp_oauth_clients r ON r.client_id=m.client_id",
        ),
        origin_row(
            "membership",
            "a.id a.subject a.tenant_id a.workspace_id a.role a.active a.created_at",
            """FROM manifests m JOIN public.lattice_memberships a ON a.tenant_id=m.tenant AND a.subject=m.owner
                   WHERE NOT managed AND a.active""",
        ),
        origin_row(
            "membership",
            "a.id a.subject a.tenant_id a.workspace_id a.role a.active a.created_at false 'manual' NULL NULL NULL",
            """FROM manifests m JOIN public.lattice_memberships a ON a.tenant_id=m.tenant AND a.subject=m.owner
                   WHERE managed AND a.active""",
        ),
        origin_row(
            "membership",
            "g.id g.subject g.tenant_id g.workspace_id g.role g.active g.observed_at true 'corporate' p.id p.name g.expires_at",
            """FROM manifests m JOIN public.koinon_identity_grants g ON g.subject=m.owner AND g.tenant_id=m.tenant
                     JOIN public.koinon_identity_providers p ON p.id=g.provider_id
                     JOIN public.koinon_identity_mappings a ON a.id=g.mapping_id
                     WHERE managed AND g.active AND g.expires_at>statement_timestamp()
                      AND p.canonical_issuer=issuer AND p.status='active' AND p.tenant_id=g.tenant_id
                      AND p.policy_revision=g.policy_revision AND a.provider_id=p.id AND a.tenant_id=g.tenant_id
                      AND a.enabled AND a.revision=g.mapping_revision AND a.role=g.role
                      AND a.workspace_id IS NOT DISTINCT FROM g.workspace_id""",
        ),
    ]
    return (
        """
        CREATE FUNCTION public.koinon_original_origin_material(memories jsonb,deployment text,
            managed boolean,issuer text,bodies boolean)
        RETURNS TABLE(release_id text,native_sha256 text,canonical_rows jsonb)
        LANGUAGE sql STABLE SET search_path=pg_catalog SET TimeZone='UTC' AS $$
        WITH RECURSIVE manifests AS MATERIALIZED (
            SELECT j->>'release_id' AS key,j->'manifest' AS manifest,j->'dependencies' AS dependencies,
                   j#>>'{manifest,run_id}' AS run_id,j#>>'{manifest,tenant_id}' AS tenant,
                   j#>>'{manifest,subject}' AS owner
              FROM jsonb_array_elements(memories) j
             WHERE j#>>'{manifest,authority_sha256}' IS NOT NULL AND deployment ~ '^[0-9a-f]{64}$'
               AND managed IS NOT NULL AND (NOT managed OR issuer IS NOT NULL)
        ), deps AS MATERIALIZED (
            SELECT m.key,m.tenant,d FROM manifests m,LATERAL jsonb_array_elements(m.dependencies) d
        ), runs AS (SELECT DISTINCT key,tenant,d->>'run_id' id FROM deps),
        threads AS (
            SELECT key,tenant,manifest->>'thread_id' AS id FROM manifests UNION
            SELECT m.key,m.tenant,r.thread_id FROM runs m JOIN public.koinon_chat_runs r ON r.id=m.id AND r.tenant_id=m.tenant
                JOIN deps d ON d.key=m.key AND d.d->>'thread_id'=r.thread_id
        ), messages AS (
            SELECT key,d->>'user_message_id' id FROM deps UNION SELECT key,d->>'answer_message_id' FROM deps
        ), pins AS (SELECT DISTINCT key,p->>'id' id FROM deps,LATERAL jsonb_array_elements(d->'result_pins') p),
        generations AS (SELECT DISTINCT key,d->>'generation_id' id FROM deps WHERE d->>'generation_id' IS NOT NULL),
        assets AS (SELECT DISTINCT m.key,m.tenant,a AS id FROM manifests m,LATERAL jsonb_array_elements_text(m.manifest->'asset_ids') a),
        roots AS (SELECT m.key,r.id,r.tenant_id,r.item_id,r.native_version_id,r.source_asset_id FROM assets m JOIN public.koinon_curated_source_roots r ON r.item_id=m.id AND r.tenant_id=m.tenant),
        seeds AS (SELECT * FROM assets UNION SELECT key,tenant_id,source_asset_id FROM roots),
        walk(key,tenant,id,depth,path) AS (
            SELECT key,tenant,id,0,ARRAY[id] FROM seeds UNION ALL
            SELECT w.key,w.tenant,e.parent_id,w.depth+1,array_append(w.path,e.parent_id::text)
             FROM walk w JOIN public.lattice_catalog e ON e.id=w.id AND e.tenant_id=w.tenant
             WHERE w.depth<16 AND e.parent_id IS NOT NULL AND NOT e.parent_id=ANY(w.path)
        ), ancestors AS (SELECT DISTINCT key,tenant,id FROM walk),
        invalid AS (
            SELECT DISTINCT w.key FROM walk w LEFT JOIN public.lattice_catalog e ON e.id=w.id AND e.tenant_id=w.tenant
             WHERE e.id IS NULL OR (e.parent_id IS NOT NULL AND (w.depth=16 OR e.parent_id=ANY(w.path)))
        ), token_ids AS (
            SELECT key,manifest->>'origin_token_id' id FROM manifests
            UNION SELECT key,d->>'origin_token_id' FROM deps
            UNION SELECT m.key,r.access_token_id FROM manifests m JOIN public.koinon_chat_runs r ON r.id=m.run_id AND r.tenant_id=m.tenant
            UNION SELECT m.key,r.payload->>'origin_token_id' FROM pins m JOIN public.koinon_chat_tool_results r ON r.id=m.id
        ), tokens AS (
            SELECT m.key,t.id,t.subject,t.tenant_id,t.purpose,t.authorized_application_id,t.scopes,t.workspace_ids,t.asset_ids,t.resource_ids,t.expires_at
             FROM token_ids m JOIN manifests h USING(key) JOIN public.koinon_personal_tokens t ON t.id=m.id
             WHERE t.subject=h.owner AND t.tenant_id=h.tenant AND t.revoked_at IS NULL AND t.expires_at>statement_timestamp()
        ), apps AS (
            SELECT DISTINCT m.key,a.id,a.subject,a.client_id,a.tenant_id,a.workspace_id,a.scopes::text AS scopes,
                   a.resource,a.client_registration::text AS client_registration,a.expires_at
             FROM tokens m JOIN public.koinon_authorized_applications a ON a.id=m.authorized_application_id
             WHERE a.subject=m.subject AND a.tenant_id=m.tenant_id AND a.revoked_at IS NULL AND a.expires_at>statement_timestamp()
        ), clients AS (SELECT DISTINCT key,client_id FROM apps),
        material AS MATERIALIZED (SELECT * FROM ("""
        + " UNION ALL ".join(select_rows)
        + """) all_rows LIMIT 32769),
        sizes AS MATERIALIZED (SELECT key,count(*) n,sum(octet_length(array_to_json(fields)::text)) bytes FROM material GROUP BY key),
        eligible AS MATERIALIZED (
            SELECT key FROM sizes WHERE n<=8192 AND bytes<=8388608 AND key NOT IN (SELECT key FROM invalid)
              AND (SELECT sum(n)<=32768 AND sum(bytes)<=33554432 FROM sizes)
        ), hashed AS (
            SELECT key,fields,public.koinon_release_native_hash('memory-origin-row-v1',to_jsonb(fields)) AS row_hash
             FROM material JOIN eligible USING(key)
        )
        SELECT key,public.koinon_release_native_hash('memory-origin-material-v1',jsonb_agg(row_hash ORDER BY row_hash COLLATE "C")),
               CASE WHEN bodies THEN jsonb_agg(to_jsonb(fields)) END
         FROM hashed GROUP BY key
        $$
    """
    )


def install_origin_material():
    for table, columns in {
        "koinon_chat_runs": "id, thread_id, tenant_id, user_message_id, message_id, status, scope, access_token_id, sequence",
        "koinon_chat_threads": "id, tenant_id, subject, folder_id, scope, archived_at, deleted_at",
        "koinon_chat_folders": "id, tenant_id, subject, name, scope, parent_id, revision, memory_enabled, created_at, updated_at",
        "koinon_organization_chat_settings": "tenant_id, default_agent_id, memory_policy_json, revision, updated_by, updated_at",
        "lattice_domain_bindings": "id, tenant_id, catalog_id, workspace_id, domain, entity_kind, native_id, native_workspace_id, details_json, created_by, created_at",
        "koinon_curated_catalog_state": "item_id, tenant_id, workspace_id, native_item_id, native_workspace_id, head_version, head_version_id, head_operation_id, serving_version, serving_version_id, serving_operation_id, root_count",
        "koinon_curated_source_roots": "id, tenant_id, item_id, native_version_id, source_asset_id",
        "lattice_memberships": "id, subject, tenant_id, workspace_id, role, active, created_at",
        "koinon_identity_grants": "id, subject, tenant_id, workspace_id, role, active, observed_at, expires_at, provider_id, mapping_id, policy_revision, mapping_revision",
        "koinon_identity_providers": "id, name, canonical_issuer, status, tenant_id, policy_revision",
        "koinon_identity_mappings": "id, provider_id, tenant_id, enabled, revision, role, workspace_id",
        "koinon_personal_tokens": "id, subject, tenant_id, purpose, authorized_application_id, scopes, workspace_ids, asset_ids, resource_ids, expires_at, revoked_at",
        "koinon_authorized_applications": "id, subject, client_id, tenant_id, workspace_id, scopes, resource, client_registration, expires_at, revoked_at",
        "koinon_mcp_oauth_clients": "id, tenant_id, client_id, enabled, revision, name, redirect_uris, scopes, client_secret_hash",
    }.items():
        op.execute(f"GRANT SELECT ({columns}) ON public.{table} TO {OWNER}")
    private_function(
        "koinon_original_origin_material(jsonb,text,boolean,text,boolean)",
        original_origin_rows_sql(),
    )
    private_function(
        "koinon_prepare_memory_origin(text,text,text,integer,text,integer,text,boolean,text,boolean)",
        """
        CREATE FUNCTION public.koinon_prepare_memory_origin(release_key text,job text,claim text,
            job_revision integer,worker text,attempt_no integer,deployment text,managed boolean,issuer text,bodies boolean)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE memory jsonb; result jsonb;
        BEGIN
            memory:=public.koinon_prepare_release_memory(release_key,job,claim,job_revision,worker,attempt_no);
            IF memory IS NULL THEN RAISE EXCEPTION 'memory capture unavailable' USING ERRCODE='P5503'; END IF;
            SELECT jsonb_build_object('identity',jsonb_build_object(
                'memory_projection_version',1,'material_schema_version',1,
                'generation_id',memory#>>'{manifest,generation_id}',
                'manifest_sha256',memory#>>'{manifest,manifest_sha256}',
                'original_authority_sha256',memory#>>'{manifest,authority_sha256}',
                'native_material_sha256',native_sha256),'rows',canonical_rows)
            INTO result FROM public.koinon_original_origin_material(jsonb_build_array(memory),deployment,managed,issuer,bodies);
            RETURN result;
        END $$
    """,
    )
