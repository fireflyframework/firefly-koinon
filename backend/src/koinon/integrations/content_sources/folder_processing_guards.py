# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Forward PostgreSQL contracts for immutable folder processing evidence."""

from sqlalchemy import inspect, text

TABLE = "koinon_content_file_processing_resolutions"

MAPPING_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_guard_folder_mapping() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
  IF TG_OP='UPDATE' AND NEW.schema_version<>OLD.schema_version THEN
    RAISE EXCEPTION 'mapping schema transition requires a qualified upgrade contract' USING ERRCODE='23514';
  END IF;
  IF NEW.schema_version=1 THEN
    IF coalesce(NEW.request_json::jsonb->'schema_version','1'::jsonb)<>'1'::jsonb THEN
      RAISE EXCEPTION 'folder mapping schema mismatch' USING ERRCODE='23514';
    END IF;
  ELSIF NEW.request_json::jsonb->'schema_version' IS DISTINCT FROM '2'::jsonb
    OR NEW.request_json::jsonb->>'source_kind' IS DISTINCT FROM 'folder'
    OR NEW.request_json::jsonb ?| ARRAY['mode','formats'] THEN
    RAISE EXCEPTION 'schema2 mapping requires a folder request' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$
"""

POLICY_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_guard_folder_policy() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE p jsonb; request jsonb; route jsonb; formats jsonb; modes jsonb;
BEGIN
  IF TG_OP='UPDATE' AND (
    (to_jsonb(NEW)-ARRAY['accepted_by','accepted_session_hash','accepted_operation_id','accepted_at'])
      IS DISTINCT FROM
    (to_jsonb(OLD)-ARRAY['accepted_by','accepted_session_hash','accepted_operation_id','accepted_at'])
    OR (OLD.accepted_at IS NOT NULL AND to_jsonb(NEW) IS DISTINCT FROM to_jsonb(OLD))) THEN
    RAISE EXCEPTION 'accepted folder policy is immutable' USING ERRCODE='23514';
  END IF;
  request:=coalesce(NEW.policy_json::jsonb->'request',NEW.policy_json::jsonb);
  IF NEW.schema_version=1 THEN
    IF coalesce(request->'schema_version','1'::jsonb)<>'1'::jsonb THEN
      RAISE EXCEPTION 'folder policy schema mismatch' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
  END IF;
  p:=request->'processing_policy';
  IF request->'schema_version' IS DISTINCT FROM '2'::jsonb
    OR request->>'source_kind' IS DISTINCT FROM 'folder'
    OR request ?| ARRAY['mode','formats']
    OR NEW.policy_json::jsonb->>'root_kind' IS DISTINCT FROM 'folder'
    OR NEW.policy_json::jsonb->>'processing_revision' IS DISTINCT FROM p->>'processing_revision'
    OR jsonb_typeof(p) IS DISTINCT FROM 'object'
    OR p->>'kind' IS DISTINCT FROM 'by_file_type'
    OR jsonb_typeof(p->'routing_revision') IS DISTINCT FROM 'string'
    OR jsonb_typeof(p->'processing_revision') IS DISTINCT FROM 'string'
    OR coalesce(p->>'routing_revision','') !~ '^[a-f0-9]{64}$'
    OR coalesce(p->>'processing_revision','') !~ '^[a-f0-9]{64}$'
    OR jsonb_typeof(p->'routes') IS DISTINCT FROM 'array'
    OR jsonb_typeof(p->'included_formats') IS DISTINCT FROM 'array'
    OR jsonb_typeof(p->'available_formats') IS DISTINCT FROM 'array'
    OR jsonb_typeof(p->'exports') IS DISTINCT FROM 'array'
    OR jsonb_typeof(p->'processor_revisions') IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION 'folder policy requires a normalized route contract' USING ERRCODE='23514';
  END IF;
  IF jsonb_array_length(p->'routes') NOT BETWEEN 1 AND 100
    OR jsonb_array_length(p->'available_formats') NOT BETWEEN 1 AND 100
    OR jsonb_array_length(p->'exports')<>3 THEN
    RAISE EXCEPTION 'folder policy route bounds exceeded' USING ERRCODE='23514';
  END IF;
  IF EXISTS(SELECT 1 FROM jsonb_array_elements(p->'available_formats') f
    WHERE jsonb_typeof(f) IS DISTINCT FROM 'string'
      OR coalesce(f #>> '{}','') !~ '^\\.[a-z0-9]+(\\.[a-z0-9]+)?$'
      OR length(f #>> '{}')>128) THEN
    RAISE EXCEPTION 'folder policy available format is invalid' USING ERRCODE='23514';
  END IF;
  SELECT jsonb_agg(r->'format' ORDER BY (r->>'format') COLLATE "C"),
    jsonb_object_agg(r->>'mode',r->'processor_revision') INTO formats,modes
    FROM jsonb_array_elements(p->'routes') r;
  IF formats IS DISTINCT FROM p->'included_formats'
    OR p->'routes' IS DISTINCT FROM (SELECT jsonb_agg(r ORDER BY (r->>'format') COLLATE "C")
      FROM jsonb_array_elements(p->'routes') r)
    OR modes IS DISTINCT FROM p->'processor_revisions'
    OR jsonb_array_length(formats)<>(SELECT count(DISTINCT r->>'format')
      FROM jsonb_array_elements(p->'routes') r)
    OR NOT (p->'available_formats') @> formats
    OR p->'available_formats' IS DISTINCT FROM
      (SELECT jsonb_agg(v ORDER BY (v #>> '{}') COLLATE "C") FROM (SELECT DISTINCT value AS v
        FROM jsonb_array_elements(p->'available_formats')) f) THEN
    RAISE EXCEPTION 'folder policy routes must match the selected formats and revisions'
      USING ERRCODE='23514';
  END IF;
  FOR route IN SELECT value FROM jsonb_array_elements(p->'routes') LOOP
    IF jsonb_typeof(route) IS DISTINCT FROM 'object'
      OR (SELECT count(*) FROM jsonb_object_keys(route))<>3
      OR jsonb_typeof(route->'processor_revision') IS DISTINCT FROM 'string'
      OR coalesce(route->>'format','') !~ '^\\.[a-z0-9]+(\\.[a-z0-9]+)?$'
      OR length(route->>'format')>128
      OR coalesce(route->>'mode','') NOT IN ('document','dataset')
      OR coalesce(route->>'processor_revision','') !~ '^[a-f0-9]{64}$'
      OR route->'processor_revision' IS DISTINCT FROM p->'processor_revisions'->(route->>'mode') THEN
      RAISE EXCEPTION 'folder policy route is invalid' USING ERRCODE='23514';
    END IF;
  END LOOP;
  IF NOT (p->'exports') @> '[
    {"source_mime":"application/vnd.google-apps.document","export_mime":"application/vnd.openxmlformats-officedocument.wordprocessingml.document","format":".docx","mode":"document"},
    {"source_mime":"application/vnd.google-apps.spreadsheet","export_mime":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet","format":".xlsx","mode":"dataset"},
    {"source_mime":"application/vnd.google-apps.presentation","export_mime":"application/vnd.openxmlformats-officedocument.presentationml.presentation","format":".pptx","mode":"document"}
  ]'::jsonb THEN
    RAISE EXCEPTION 'folder policy export table is invalid' USING ERRCODE='23514';
  END IF;
  IF EXISTS(SELECT 1 FROM jsonb_array_elements(p->'exports') e
    WHERE (SELECT count(*) FROM jsonb_object_keys(e))<>4) THEN
    RAISE EXCEPTION 'folder policy export entries must be closed' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$
"""

