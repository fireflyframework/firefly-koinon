# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bounded generation verification at the HTTP contract boundary."""

import json

import httpx
import pytest

from flycanon.core.projection_manifest import projection_manifest_sha256
from flycanon.core.services.retrieval import chroma_store

from .test_chroma_store import Wire, store


@pytest.mark.asyncio
async def test_oversized_wrapped_record_prevents_earlier_mutations(monkeypatch):
    monkeypatch.setattr(chroma_store, "_MAX_REQUEST", 560)
    records = [
        {"id": "first", "text": "small", "metadata": {}, "embedding": [0.2, 0.9]},
        {"id": "large", "text": "x" * 300, "metadata": {}, "embedding": [0.6, 0.3]},
    ]
    wire = Wire()
    operations = []

    def handler(request):
        if request.method == "GET":
            return wire(request)
        operations.append(request.url.path.rsplit("/", 1)[-1])
        return httpx.Response(200, json={"ids": []})

    async with store(handler) as client:
        with pytest.raises(chroma_store.ChromaContractError, match="generation_budget"):
            await client.publish_generation(
                records,
                namespace="workspace",
                generation_id="gen",
                incarnation="epoch",
                manifest_sha256=projection_manifest_sha256(records),
            )
    assert "add" not in operations


@pytest.mark.asyncio
async def test_repeated_membership_page_fails_without_infinite_pagination():
    record = {"id": "chunk", "text": "text", "metadata": {}, "embedding": [1, 0]}
    wire = Wire()
    offsets = []

    def handler(request):
        if request.method == "GET":
            return wire(request)
        selection = json.loads(request.content)
        offsets.append(selection["offset"])
        assert len(offsets) <= 2, "Membership pagination repeated a page without making progress"
        physical = chroma_store._generation_id("scope", "generation", record["id"])
        return httpx.Response(200, json={"ids": [physical]})

    async with store(handler, batch_size=1) as client:
        with pytest.raises(chroma_store.ChromaContractError, match="generation_integrity"):
            await client.verify_generation(
                [record],
                namespace="scope",
                generation_id="generation",
                incarnation="epoch",
                manifest_sha256=projection_manifest_sha256([record]),
            )
    assert offsets == [0, 1]


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "retryable"), [(401, False), (429, True), (503, True)])
async def test_generation_verification_classifies_http_failures(status, retryable):
    wire = Wire()
    wire.reply = httpx.Response(status)

    async with store(wire) as client:
        with pytest.raises(chroma_store.ChromaContractError, match="http_status") as error:
            await client.verify_generation(
                [],
                namespace="scope",
                generation_id="empty",
                incarnation="epoch",
                manifest_sha256=projection_manifest_sha256([]),
            )
    assert error.value.retryable is retryable


@pytest.mark.asyncio
async def test_nonstring_metadata_key_cannot_be_coerced_into_a_prepared_payload():
    prepared = {"id": "one", "text": "text", "metadata": {"1": "value"}, "embedding": [1, 0]}
    invalid = prepared | {"metadata": {1: "value"}}
    wire = Wire()
    async with store(wire) as client:
        with pytest.raises(chroma_store.ChromaContractError, match="input"):
            await client.publish_generation(
                [invalid],
                namespace="scope",
                generation_id="generation",
                incarnation="epoch",
                manifest_sha256=projection_manifest_sha256([prepared]),
            )
    assert len(wire.requests) == 1


@pytest.mark.asyncio
async def test_generation_query_filters_before_ranking_and_returns_identity_only():
    wire = Wire()
    requests = []

    def handler(request):
        if request.method == "GET":
            return wire(request)
        data = json.loads(request.content)
        requests.append(data)
        return httpx.Response(
            200,
            json={
                "ids": [[chroma_store._generation_id("scope", "current", "chunk")]],
                "metadatas": [
                    [
                        {
                            "_namespace": "scope",
                            "_koinon_logical_id": "chunk",
                            "_koinon_generation": "current",
                            "_koinon_manifest": "a" * 64,
                            "_koinon_incarnation": "blue",
                        }
                    ]
                ],
                "distances": [[0.25]],
            },
        )

    async with store(handler) as client:
        hits = await client.search_generations(
            [1.0, 0.0], namespace="scope", incarnation="blue", generations={"current": ("a" * 64, 1)}, top_k=1
        )
    assert [(hit.chunk_id, hit.generation_id, hit.score) for hit in hits] == [("chunk", "current", 0.75)]
    assert requests[0]["where"] == {
        "$and": [
            {"_namespace": {"$eq": "scope"}},
            {"_koinon_incarnation": {"$eq": "blue"}},
            {"_koinon_generation": {"$in": ["current"]}},
        ]
    }
    assert requests[0]["include"] == ["metadatas", "distances"]
