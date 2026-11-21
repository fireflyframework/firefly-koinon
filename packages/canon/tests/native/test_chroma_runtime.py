# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Opt-in qualification against a disposable Rust Chroma server and TLS ingress.

KOINON_CHROMA_RUNTIME_CONFIG names a private JSON fixture descriptor. The fixture
must preprovision a new collection; these tests never administer an existing one.
No Chroma SDK, model, or embedding-function construction is used.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import ssl
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest
from pyfly.agentic.exceptions import VectorStoreError
from pyfly.agentic.vectorstores.types import SearchFilter, VectorDocument

from flycanon.core.services.retrieval.chroma_store import ChromaContractError, JsonChromaVectorStore


class _RuntimeConfiguration(dict):
    def __repr__(self):
        return "<disposable Chroma fixture; credentials redacted>"


@pytest.fixture
def runtime():
    path = os.environ.get("KOINON_CHROMA_RUNTIME_CONFIG")
    if not path:
        pytest.skip("Requires an explicitly provisioned disposable Chroma TLS fixture")
    value = json.loads(Path(path).read_text())
    assert value.pop("fixture") == "koinon-disposable-chroma-1.5.9"
    endpoint = urlsplit(value["endpoint"])
    assert endpoint.scheme == "https" and endpoint.hostname in {"localhost", "127.0.0.1"}
    assert value["collection_name"] == "koinon_runtime_qualification"
    value["api_key"] = Path(value.pop("token_file")).read_text()
    return _RuntimeConfiguration(value)


async def test_real_crud_preserves_equal_logical_ids_and_source_membership(runtime):
    scope = uuid4().hex
    first, second = f"{scope}/a", f"{scope}/b"
    shared_id = "same-logical-id"
    async with JsonChromaVectorStore(**runtime) as store:
        try:
            await store.upsert(
                [
                    VectorDocument(
                        id=shared_id,
                        text="First scope",
                        embedding=[1.0, 0.0],
                        metadata={"source_id": "allowed"},
                    ),
                    VectorDocument(
                        id="excluded",
                        text="Excluded source",
                        embedding=[1.0, 0.0],
                        metadata={"source_id": "excluded"},
                    ),
                ],
                namespace=first,
            )
            await store.upsert(
                [
                    VectorDocument(
                        id=shared_id,
                        text="Second scope",
                        embedding=[0.0, 1.0],
                        metadata={"source_id": "allowed"},
                    ),
                ],
                namespace=second,
            )
            allowed = [SearchFilter(field="source_id", operator="in", value=["allowed"])]
            rows = await store.search([1.0, 0.0], namespace=first, filters=allowed)
            assert [(r.document.id, r.document.text) for r in rows] == [(shared_id, "First scope")]
            assert rows[0].score == pytest.approx(1.0, abs=1e-6)
            other = await store.search([1.0, 0.0], namespace=second, filters=allowed)
            assert [(r.document.id, r.document.text) for r in other] == [(shared_id, "Second scope")]
            assert other[0].score == pytest.approx(0.0, abs=1e-6)
            await store.upsert(
                [
                    VectorDocument(
                        id=shared_id,
                        text="First updated",
                        embedding=[1.0, 0.0],
                        metadata={"source_id": "allowed"},
                    ),
                ],
                namespace=first,
            )
            rows = await store.search([1.0, 0.0], namespace=first, filters=allowed)
            assert [r.document.text for r in rows] == ["First updated"]
            await store.delete([shared_id], namespace=first)
            assert await store.search([1.0, 0.0], namespace=first, filters=allowed) == []
            other = await store.search([0.0, 1.0], namespace=second, filters=allowed)
            assert [r.document.text for r in other] == ["Second scope"]
            assert other[0].score == pytest.approx(1.0, abs=1e-6)
        finally:
            await store.delete([shared_id, "excluded"], namespace=first)
            await store.delete([shared_id], namespace=second)
    async with JsonChromaVectorStore(**runtime) as reopened:
        assert await reopened.search([1.0, 0.0], namespace=first) == []