RESOLUTION_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_guard_file_resolution() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE m public.koinon_content_mappings; o public.koinon_content_objects;
  p public.koinon_content_policies; prior public.koinon_content_file_processing_resolutions;
  digest text; contract jsonb;
BEGIN
  IF TG_OP<>'INSERT' THEN
    RAISE EXCEPTION 'file processing resolution is append-only' USING ERRCODE='23514';
  END IF;
  contract:=jsonb_build_object('schema','koinon.file-processing-resolution.v1',
    'tenant_id',NEW.tenant_id,'mapping_id',NEW.mapping_id,'object_id',NEW.object_id,
    'generation',NEW.generation,'policy_id',NEW.policy_id,'policy_revision',NEW.policy_revision,
    'remote_version',NEW.remote_version,'routing_revision',NEW.routing_revision,
    'processing_revision',NEW.processing_revision,'resolved_mode',NEW.resolved_mode,
    'resolved_format',NEW.resolved_format,'export_mime',NEW.export_mime);
  digest:=encode(sha256(convert_to(contract::text,'UTF8')),'hex');
  IF NEW.resolution_sha256 IS NOT NULL AND NEW.resolution_sha256<>digest THEN
    RAISE EXCEPTION 'file processing resolution digest mismatch' USING ERRCODE='23514';
  END IF;
  NEW.resolution_sha256:=digest;
  SELECT * INTO m FROM public.koinon_content_mappings
    WHERE tenant_id=NEW.tenant_id AND id=NEW.mapping_id FOR UPDATE;
  SELECT * INTO prior FROM public.koinon_content_file_processing_resolutions
    WHERE tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id
      AND object_id=NEW.object_id AND generation=NEW.generation;
  IF prior.id IS NOT NULL THEN
    IF prior.id=NEW.id AND prior.resolution_sha256=digest THEN RETURN NULL; END IF;
    RAISE EXCEPTION 'file processing resolution replay conflict' USING ERRCODE='23514';
  END IF;
  SELECT * INTO o FROM public.koinon_content_objects
    WHERE tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id AND id=NEW.object_id FOR UPDATE;
  SELECT * INTO p FROM public.koinon_content_policies
    WHERE tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id AND id=NEW.policy_id;
  IF m.schema_version IS DISTINCT FROM 2 OR o.id IS NULL OR p.schema_version IS DISTINCT FROM 2
    OR p.accepted_at IS NULL OR p.revision<>NEW.policy_revision OR p.mapping_revision<>m.revision
    OR o.mapping_revision<>m.revision OR o.generation<>NEW.generation
    OR o.remote_version IS DISTINCT FROM NEW.remote_version OR o.remote_kind IS DISTINCT FROM 'file'
    OR length(NEW.remote_version) NOT BETWEEN 1 AND 2048
    OR NOT EXISTS(SELECT 1 FROM public.koinon_content_sync_states s
      WHERE s.tenant_id=NEW.tenant_id AND s.mapping_id=NEW.mapping_id
        AND s.accepted_policy_id=NEW.policy_id)
    OR NEW.routing_revision IS DISTINCT FROM
      p.policy_json::jsonb->'request'->'processing_policy'->>'routing_revision'
    OR NOT EXISTS(SELECT 1 FROM jsonb_array_elements(
      p.policy_json::jsonb->'request'->'processing_policy'->'routes') r
      WHERE r->>'format'=NEW.resolved_format AND r->>'mode'=NEW.resolved_mode
        AND r->>'processor_revision'=NEW.processing_revision)
    OR (NEW.export_mime IS NOT NULL AND NOT EXISTS(SELECT 1 FROM
      jsonb_array_elements(p.policy_json::jsonb->'request'->'processing_policy'->'exports') e
      WHERE e->>'export_mime'=NEW.export_mime AND e->>'format'=NEW.resolved_format
        AND e->>'mode'=NEW.resolved_mode)) THEN
    RAISE EXCEPTION 'file processing resolution must bind the current accepted route' USING ERRCODE='23514';
  END IF;
  IF EXISTS(SELECT 1 FROM public.koinon_content_imports a
    JOIN public.koinon_content_imported_versions v ON v.attempt_id=a.id AND v.tenant_id=a.tenant_id
    WHERE a.tenant_id=NEW.tenant_id AND a.object_id=NEW.object_id
      AND v.domain<>CASE WHEN NEW.resolved_mode='document' THEN 'canon' ELSE 'structured' END) THEN
    RAISE EXCEPTION 'published native processing kind cannot change' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$
