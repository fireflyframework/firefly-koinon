# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Original references retain occurrence limits and quote-specific policy identity."""

import pytest
from pyfly.kernel import PayloadTooLargeException

from koinon.catalog.errors import AccessDenied
from koinon.evidence.dtos import SourceReference
from koinon.knowledge.evidence_sources import NativeSourceResolver
from tests.assistants.test_service import assistants as assistants


async def test_conflicting_originals_cannot_replace_one_another_in_source_bounds():
    resolver = NativeSourceResolver(None, None, None)
    first = SourceReference(id="citation", asset_id="document", title="Document", kind="document")
    second = first.model_copy(update={"quote": ""})
    assert await resolver.resolve_bounds("owner", "tenant", [first, first]) == (first,)
    with pytest.raises(AccessDenied):
        await resolver.resolve_bounds("owner", "tenant", [first, second])
    with pytest.raises(AccessDenied):
        await resolver.resolve("owner", "tenant", [first, second])


async def test_source_occurrences_are_bounded_before_deduplicating_equal_references():
    resolver = NativeSourceResolver(None, None, None)
    ref = SourceReference(id="citation", asset_id="document", title="Document", kind="document")
    assert await resolver.resolve_bounds("owner", "tenant", [ref] * 500) == (ref,)
    with pytest.raises(PayloadTooLargeException):
        await resolver.resolve_bounds("owner", "tenant", [ref] * 501)


def test_trusted_capture_binds_original_occurrence_and_excludes_protected_strings():
    from types import SimpleNamespace

    from koinon.answers.release_proof_dtos import MemoryIntegrityPin
    from koinon.assistants.memory.mappers import digest
    from koinon.knowledge import source_integrity

    capture = getattr(source_integrity, "capture_result_occurrences", None)
    assert callable(capture), "Verified result pins need a source occurrence projection"
    original = {
        "id": "citation",
        "asset_id": "asset",
        "title": "Private recorded title",
        "section": "Private heading",
        "kind": "document",
        "quote": "privé",
        "chunk_id": "chunk",
    }
    payload = {"source_manifest": {"complete": True, "sources": [original, original]}}
    row = SimpleNamespace(id="result", run_id="run", kind="search", payload=payload)
    pin = MemoryIntegrityPin(
        id=row.id,
        run_id=row.run_id,
        kind=row.kind,
        native_sha256="b" * 64,
        sha256=digest({"kind": row.kind, "payload": payload}),
    )
    first, second = capture(pin, row)
    assert (first.ordinal, second.ordinal) == (0, 1)
    assert first.parent == second.parent == pin and first.asset_id == "asset" and first.chunk_id == "chunk"
    assert first.quote_octets == len("privé".encode()) and first.reference_sha256 == digest(original)
    assert all(secret not in repr(first) for secret in ("Private recorded title", "Private heading", "privé"))
    row.payload["source_manifest"]["sources"][1] = {**original, "quote": ""}
    with pytest.raises(AccessDenied):
        capture(pin, row)
    changed_pin = pin.model_copy(update={"sha256": digest({"kind": row.kind, "payload": row.payload})})
    with pytest.raises(AccessDenied):
        capture(changed_pin, row)
    for field in ("id", "kind", "run_id"):
        with pytest.raises(AccessDenied):
            capture(pin.model_copy(update={field: "unrelated"}), row)