@pytest.mark.parametrize("mutation", ["identity", "profile", "dimension", "credential", "tls"])
async def test_real_readiness_rejects_mismatched_contract_and_transport(runtime, mutation):
    if mutation == "identity":
        runtime["collection_id"] = str(uuid4())
    elif mutation == "profile":
        runtime["profile_sha256"] = "0" * 64
    elif mutation == "dimension":
        runtime["dimension"] = 3
    elif mutation == "credential":
        runtime["api_key"] = uuid4().hex
    else:
        runtime.pop("ca_file")
    store = JsonChromaVectorStore(**runtime)
    try:
        expected = {"credential": "http_status", "tls": "transport"}.get(mutation, "collection_contract")
        with pytest.raises(ChromaContractError) as failure:
            await store.initialise()
        assert failure.value.code == expected
        with pytest.raises(VectorStoreError):
            await store.search([1.0, 0.0])
    finally:
        await store.close()


async def test_real_ingress_denies_unauthenticated_and_administrative_requests(runtime):
    base = f"/api/v2/tenants/{runtime['tenant']}/databases/{runtime['database']}/collections"
    collection = f"{base}/{runtime['collection_id']}"
    lookup = f"{base}/{runtime['collection_name']}"
    context = ssl.create_default_context(cafile=runtime["ca_file"])
    async with httpx.AsyncClient(
        base_url=runtime["endpoint"], verify=context, trust_env=False, follow_redirects=False, timeout=5
    ) as client:
        assert (await client.get(lookup)).status_code == 401
        assert (await client.get(lookup, headers={"Authorization": "Bearer invalid"})).status_code == 401
        client.headers["Authorization"] = f"Bearer {runtime['api_key']}"
        assert (await client.get(lookup)).status_code == 200
        for method, path in [
            ("POST", "/api/v2/reset"),
            ("POST", "/api/v2/tenants"),
            ("POST", f"/api/v2/tenants/{runtime['tenant']}/databases"),
            ("POST", base),
            ("GET", base),
            ("PUT", collection),
            ("DELETE", lookup),
            ("GET", f"{collection}/get"),
            ("POST", f"{base}/{uuid4()}/get"),
            ("POST", f"{base}/{uuid4()}/add"),
            ("GET", "/api/v2/version"),
            ("POST", f"{base}/{uuid4()}/upsert"),
        ]:
            assert (await client.request(method, path, json={})).status_code == 403, (method, path)


async def test_real_generation_replay_verifies_every_member_and_isolates_retirement(runtime, monkeypatch):
    from flycanon.core.projection_manifest import projection_manifest_sha256

    namespace, other_namespace = uuid4().hex, uuid4().hex
    generation_id, other_generation = uuid4().hex, uuid4().hex
    records = [
        {"id": str(i), "text": f"Chunk {i}", "metadata": {"page": i}, "embedding": [0.1, 0.4]}
        for i in range(3)
    ]
    target = dict(
        namespace=namespace,
        generation_id=generation_id,
        incarnation="epoch-1",
        manifest_sha256=projection_manifest_sha256(records),
    )
    alternate = target | {"generation_id": other_generation}
    neighbor = target | {"namespace": other_namespace}
    async with JsonChromaVectorStore(**runtime, batch_size=1) as store:
        mutate = store._mutate

        async def interrupt_after_add(operation, batch):
            await mutate(operation, batch)
            if operation == "add":
                raise ConnectionError("Worker disconnected after the first acknowledged batch")

        with monkeypatch.context() as patch:
            patch.setattr(store, "_mutate", interrupt_after_add)
            with pytest.raises(ConnectionError, match="first acknowledged batch"):
                await store.publish_generation(records, **target)
        with pytest.raises(ChromaContractError, match="generation_missing"):
            await store.verify_generation(records, **target)
        receipt = await store.publish_generation(records, **target)
        assert (receipt.generation_id, receipt.record_count, receipt.manifest_sha256) == (
            generation_id,
            len(records),
            target["manifest_sha256"],
        )
        for isolated in (alternate, neighbor):
            await store.publish_generation(records, **isolated)
        ids = [r["id"] for r in records]

        async def remove(scope, selected):
            await store.delete_generation(
                selected,
                namespace=scope["namespace"],
                generation_id=scope["generation_id"],
                incarnation=scope["incarnation"],
            )

        try:
            await remove(target, ["1"])
            with pytest.raises(ChromaContractError, match="generation_missing"):
                await store.verify_generation(records, **target)
            assert await store.publish_generation(records, **target) == receipt
            changed = [records[0] | {"text": "Changed after preparation"}, *records[1:]]
            with pytest.raises(ChromaContractError, match="generation_integrity"):
                await store.publish_generation(
                    changed, **(target | {"manifest_sha256": projection_manifest_sha256(changed)})
                )
            assert await store.verify_generation(records, **target) == receipt
            await remove(target, ids)
            for isolated in (alternate, neighbor):
                assert (await store.verify_generation(records, **isolated)).record_count == len(records)
            empty = target | {"generation_id": uuid4().hex, "manifest_sha256": projection_manifest_sha256([])}
            assert (await store.publish_generation([], **empty)).record_count == 0
        finally:
            for scope in (target, alternate, neighbor):
                await remove(scope, ids)