"""

LINK_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_guard_processing_link() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE m public.koinon_content_mappings; o public.koinon_content_objects;
  r public.koinon_content_file_processing_resolutions; kind text;
BEGIN
  IF TG_TABLE_NAME='koinon_content_sync_work' THEN
    IF NEW.attempt_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM public.koinon_content_imports a
      WHERE a.id=NEW.attempt_id
        AND a.processing_resolution_id IS NOT DISTINCT FROM NEW.processing_resolution_id) THEN
      RAISE EXCEPTION 'work and attempt processing resolution must agree' USING ERRCODE='23514';
    END IF;
  END IF;
  IF TG_OP='UPDATE' THEN
    IF NEW.processing_resolution_id IS DISTINCT FROM OLD.processing_resolution_id THEN
      RAISE EXCEPTION 'admitted processing resolution is immutable' USING ERRCODE='23514';
    END IF;
    IF TG_TABLE_NAME='koinon_content_sync_work' THEN
      IF NEW.processing_resolution_id IS NULL AND NEW.status IN ('admitted','imported')
        AND EXISTS(SELECT 1 FROM public.koinon_content_mappings candidate_mapping
          JOIN public.koinon_content_objects candidate_object
            ON candidate_object.mapping_id=candidate_mapping.id
            AND candidate_object.tenant_id=candidate_mapping.tenant_id
          WHERE candidate_mapping.id=NEW.mapping_id AND candidate_mapping.tenant_id=NEW.tenant_id
            AND candidate_mapping.schema_version=2 AND candidate_object.id=NEW.object_id
            AND candidate_object.remote_kind='file') THEN
        RAISE EXCEPTION 'schema2 admitted file requires processing resolution' USING ERRCODE='23514';
      END IF;
    END IF;
    RETURN NEW;
  END IF;
  SELECT * INTO m FROM public.koinon_content_mappings
    WHERE tenant_id=NEW.tenant_id AND id=NEW.mapping_id FOR UPDATE;
  SELECT * INTO o FROM public.koinon_content_objects
    WHERE tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id AND id=NEW.object_id FOR UPDATE;
  IF NEW.processing_resolution_id IS NULL THEN
    IF m.schema_version=2 THEN
      IF TG_TABLE_NAME='koinon_content_imports' THEN
        RAISE EXCEPTION 'schema2 admitted file requires processing resolution' USING ERRCODE='23514';
      ELSIF o.remote_kind='file' AND NEW.status IN ('admitted','imported') THEN
        RAISE EXCEPTION 'schema2 admitted file requires processing resolution' USING ERRCODE='23514';
      END IF;
    END IF;
    RETURN NEW;
  END IF;
  SELECT * INTO r FROM public.koinon_content_file_processing_resolutions
    WHERE tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id AND object_id=NEW.object_id
      AND generation=NEW.generation AND id=NEW.processing_resolution_id;
  IF m.schema_version IS DISTINCT FROM 2 OR r.id IS NULL
    OR NEW.remote_version IS DISTINCT FROM r.remote_version
    OR o.generation<>NEW.generation OR o.remote_version IS DISTINCT FROM NEW.remote_version THEN
    RAISE EXCEPTION 'processing link must bind exact admitted file generation' USING ERRCODE='23514';
  END IF;
  IF TG_TABLE_NAME='koinon_content_imports' THEN
    IF NEW.intake_item_id IS NOT NULL THEN
      SELECT mode INTO kind FROM public.koinon_bulk_items WHERE id=NEW.intake_item_id;
    ELSE
      SELECT CASE WHEN c.kind IN ('document','source') THEN 'document'
        WHEN c.kind IN ('file_version','dataset') THEN 'dataset' ELSE NULL END INTO kind
        FROM public.lattice_catalog c WHERE c.id=NEW.asset_id AND c.tenant_id=NEW.tenant_id;
    END IF;
    IF kind IS DISTINCT FROM r.resolved_mode THEN
      RAISE EXCEPTION 'native producer differs from processing resolution' USING ERRCODE='23514';
    END IF;
  END IF;
  RETURN NEW;
END $$
"""


