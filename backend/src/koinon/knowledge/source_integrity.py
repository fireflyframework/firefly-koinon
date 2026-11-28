# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bounded source policy inputs shared by ordinary and retained evidence readers."""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING

from pyfly.kernel import PayloadTooLargeException

from koinon.catalog.errors import AccessDenied

if TYPE_CHECKING:
    from koinon.answers.release_proof_dtos import MemoryIntegrityPin


def unavailable():
    return AccessDenied("This source is unavailable in the selected context", code="EVIDENCE_UNAVAILABLE")


class SourceOccurrences:
    """Count original positions before collapsing exact duplicates by reference ID."""

    def __init__(self):
        self.by_id = {}
        self.count = 0

    def reserve(self, count):
        self.count += count
        if self.count > 500:
            raise PayloadTooLargeException("Select fewer transitive sources", code="EVIDENCE_TOO_LARGE")

    def remember(self, reference):
        if self.by_id.setdefault(reference.id, reference) != reference:
            raise unavailable()


def unique_sources(references, *, aggregate=None):
    occurrences = aggregate if aggregate is not None else SourceOccurrences()
    selected = {}
    for reference in references:
        occurrences.reserve(1)
        occurrences.remember(reference)
        selected[reference.id] = reference
    return tuple(selected.values())


@dataclass(frozen=True, slots=True)
class SourcePolicyIdentity:
    """Private projection of one verified persisted source; it confers no read permission."""

    parent: MemoryIntegrityPin
    ordinal: int
    reference_sha256: str
    quote_sha256: str | None
    quote_octets: int | None
    id: str
    asset_id: str
    kind: str
    source_id: str | None
    knowledge_item_id: str | None
    knowledge_version_id: str | None
    knowledge_version: int | None
    source_version_id: str | None
    extraction_id: str | None
    source_part_id: str | None
    source_part_sha256: str | None
    recorded_page: int | None
    page_basis: str | None
    used_revision: str | None
    snapshot_id: str | None
    query_id: str | None
    chunk_id: str | None
    page: int | None


def capture_result_occurrences(pin, row):
    """Translate the original persisted values inside the credentialed memory publisher."""
    from koinon.assistants.memory.mappers import digest
    from koinon.evidence.dtos import SourceReference

    if (pin.id, pin.run_id, pin.kind) != (row.id, row.run_id, row.kind):
        raise unavailable()
    payload = row.payload
    if not isinstance(payload, dict) or digest({"kind": row.kind, "payload": payload}) != pin.sha256:
        raise unavailable()
    if "source_manifest" not in payload:
        return ()
    manifest = payload["source_manifest"]
    if not isinstance(manifest, dict) or not isinstance(manifest.get("sources", []), list):
        raise unavailable()
    values = manifest.get("sources", [])
    bounded = SourceOccurrences()
    bounded.reserve(len(values))
    output = []
    for ordinal, raw in enumerate(values):
        try:
            reference = SourceReference.model_validate(raw)
        except ValueError as exc:
            raise unavailable() from exc
        bounded.remember(reference)
        quote = reference.quote.encode("utf-8") if reference.quote is not None else None
        output.append(
            SourcePolicyIdentity(
                parent=pin,
                ordinal=ordinal,
                reference_sha256=digest(raw),
                quote_sha256=sha256(quote).hexdigest() if quote is not None else None,
                quote_octets=len(quote) if quote is not None else None,
                **reference.model_dump(
                    exclude={"title", "section", "quote", "current_revision", "availability"}
                ),
            )
        )
    return tuple(output)


@dataclass(frozen=True, slots=True)
class SourcePolicyResolution:
    availability: str
    current_revision: str | None


def document_policy(
    *,
    source_found,
    source_revision,
    chunk_requested,
    chunk_found,
    chunk_sha256,
    used_revision,
    quote_present,
    quote_matches,
):
    """Evaluate the original chunk and metadata revision rules on bounded native facts."""
    if not source_found:
        return SourcePolicyResolution("unverified", None)
    if (used_revision or "").startswith("chunk-sha256:"):
        if not chunk_requested:
            raise unavailable()
        if chunk_sha256 is None:
            return SourcePolicyResolution("changed", None)
        revision = "chunk-sha256:" + chunk_sha256
        if revision != used_revision:
            return SourcePolicyResolution("changed", revision)
        if quote_present and quote_matches is not True:
            raise unavailable()
        return SourcePolicyResolution("available", revision)

    changed = used_revision is not None and source_revision is not None and used_revision != source_revision
    if chunk_requested and chunk_found and quote_present and quote_matches is None:
        # An observation for older chunk bytes cannot establish membership in the new bytes.
        raise unavailable()
    available = (
        chunk_found and (not quote_present or quote_matches is True)
        if chunk_requested
        else not quote_present and source_revision is not None
    )
    return SourcePolicyResolution(
        "changed" if changed else "available" if available else "unverified", source_revision
    )


class DatasetPolicyState:
    """Compute the canonical active-table revision once per native dataset."""

    def __init__(self, tables):
        self.tables = {row.id: row.current_snapshot_id for row in tables}
        current = sorted((str(key), str(value)) for key, value in self.tables.items())
        self.revision = (
            sha256(json.dumps(current, separators=(",", ":")).encode()).hexdigest() if current else None
        )

    def resolve(self, *, used_revision, quote_present, snapshot, pinned):
        revision = self.revision
        availability = "available" if self.tables and not quote_present else "unverified"
        if snapshot is not None:
            if pinned is None:
                raise unavailable()
            if pinned.table_id not in self.tables:
                availability = "changed"
            else:
                current = self.tables[pinned.table_id]
                revision = str(current)
                availability = "available" if current == snapshot and pinned.status == "READY" else "changed"
        elif used_revision is not None and revision != used_revision:
            availability = "changed" if revision else "unverified"
        return SourcePolicyResolution(availability, revision)
