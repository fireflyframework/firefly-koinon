# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exact requested-part policy for source-bearing results selected by a recorded transfer."""

import json

from koinon.answers.release_proof_dtos import ReleaseProofSource
from koinon.evidence.access import unavailable


def requested_parameters(source, supporting_result_ids=None):
    proof = ReleaseProofSource.model_validate_json(source.model_dump_json())
    if proof.kind != "document" or not proof.source_part_id:
        raise unavailable()
    part = proof.model_dump(
        mode="json", exclude_none=True, exclude={"source_reference_id", "supporting_result_ids"}
    )
    part["id"] = proof.source_reference_id
    supporting = proof.supporting_result_ids if supporting_result_ids is None else supporting_result_ids
    if (
        not isinstance(supporting, (tuple, list))
        or not 1 <= len(supporting) <= 2000
        or any(not isinstance(v, str) or not 1 <= len(v) <= 64 for v in supporting)
        or len(set(supporting)) != len(supporting)
        or not set(proof.supporting_result_ids).issubset(supporting)
    ):
        raise unavailable()
    return {"requested": json.dumps(part), "supporting": json.dumps(supporting)}


# The database compares the original protected reference in place. The reader receives one boolean.
# Validate fields excluded from identity separately, including null fields and their original types.
REQUESTED_PART_MATCH = """
    CASE WHEN payload::jsonb#>'{source_manifest,sources}' IS NULL THEN true
         WHEN jsonb_typeof(payload::jsonb#>'{source_manifest,sources}')<>'array' THEN false
         WHEN jsonb_array_length(payload::jsonb#>'{source_manifest,sources}')=0 THEN true
         WHEN jsonb_array_length(payload::jsonb#>'{source_manifest,sources}')<>1 THEN false
         ELSE result_id IN (SELECT value FROM jsonb_array_elements_text(CAST(:supporting AS jsonb)))
            AND payload::jsonb#>'{source_manifest,complete}'='true'::jsonb
            AND EXISTS (
               SELECT FROM (SELECT payload::jsonb#>'{source_manifest,sources,0}' AS s) r
               WHERE jsonb_typeof(s)='object'
               AND s - ARRAY['id','kind','asset_id','source_id','source_version_id','extraction_id',
                   'source_part_id','source_part_sha256','used_revision','recorded_page','page_basis',
                   'knowledge_item_id','knowledge_version_id','knowledge_version','snapshot_id','page',
                   'chunk_id','query_id','quote','title','section','availability','current_revision']='{}'::jsonb
               AND jsonb_strip_nulls(s-ARRAY['title','section','availability','current_revision'])
                   =CAST(:requested AS jsonb)
               AND jsonb_typeof(s->'title')='string' AND char_length(s->>'title') BETWEEN 1 AND 255
               AND (s->>'section' IS NULL OR jsonb_typeof(s->'section')='string' 
                   AND char_length(s->>'section')<=512)
               AND (NOT s ? 'availability' OR s->>'availability' IN ('changed','unverified','available'))
               AND (s->>'current_revision' IS NULL OR jsonb_typeof(s->'current_revision')='string'
                    AND char_length(s->>'current_revision') BETWEEN 1 AND 128))
    END
"""