async def test_real_concurrent_generation_writers_cannot_replace_the_winning_row(runtime):
    from flycanon.core.projection_manifest import projection_manifest_sha256

    target = dict(namespace=uuid4().hex, generation_id=uuid4().hex, incarnation="epoch-1")
    records = [
        [{"id": "same", "text": value, "embedding": [0.2, 0.8], "metadata": {}}]
        for value in ("first", "second")
    ]
    async with JsonChromaVectorStore(**runtime) as one, JsonChromaVectorStore(**runtime) as two:
        try:
            results = await asyncio.gather(
                *(
                    client.publish_generation(
                        rows, **target, manifest_sha256=projection_manifest_sha256(rows)
                    )
                    for client, rows in zip((one, two), records, strict=True)
                ),
                return_exceptions=True,
            )
            rejected = [i for i, result in enumerate(results) if isinstance(result, ChromaContractError)]
            assert len(rejected) == 1 and results[rejected[0]].code == "generation_integrity"
            winner = 1 - rejected[0]
            assert (
                await one.verify_generation(
                    records[winner], **target, manifest_sha256=projection_manifest_sha256(records[winner])
                )
                == results[winner]
            )
        finally:
            await one.delete_generation(["same"], **target)


async def test_real_generation_rejects_corrupt_vectors_metadata_text_and_extra_rows(runtime):
    from flycanon.core.projection_manifest import projection_manifest_sha256

    record = {"id": "chunk", "text": "Original", "embedding": [0.2, 0.7], "metadata": {"page": 1}}
    async with (
        JsonChromaVectorStore(**runtime) as store,
        httpx.AsyncClient(
            base_url=runtime["endpoint"],
            verify=ssl.create_default_context(cafile=runtime["ca_file"]),
            headers={"Authorization": f"Bearer {runtime['api_key']}"},
            trust_env=False,
        ) as client,
    ):
        path = f"/api/v2/tenants/{runtime['tenant']}/databases/{runtime['database']}/collections/{runtime['collection_id']}"
        for mutation in ("vector", "metadata", "text", "extra"):
            ns, generation = uuid4().hex, uuid4().hex
            target = dict(
                namespace=ns,
                generation_id=generation,
                incarnation="epoch-1",
                manifest_sha256=projection_manifest_sha256([record]),
            )
            await store.publish_generation([record], **target)
            where = {"$and": [{"_namespace": ns}, {"_koinon_generation": generation}]}
            response = await client.post(path + "/get", json={"where": where, "include": ["metadatas"]})
            response.raise_for_status()
            result = response.json()
            physical = result["ids"][0]
            row = {
                "ids": [physical],
                "embeddings": [record["embedding"]],
                "documents": [record["text"]],
                "metadatas": result["metadatas"],
            }
            if mutation == "vector":
                row["embeddings"] = [[0.2, 0.8]]
            elif mutation == "metadata":
                row["metadatas"][0]["page"] = 2
            elif mutation == "text":
                row["documents"] = ["Other"]
            else:
                row["ids"] = [uuid4().hex]
            (await client.post(path + "/upsert", json=row)).raise_for_status()
            try:
                for operation in (store.verify_generation, store.publish_generation):
                    with pytest.raises(ChromaContractError, match="generation_integrity"):
                        await operation([record], **target)
            finally:
                (
                    await client.post(
                        path + "/delete", json={"ids": list({physical, *row["ids"]}), "where": where}
                    )
                ).raise_for_status()


