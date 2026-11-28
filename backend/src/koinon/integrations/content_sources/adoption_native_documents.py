# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Read the current Canon extraction and the actual searchable chunks for an adoption."""

from dataclasses import asdict

from flycanon.core.services.sources.lineage.dtos import SourcePublicationBinding
from sqlalchemy import text

from koinon.integrations.content_sources.adoption_documents import DocumentManifest, NativePart
from koinon.integrations.content_sources.file_intake_port import changed


async def document_manifest(native, tenant, producer) -> DocumentManifest:
    scope = dict(
        tenant=tenant,
        workspace=producer["native_workspace_id"],
        source=producer["native_source_id"],
        version=producer["native_version_id"],
    )
    if producer["native_domain"] != "canon" or producer["native_asset_id"] != scope["source"]:
        raise changed()
    header = (
        (
            await native.execute(
                text("""
        SELECT h.extraction_id,v.filename,v.source_publication_json,raw.id AS raw_id,raw.sha256,raw.bytes,
               e.implementation,e.normalized_artifact_id,e.projection,
               normalized.sha256 AS normalized_sha,s.n_chunks,
               (SELECT count(*) FROM (SELECT 1 FROM canon_chunks c WHERE
                 (c.tenant_id,c.workspace_id,c.source_id)=(h.tenant_id,h.workspace_id,h.source_id)
                 LIMIT 4097) bounded) AS actual_chunks
          FROM canon_source_heads h
          JOIN canon_sources s ON (s.tenant_id,s.workspace_id,s.id)=(h.tenant_id,h.workspace_id,h.source_id)
          JOIN canon_source_versions v ON (v.id,v.tenant_id,v.workspace_id,v.source_id)=
               (h.version_id,h.tenant_id,h.workspace_id,h.source_id)
          JOIN canon_source_extractions e ON (e.id,e.version_id,e.tenant_id,e.workspace_id,e.source_id)=
               (h.extraction_id,v.id,h.tenant_id,h.workspace_id,h.source_id)
          JOIN canon_source_artifacts raw ON raw.id=v.artifact_id AND raw.role='raw'
          JOIN canon_source_artifacts normalized ON normalized.id=e.normalized_artifact_id
               AND normalized.role='normalized'
         WHERE (h.tenant_id,h.workspace_id,h.source_id,h.version_id)=(:tenant,:workspace,:source,:version)
           AND e.purpose='ingestion' AND e.coverage='file_section' AND s.status='ingested'
    """),
                scope,
            )
        )
        .mappings()
        .one_or_none()
    )
    binding = asdict(SourcePublicationBinding(producer["attempt_id"], producer["descriptor_sha256"]))
    if (
        header is None
        or header["source_publication_json"] != binding
        or (header["sha256"], header["bytes"]) != (producer["sha256"], producer["size_bytes"])
        or not (0 < header["actual_chunks"] == header["n_chunks"] == header["projection"]["n_chunks"] <= 4096)
        or header["normalized_sha"] != header["projection"]["content_sha256"]
    ):
        raise changed()
    scope.update(extraction=header["extraction_id"], normalized=header["normalized_artifact_id"])
    steps = (
        (
            await native.execute(
                text("""
        SELECT step.stage, step.implementation, step.parameters, i.id AS input_id, i.role AS input_role,
               o.id AS output_id, o.role AS output_role
          FROM canon_source_transform_steps step
          JOIN canon_source_artifacts i ON i.id=step.input_artifact_id
          JOIN canon_source_artifacts o ON o.id=step.output_artifact_id
         WHERE (step.tenant_id,step.workspace_id,step.source_id,step.extraction_id)=
               (:tenant,:workspace,:source,:extraction)
         ORDER BY step.ordinal LIMIT 4
    """),
                scope,
            )
        )
        .mappings()
        .all()
    )
    if (
        len(steps) != 3
        or steps[0]["input_id"] != header["raw_id"]
        or [(step["stage"], step["input_role"], step["output_role"]) for step in steps]
        != [
            ("normalize", "raw", "normalizer_output"),
            ("merge", "normalizer_output", "merged"),
            ("pii_policy", "merged", "normalized"),
        ]
        or (steps[0]["output_id"], steps[1]["output_id"], steps[2]["output_id"])
        != (steps[1]["input_id"], steps[2]["input_id"], header["normalized_artifact_id"])
        or steps[0]["parameters"].get("merge_included") is not True
    ):
        raise changed()
    rows = (
        (
            await native.execute(
                text("""
        SELECT p.id,p.kind,p.ordinal,p.sha256,p.section_path,p.page,p.parent_id,p.char_start,p.char_end,
               (p.artifact_id=:normalized AND octet_length(p.text)<=16777216 AND
                  encode(sha256(convert_to(p.text,'UTF8')),'hex')=p.sha256
                  AND (p.kind='section' OR (
                     (c.index_in_source,c.total_chunks,c.content,c.char_start,c.char_end) =
                     (p.ordinal,:count,p.text,p.char_start,p.char_end) AND
                     c.page IS NOT DISTINCT FROM p.page AND to_jsonb(c.section_path) IS NOT DISTINCT FROM
                     nullif(p.section_path::jsonb,'null'::jsonb)))) AS matches
          FROM canon_source_parts p LEFT JOIN canon_chunks c ON
               (c.tenant_id,c.workspace_id,c.source_id,c.id)=
               (p.tenant_id,p.workspace_id,p.source_id,p.projection_chunk_id)
         WHERE (p.tenant_id,p.workspace_id,p.source_id,p.extraction_id)=
               (:tenant,:workspace,:source,:extraction)
         ORDER BY p.kind,p.ordinal LIMIT 8193
    """),
                {**scope, "count": header["actual_chunks"]},
            )
        )
        .mappings()
        .all()
    )
    sections, chunks = [], []
    if len(rows) > 8192:
        raise changed()
    for row in rows:
        if row["matches"] is not True or row["kind"] not in ("chunk", "section"):
            raise changed()
        path = row["section_path"]
        (sections if row["kind"] == "section" else chunks).append(
            NativePart(
                row["id"],
                row["ordinal"],
                row["sha256"],
                tuple(path) if isinstance(path, list) else path,
                row["page"],
                row["parent_id"],
                row["char_start"],
                row["char_end"],
            )
        )
    if len(chunks) != header["actual_chunks"] or not sections:
        raise changed()
    return DocumentManifest(
        scope["version"],
        scope["extraction"],
        header["filename"],
        header["sha256"],
        header["bytes"],
        steps[0]["implementation"],
        header["implementation"]["chunker"],
        tuple(sections),
        tuple(chunks),
    )