PUBLICATION_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_guard_processing_publication() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE a public.koinon_content_imports; r public.koinon_content_file_processing_resolutions;
BEGIN
  SELECT * INTO a FROM public.koinon_content_imports WHERE id=NEW.attempt_id;
  IF a.processing_resolution_id IS NULL THEN
    IF NEW.evidence_version<>1 OR NEW.processing_resolution_id IS NOT NULL
      OR NEW.resolution_sha256 IS NOT NULL THEN
      RAISE EXCEPTION 'legacy publication evidence cannot be reinterpreted' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
  END IF;
  SELECT * INTO r FROM public.koinon_content_file_processing_resolutions
    WHERE id=a.processing_resolution_id AND tenant_id=a.tenant_id AND mapping_id=a.mapping_id
      AND object_id=a.object_id AND generation=a.generation;
  IF r.id IS NULL OR NEW.evidence_version<>2
    OR NEW.processing_resolution_id IS DISTINCT FROM r.id
    OR NEW.resolution_sha256 IS DISTINCT FROM r.resolution_sha256
    OR NEW.producer_kind NOT IN ('initial_'||r.resolved_mode,'replace_'||r.resolved_mode)
    OR (NEW.descriptor_json IS NOT NULL AND
      (NEW.descriptor_json->>'resolution_sha256' IS DISTINCT FROM r.resolution_sha256
       OR NEW.descriptor_json->'native'->>'domain' IS DISTINCT FROM
         CASE WHEN r.resolved_mode='document' THEN 'canon' ELSE 'structured' END))
    OR (NEW.acknowledgement_json IS NOT NULL AND
      (NEW.acknowledgement_json->>'resolution_sha256' IS DISTINCT FROM r.resolution_sha256
       OR NEW.acknowledgement_json->'native_receipt'->>'domain' IS DISTINCT FROM
         CASE WHEN r.resolved_mode='document' THEN 'canon' ELSE 'structured' END)) THEN
    RAISE EXCEPTION 'publication requires exact processing resolution evidence' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$
