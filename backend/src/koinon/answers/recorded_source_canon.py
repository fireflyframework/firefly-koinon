# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Restricted Canon adapter for reference-bound original quote predicates."""

import json
from dataclasses import asdict, dataclass
from hashlib import sha256

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from koinon.assistants.memory.mappers import digest
from koinon.knowledge.source_integrity import SourcePolicyIdentity, document_policy, unavailable


@dataclass(frozen=True, slots=True)
class CanonDocumentPredicate:
    occurrence: SourcePolicyIdentity
    database: str
    installation: str
    workspace: str
    tenant: str
    source_id: str
    key: str


@dataclass(frozen=True, slots=True)
class CanonDocumentObservation:
    availability: str
    current_revision: str | None
    epoch: int
    truncations: int


def _candidate(identity, source_id):
    if identity.kind != "document" or identity.source_part_id is not None or not source_id:
        raise unavailable()
    body = asdict(identity)
    body["parent"] = identity.parent.model_dump(mode="json")
    return {
        "key": digest(["canon-chunk-original-v1", source_id, body]),
        "source": source_id,
        "chunk": identity.chunk_id,
        "qhash": identity.quote_sha256,
        "qbytes": identity.quote_octets,
    }


async def _observe(session, tenant, workspace, inputs, *, capture):
    if not inputs:
        return ()
    if len(inputs) > 500:
        raise unavailable()
    signature = (
        "SELECT public.canon_capture_recorded_predicates(:tenant,:workspace,CAST(:inputs AS jsonb))"
        if capture
        else "SELECT public.canon_compare_recorded_predicates(:tenant,:workspace,CAST(:inputs AS jsonb))"
    )
    try:
        rows = await session.scalar(
            text(signature), {"tenant": tenant, "workspace": workspace, "inputs": json.dumps(inputs)}
        )
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "22023":
            raise unavailable() from exc
        raise
    if (
        not isinstance(rows, list)
        or len(rows) != len(inputs)
        or any(v["key"] != src["key"] for v, src in zip(rows, inputs, strict=True))
    ):
        raise unavailable()
    return rows


async def capture_document_predicates(session, tenant, workspace, candidates):
    """Bind each original quote to native chunk bytes in the trusted publishing context."""
    if len(candidates) > 500:
        raise unavailable()
    inputs = []
    for identity, source_id, quote in candidates:
        if quote is not None and (not isinstance(quote, str) or len(quote) > 8000):
            raise unavailable()
        value = quote.encode("utf-8") if quote is not None else None
        if (
            len(value) if value is not None else None,
            sha256(value).hexdigest() if value is not None else None,
        ) != (identity.quote_octets, identity.quote_sha256):
            raise unavailable()
        inputs.append({**_candidate(identity, source_id), "quote": quote})
    rows = await _observe(session, tenant, workspace, inputs, capture=True)
    return tuple(
        CanonDocumentPredicate(
            identity, r["database"], r["installation"], workspace, tenant, source_id, r["key"]
        )
        for (identity, source_id, _), r in zip(candidates, rows, strict=True)
    )


async def compare_document_predicates(session, tenant, workspace, candidates, originals):
    """Return policy decisions and monotonic fence observations for exact original occurrences."""
    if len(candidates) != len(originals) or len(candidates) > 500:
        raise unavailable()
    inputs = []
    for (identity, source_id), original in zip(candidates, originals, strict=True):
        item = _candidate(identity, source_id)
        if (identity, source_id, tenant, workspace, item["key"]) != (
            original.occurrence,
            original.source_id,
            original.tenant,
            original.workspace,
            original.key,
        ):
            raise unavailable()
        inputs.append(item)
    rows = await _observe(session, tenant, workspace, inputs, capture=False)
    output = []
    for (identity, _), r, original in zip(candidates, rows, originals, strict=True):
        if (r["database"], r["installation"]) != (original.database, original.installation):
            raise unavailable()
        matches = r["matches"] if r["original_chunk_sha256"] == r["chunk_sha256"] else None
        verdict = document_policy(
            source_found=r["found"],
            source_revision=r["revision"],
            chunk_requested=identity.chunk_id is not None,
            chunk_found=r["chunk_sha256"] is not None,
            chunk_sha256=r["chunk_sha256"],
            used_revision=identity.used_revision,
            quote_present=identity.quote_octets is not None,
            quote_matches=matches,
        )
        output.append(
            CanonDocumentObservation(
                verdict.availability, verdict.current_revision, r["epoch"], r["truncations"]
            )
        )
    return tuple(output)