@pytest.mark.parametrize(
    ("used", "chunk_hash", "matched", "expected"),
    [
        ("chunk-sha256:one", "one", False, "deny"),
        ("chunk-sha256:one", "two", None, "changed"),
        ("chunk-sha256:one", None, None, "changed"),
        ("source", "one", False, "unverified"),
        ("older", "one", False, "changed"),
        ("source", "one", None, "deny"),
        ("source", "one", True, "available"),
    ],
)
def test_document_policy_keeps_exact_quote_branches(used, chunk_hash, matched, expected):
    from koinon.knowledge import source_integrity

    decide = getattr(source_integrity, "document_policy", None)
    assert callable(decide), "Both native readers must use the original document decision"
    args = dict(
        source_found=True,
        source_revision="source",
        chunk_requested=True,
        chunk_found=chunk_hash is not None,
        chunk_sha256=chunk_hash,
        used_revision=used,
        quote_present=True,
        quote_matches=matched,
    )
    if expected == "deny":
        with pytest.raises(AccessDenied):
            decide(**args)
    else:
        verdict = decide(**args)
        assert verdict.availability == expected
        assert verdict.current_revision == (
            "chunk-sha256:" + chunk_hash
            if used.startswith("chunk-sha256:") and chunk_hash
            else None
            if used.startswith("chunk-sha256:")
            else "source"
        )


@pytest.mark.parametrize("many", [False, True])
async def test_origin_authority_rejects_conflicting_or_excess_source_occurrences(assistants, many):
    from types import SimpleNamespace

    from koinon.assistants.memory.egress import MemoryEgress

    raw = dict(id="r", asset_id="document", title="Document", kind="document")
    refs = [raw] * 501 if many else [raw, {**raw, "quote": ""}]
    row = SimpleNamespace(payload={"source_manifest": {"complete": True, "sources": refs}})
    origin = SimpleNamespace(access_token_id=None, scope={})
    with pytest.raises(PayloadTooLargeException if many else AccessDenied):
        await (
            assistants[1]
            .get_bean(MemoryEgress)
            .origin_sources("issuer|admin", "issuer|other", "north", origin, (row,))
        )


def test_separate_remembered_dependencies_share_one_limit_and_preserve_their_own_result():
    from koinon.knowledge.source_integrity import SourceOccurrences, unique_sources

    first = SourceReference(id="first", asset_id="asset", title="A", kind="document")
    second = first.model_copy(update={"id": "second"})
    budget = SourceOccurrences()
    assert unique_sources((first for _ in range(499)), aggregate=budget) == (first,)
    assert unique_sources((second,), aggregate=budget) == (second,)
    with pytest.raises(PayloadTooLargeException):
        unique_sources((first,), aggregate=budget)
    budget = SourceOccurrences()
    unique_sources((first,), aggregate=budget)
    with pytest.raises(AccessDenied):
        unique_sources((first.model_copy(update={"quote": ""}),), aggregate=budget)


@pytest.mark.parametrize("case", ["same", "conflicting", "over_limit"])
async def test_grounded_memory_proof_uses_all_recorded_positions(monkeypatch, case):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from koinon.answers import receipts
    from koinon.assistants.memory.service import PersonalConversationMemory

    # Isolate the occurrence check after the signed message receipt has been verified.
    monkeypatch.setattr(receipts, "verified_release", lambda *_: SimpleNamespace(outcome="grounded"))
    reference = SourceReference(id="ref", kind="document", asset_id="doc", title="Document")
    raw = reference.model_dump(mode="json")
    originals = [raw, raw]
    if case == "conflicting":
        originals = [raw, {**raw, "quote": "Another passage"}]
    if case == "over_limit":
        originals = [raw] * 501
    row = SimpleNamespace(
        run_id="run", kind="search", payload={"source_manifest": {"complete": True, "sources": originals}}
    )
    service = SimpleNamespace(
        runs=SimpleNamespace(find_by_id=AsyncMock(return_value=SimpleNamespace(message_id="message"))),
        message_repository=SimpleNamespace(find_by_id=AsyncMock(return_value=object())),
    )
    resolver = SimpleNamespace(
        resolve=AsyncMock(return_value=[reference.model_copy(update={"availability": "available"})])
    )
    memory = SimpleNamespace(
        assistants=SimpleNamespace(get=lambda: service), sources=SimpleNamespace(get=lambda: resolver)
    )
    assert await PersonalConversationMemory.answer_proven(memory, "owner", "tenant", [row], ()) is (
        case == "same"
    )
    if case != "same":
        resolver.resolve.assert_not_awaited()