"""

NATIVE_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_guard_processing_native_identity() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE a public.koinon_content_imports; r public.koinon_content_file_processing_resolutions;
BEGIN
  SELECT * INTO a FROM public.koinon_content_imports WHERE id=NEW.attempt_id AND tenant_id=NEW.tenant_id;
  IF a.processing_resolution_id IS NULL THEN RETURN NEW; END IF;
  PERFORM 1 FROM public.koinon_content_objects WHERE id=a.object_id AND tenant_id=a.tenant_id FOR UPDATE;
  SELECT * INTO r FROM public.koinon_content_file_processing_resolutions WHERE id=a.processing_resolution_id;
  IF NEW.domain IS DISTINCT FROM (CASE WHEN r.resolved_mode='document' THEN 'canon' ELSE 'structured' END)
    OR EXISTS(SELECT 1 FROM public.koinon_content_imports prior_import
      JOIN public.koinon_content_imported_versions v
        ON v.attempt_id=prior_import.id AND v.tenant_id=prior_import.tenant_id
      WHERE prior_import.tenant_id=a.tenant_id AND prior_import.object_id=a.object_id
        AND prior_import.id<>a.id
        AND ROW(v.source_id,v.asset_id,v.domain,v.native_workspace_id,v.native_source_id,v.native_asset_id)
          IS DISTINCT FROM ROW(NEW.source_id,NEW.asset_id,NEW.domain,NEW.native_workspace_id,
            NEW.native_source_id,NEW.native_asset_id)) THEN
    RAISE EXCEPTION 'source object cannot acquire a second native identity' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$
"""

RUN_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_guard_processing_run() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE p public.koinon_content_policies;
BEGIN
  SELECT * INTO p FROM public.koinon_content_policies
    WHERE id=NEW.policy_id AND tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id;
  IF p.schema_version=2 AND (NEW.processing_revision IS DISTINCT FROM
    p.policy_json::jsonb->'request'->'processing_policy'->>'processing_revision'
    OR (NEW.completion_outcome IS NOT NULL AND NEW.completion_evidence_version IS DISTINCT FROM 2)) THEN
    RAISE EXCEPTION 'folder run requires its exact processing and evidence revision' USING ERRCODE='23514';
  END IF;
  IF p.schema_version=1 AND NEW.completion_outcome IS NOT NULL
    AND NEW.completion_evidence_version IS DISTINCT FROM 1 THEN
    RAISE EXCEPTION 'legacy run evidence cannot be reinterpreted' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$