async def test_real_restart_retains_collection_identity_profile_and_scoped_records(runtime, record_property):
    """Run seed, restart the owned server externally, then run verify.

    The fixture descriptor and its expected UUID/digest must stay unchanged
    between invocations. No test code restarts services or imports database files.
    """
    stage = os.environ.get("KOINON_CHROMA_RESTART_STAGE")
    if stage is None:
        pytest.skip("Requires explicit seed/verify stages around an external fixture restart")
    assert stage in {"seed", "verify"}
    async with JsonChromaVectorStore(**runtime) as store:
        if stage == "seed":
            for scope, text, vector in [
                ("restart/a", "Persistent first scope", [1.0, 0.0]),
                ("restart/b", "Persistent second scope", [0.0, 1.0]),
            ]:
                await store.upsert(
                    [
                        VectorDocument(
                            id="restart-shared-id",
                            text=text,
                            embedding=vector,
                            metadata={
                                "source_id": "restart-source",
                                "revision": 7,
                                "weight": 0.5,
                                "published": True,
                            },
                        )
                    ],
                    namespace=scope,
                )
        for scope, expected_text, vector in [
            ("restart/a", "Persistent first scope", [1.0, 0.0]),
            ("restart/b", "Persistent second scope", [0.0, 1.0]),
        ]:
            rows = await store.search(
                vector,
                namespace=scope,
                filters=[
                    SearchFilter(field="source_id", operator="in", value=["restart-source"]),
                ],
            )
            assert [(r.document.id, r.document.text) for r in rows] == [
                ("restart-shared-id", expected_text),
            ]
            assert rows[0].score == pytest.approx(1.0, abs=1e-6)
            assert rows[0].document.metadata["revision"] == 7
            assert rows[0].document.metadata["weight"] == 0.5
            assert rows[0].document.metadata["published"] is True
            stored = rows[0].document
            canonical = json.dumps(
                {"id": stored.id, "text": stored.text, "metadata": stored.metadata},
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode()
            record_property(scope, hashlib.sha256(canonical).hexdigest())


async def test_real_restart_preserves_exact_generation_without_rewriting_it(runtime):
    from flycanon.core.projection_manifest import projection_manifest_sha256

    stage = os.environ.get("KOINON_CHROMA_RESTART_STAGE")
    if stage is None:
        pytest.skip("Requires the fixture restart and restore stages")
    assert stage in {"seed", "verify"}
    records = [
        {"id": str(i), "text": f"Retained {i}", "metadata": {"page": i}, "embedding": [i + 0.1, -0.7]}
        for i in range(2)
    ]
    target = dict(
        namespace="restart/projection",
        generation_id="persistent-generation",
        incarnation="runtime-epoch",
        manifest_sha256=projection_manifest_sha256(records),
    )
    async with JsonChromaVectorStore(**runtime, batch_size=1) as store:
        if stage == "seed":
            await store.publish_generation(records, **target)
        receipt = await store.verify_generation(records, **target)
        assert (receipt.collection_id, receipt.record_count, receipt.manifest_sha256) == (
            runtime["collection_id"],
            len(records),
            target["manifest_sha256"],
        )


async def test_real_backend_unavailable_fails_readiness_and_prevents_data_operations(runtime):
    """Run only while the owned backend has been stopped outside the test process."""
    if os.environ.get("KOINON_CHROMA_EXPECT_UNAVAILABLE") != "1":
        pytest.skip("Requires an explicitly stopped disposable backend")
    store = JsonChromaVectorStore(**runtime)
    try:
        with pytest.raises(ChromaContractError) as failure:
            await store.initialise()
        assert failure.value.code == "http_status"
        with pytest.raises(ChromaContractError) as failure:
            await store.search([1.0, 0.0], namespace="restart/a")
        assert failure.value.code == "not_ready"
    finally:
        await store.close()