"""

COMPLETION_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_guard_processing_completion() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE p public.koinon_content_policies; r public.koinon_content_file_processing_resolutions;
  w public.koinon_content_sync_work; publication jsonb;
BEGIN
  SELECT p0.* INTO p FROM public.koinon_content_sync_runs run
    JOIN public.koinon_content_policies p0 ON p0.id=run.policy_id
    WHERE run.id=NEW.run_id AND run.tenant_id=NEW.tenant_id AND run.mapping_id=NEW.mapping_id;
  IF NEW.evidence_version IS DISTINCT FROM p.schema_version THEN
    RAISE EXCEPTION 'completion evidence must match accepted schema' USING ERRCODE='23514';
  END IF;
  IF p.schema_version=1 THEN RETURN NEW; END IF;
  SELECT * INTO w FROM public.koinon_content_sync_work WHERE id=NEW.work_id;
  IF NEW.processing_resolution_id IS DISTINCT FROM w.processing_resolution_id THEN
    RAISE EXCEPTION 'completion must bind admitted processing resolution' USING ERRCODE='23514';
  END IF;
  IF NEW.processing_resolution_id IS NOT NULL THEN
    SELECT * INTO r FROM public.koinon_content_file_processing_resolutions
      WHERE id=NEW.processing_resolution_id AND tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id
        AND object_id=NEW.object_id AND generation=NEW.generation;
    IF r.id IS NULL OR NEW.resolution_sha256 IS DISTINCT FROM r.resolution_sha256
      OR r.policy_id<>p.id OR r.policy_revision<>p.revision THEN
      RAISE EXCEPTION 'completion resolution differs from accepted route' USING ERRCODE='23514';
    END IF;
  END IF;
  IF r.id IS NOT NULL AND NEW.outcome NOT IN ('searchable_file','unchanged') THEN
    RAISE EXCEPTION 'admitted file cannot settle as a structural or excluded outcome' USING ERRCODE='23514';
  END IF;
  IF NEW.outcome='searchable_file' OR (r.id IS NOT NULL AND NEW.outcome='unchanged') THEN
    publication:=public.koinon_resolve_source_publication(NEW.tenant_id,NEW.mapping_id,
      NEW.object_id,NEW.published_local_revision);
    IF r.id IS NULL OR publication->>'content_attempt_id' IS DISTINCT FROM NEW.attempt_id
      OR publication->'native_receipt'->>'domain' IS DISTINCT FROM
        (CASE WHEN r.resolved_mode='document' THEN 'canon' ELSE 'structured' END)
      OR NOT EXISTS(SELECT 1 FROM public.koinon_content_imports a
        JOIN public.koinon_content_publication_baselines h ON h.attempt_id=a.id
        JOIN public.koinon_content_imported_versions v ON v.attempt_id=a.id
        JOIN public.koinon_content_objects o ON o.id=a.object_id AND o.tenant_id=a.tenant_id
        WHERE a.id=NEW.attempt_id AND a.tenant_id=NEW.tenant_id AND a.mapping_id=NEW.mapping_id
          AND a.object_id=NEW.object_id AND a.processing_resolution_id=r.id
          AND a.committed_at IS NOT NULL AND h.evidence_version=2
          AND h.resolution_sha256=r.resolution_sha256 AND h.acknowledgement_json IS NOT NULL
          AND v.native_version_id=NEW.published_native_version_id
          AND o.published_local_revision=NEW.published_local_revision
          AND o.published_native_version_id=NEW.published_native_version_id
          AND o.published_sha256=NEW.published_sha256 AND a.sha256=NEW.published_sha256) THEN
      RAISE EXCEPTION 'file completion requires exact native publication and processing evidence'
        USING ERRCODE='23514';
    END IF;
  END IF;
  RETURN NEW;
END $$
"""


def _replace_once(statement: str, before: str, after: str) -> str:
    if statement.count(before) != 1:
        raise RuntimeError("Frozen publication SQL changed; review the folder evidence upgrade")
    return statement.replace(before, after, 1)


def publication_statements():
    from koinon.integrations.content_sources.structure_publication_guards import (
        upgraded_publication_statements,
    )

    for statement in upgraded_publication_statements():
        if "FUNCTION public.koinon_publication_header_guard()" not in statement:
            continue
        statement = _replace_once(
            statement,
            "CASE WHEN NEW.previous_structure_publication_id IS NULL THEN ARRAY[]::text[]",
            "CASE WHEN NEW.evidence_version=2 THEN ARRAY['resolution_sha256'] ELSE ARRAY[]::text[] END ||\n"
            "            CASE WHEN NEW.previous_structure_publication_id IS NULL THEN ARRAY[]::text[]",
        )
        statement = _replace_once(
            statement,
            "(CASE WHEN NEW.previous_structure_publication_id IS NULL\n"
            "            THEN 'koinon.source-publication-descriptor.v1'",
            "(CASE WHEN NEW.evidence_version=2 THEN 'koinon.source-publication-descriptor.v3'\n"
            "            WHEN NEW.previous_structure_publication_id IS NULL\n"
            "            THEN 'koinon.source-publication-descriptor.v1'",
        )
        statement = _replace_once(
            statement,
            "THEN ARRAY['previous_structure_publication_id'] ELSE ARRAY[]::text[] END))",
            "THEN ARRAY['previous_structure_publication_id'] ELSE ARRAY[]::text[] END ||\n"
            "            CASE WHEN NEW.evidence_version=1 THEN ARRAY['evidence_version',\n"
            "              'processing_resolution_id','resolution_sha256'] ELSE ARRAY[]::text[] END))",
        )
        statement = _replace_once(
            statement,
            "'native_receipt','transition_vector','live_vector'])",
            "'native_receipt','transition_vector','live_vector'] ||\n"
            "          CASE WHEN NEW.evidence_version=2 THEN ARRAY['resolution_sha256'] "
            "ELSE ARRAY[]::text[] END)",
        )
        statement = _replace_once(
            statement,
            "d->>'schema' IS DISTINCT FROM 'koinon.source-publication-acknowledgement.v1'",
            "d->>'schema' IS DISTINCT FROM (CASE WHEN NEW.evidence_version=2\n"
            "          THEN 'koinon.source-publication-acknowledgement.v2'\n"
            "          ELSE 'koinon.source-publication-acknowledgement.v1' END)",
        )
        yield statement


def statements():
    yield MAPPING_GUARD
    yield POLICY_GUARD
    yield RESOLUTION_GUARD
    yield LINK_GUARD
    yield PUBLICATION_GUARD
    yield NATIVE_GUARD
    yield RUN_GUARD
    yield COMPLETION_GUARD
    yield from publication_statements()
    for name, table, operations, function in (
        (
            "guard_folder_mapping",
            "koinon_content_mappings",
            "INSERT OR UPDATE",
            "koinon_guard_folder_mapping",
        ),
        ("guard_folder_policy", "koinon_content_policies", "INSERT OR UPDATE", "koinon_guard_folder_policy"),
        ("guard_file_resolution", TABLE, "INSERT OR UPDATE OR DELETE", "koinon_guard_file_resolution"),
        (
            "guard_work_processing",
            "koinon_content_sync_work",
            "INSERT OR UPDATE",
            "koinon_guard_processing_link",
        ),
        (
            "guard_import_processing",
            "koinon_content_imports",
            "INSERT OR UPDATE",
            "koinon_guard_processing_link",
        ),
        (
            "guard_publication_processing",
            "koinon_content_publication_baselines",
            "INSERT OR UPDATE",
            "koinon_guard_processing_publication",
        ),
        (
            "guard_native_processing",
            "koinon_content_imported_versions",
            "INSERT",
            "koinon_guard_processing_native_identity",
        ),
        (
            "guard_run_processing",
            "koinon_content_sync_runs",
            "INSERT OR UPDATE",
            "koinon_guard_processing_run",
        ),
        (
            "guard_completion_processing",
            "koinon_content_sync_completion_evidence",
            "INSERT",
            "koinon_guard_processing_completion",
        ),
    ):
        yield f"DROP TRIGGER IF EXISTS {name} ON public.{table}"
        yield (
            f"CREATE TRIGGER {name} BEFORE {operations} ON public.{table} "
            f"FOR EACH ROW EXECUTE FUNCTION public.{function}()"
        )
    yield f"DROP TRIGGER IF EXISTS retain_file_resolution ON public.{TABLE}"
    yield (
        f"CREATE TRIGGER retain_file_resolution BEFORE TRUNCATE ON public.{TABLE} "
        "FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_guard_file_resolution()"
    )


def install_on_create(_metadata, connection, **_kwargs):
    if connection.dialect.name != "postgresql":
        return
    required = {
        TABLE,
        "koinon_content_mappings",
        "koinon_content_policies",
        "koinon_content_objects",
        "koinon_content_imports",
        "koinon_content_imported_versions",
        "koinon_content_sync_work",
        "koinon_content_sync_runs",
        "koinon_content_sync_states",
        "koinon_content_sync_completion_evidence",
        "koinon_content_publication_baselines",
        "koinon_content_publication_transactions",
        "koinon_content_publication_targets",
    }
    if not required <= set(inspect(connection).get_table_names()):
        return
    if connection.scalar(text("SELECT to_regprocedure('public.koinon_guard_file_resolution()')")):
        return
    for statement in statements():
        connection.execute(text(statement))
