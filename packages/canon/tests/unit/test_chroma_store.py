"""Inert Chroma wire-contract tests; these do not qualify a real server/ingress."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json

import httpx
import pytest
from pyfly.agentic.exceptions import VectorStoreError
from pyfly.agentic.vectorstores import TenantScopedVectorStore
from pyfly.agentic.vectorstores.base import VectorStoreProtocol
from pyfly.agentic.vectorstores.types import SearchFilter, VectorDocument

from flycanon.core.services.retrieval.chroma_store import JsonChromaVectorStore, chroma_profile_sha256

COLLECTION_ID = "5b350812-9338-43b1-8583-816e2db287c1"
# Primitive fixture derived from Chroma 1.5.9 rust/types/src/collection_schema.rs:
# Schema::new_default, reconcile_with_collection_config, and serde annotations.
# Cosine, legacy explicit-vector mode and these HNSW values are provisioning
# choices. This is source-backed normalized JSON, not a captured server response.
HNSW_CONFIG = {
    "ef_construction": 100,
    "max_neighbors": 16,
    "ef_search": 100,
    "num_threads": 1,
    "batch_size": 100,
    "sync_threshold": 1000,
    "resize_factor": 1.2,
}
PROFILE = {
    "configuration_json": {
        "hnsw": {
            "space": "cosine",
            **{k: v for k, v in HNSW_CONFIG.items() if k not in {"num_threads", "batch_size"}},
        },
        "spann": None,
        "embedding_function": {"type": "legacy"},
    },
    "schema": {
        "defaults": {
            "string": {
                "fts_index": {"enabled": False, "config": {}},
                "string_inverted_index": {"enabled": True, "config": {}},
            },
            "int": {"int_inverted_index": {"enabled": True, "config": {}}},
            "float": {"float_inverted_index": {"enabled": True, "config": {}}},
            "bool": {"bool_inverted_index": {"enabled": True, "config": {}}},
            "float_list": {
                "vector_index": {
                    "enabled": False,
                    "config": {
                        "space": "cosine",
                        "embedding_function": {"type": "legacy"},
                        "hnsw": HNSW_CONFIG,
                    },
                }
            },
            "sparse_vector": {
                "sparse_vector_index": {
                    "enabled": False,
                    "config": {"embedding_function": {"type": "unknown"}, "bm25": False},
                },
            },
        },
        "keys": {
            "#document": {
                "string": {
                    "fts_index": {"enabled": True, "config": {}},
                    "string_inverted_index": {"enabled": False, "config": {}},
                },
            },
            "#embedding": {
                "float_list": {
                    "vector_index": {
                        "enabled": True,
                        "config": {
                            "space": "cosine",
                            "embedding_function": {"type": "legacy"},
                            "source_key": "#document",
                            "hnsw": HNSW_CONFIG,
                        },
                    },
                },
            },
        },
    },
}


def projected_hash(profile):
    """Independent serializer for negative tests, deliberately without validation."""
    projection = {
        "profile_version": "koinon.chroma-profile.v1",
        "configuration_json": profile["configuration_json"],
        "schema": {
            "defaults": profile["schema"]["defaults"],
            "keys": {
                "#embedding": profile["schema"]["keys"]["#embedding"],
                "#document": PROFILE["schema"]["keys"]["#document"],
            },
        },
    }
    return hashlib.sha256(
        json.dumps(projection, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


PROFILE_HASH = projected_hash(PROFILE)


def collection():
    return {
        "id": COLLECTION_ID,
        "name": "canon_vectors",
        "tenant": "default_tenant",
        "database": "default_database",
        "dimension": 2,
        "metadata": {"_koinon_profile": "koinon.chroma-record.v1"},
        **copy.deepcopy(PROFILE),
    }


class Wire:
    def __init__(self):
        self.profile = collection()
        self.records = {}
        self.requests = []
        self.reply = None

    def __call__(self, request):
        self.requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=self.profile)
        if self.reply is not None:
            return self.reply
        body = json.loads(request.content)
        if request.url.path.endswith("/upsert"):
            for row in zip(body["ids"], body["documents"], body["metadatas"], strict=True):
                self.records[row[0]] = row
            return httpx.Response(200, json=True)
        if request.url.path.endswith("/delete"):
            deleted = 0
            for key in body["ids"]:
                deleted += self.records.pop(key, None) is not None
            return httpx.Response(200, json={"deleted": deleted})
        where = body["where"]
        scope = (where["$and"][0] if "$and" in where else where)["_namespace"]["$eq"]
        rows = [r for r in self.records.values() if r[2]["_namespace"] == scope][: body["n_results"]]
        return httpx.Response(
            200,
            json={
                "ids": [[r[0] for r in rows]],
                "documents": [[r[1] for r in rows]],
                "metadatas": [[r[2] for r in rows]],
                "distances": [[0.25 for r in rows]],
            },
        )


def store(wire, **kwargs):
    return JsonChromaVectorStore(
        endpoint="https://chroma.internal",
        api_key="fixture-credential",
        tenant="default_tenant",
        database="default_database",
        collection_name="canon_vectors",
        collection_id=COLLECTION_ID,
        dimension=2,
        profile_sha256=PROFILE_HASH,
        transport=httpx.MockTransport(wire),
        **kwargs,
    )


def pin_profile(client, wire):
    client._profile_sha256 = projected_hash(wire.profile)


@pytest.mark.asyncio
async def test_fresh_readiness_survives_inferred_scalar_metadata():
    wire = Wire()
    async with store(wire) as client:
        await client.upsert([VectorDocument(id="d", text="inert", embedding=[1, 0])], namespace="n")
    for key in ("_namespace", "_koinon_logical_id", "source_id"):
        wire.profile["schema"]["keys"][key] = {
            "string": copy.deepcopy(wire.profile["schema"]["defaults"]["string"])
        }
    async with store(wire) as fresh:
        results = await fresh.search([1, 0], namespace="n")
        assert [r.document.id for r in results] == ["d"]


@pytest.mark.asyncio
async def test_pinned_delete_count_accepts_existing_and_missing_records():
    wire = Wire()
    async with store(wire) as client:
        await client.upsert([VectorDocument(id="d", text="inert", embedding=[1, 0])], namespace="n")
        await client.delete(["d", "d"], namespace="n")
        assert await client.search([1, 0], namespace="n") == []
        await client.delete(["missing"], namespace="n")
        assert len(wire.requests) == 5


def test_profile_digest_matches_captured_golden_without_mutating_inputs():
    profile = copy.deepcopy(PROFILE)
    before = copy.deepcopy(profile)
    assert chroma_profile_sha256(profile["configuration_json"], profile["schema"]) == (
        "a911b454d4a122b61625b9fc0086aac321eb6b12a94ba985ea66f28352ee0e9f"
    )
    assert profile == before
    del profile["schema"]["keys"]["#document"]
    assert chroma_profile_sha256(profile["configuration_json"], profile["schema"]) == PROFILE_HASH


def test_profile_key_limit_counts_utf8_bytes():
    profile = copy.deepcopy(PROFILE)
    profile["schema"]["keys"]["😀" * (1024 * 1024 + 1)] = {
        "bool": copy.deepcopy(PROFILE["schema"]["defaults"]["bool"])
    }
    with pytest.raises(VectorStoreError, match="collection_contract"):
        chroma_profile_sha256(profile["configuration_json"], profile["schema"])


@pytest.mark.parametrize("limit", ["container", "aggregate"])
def test_profile_provisioning_enforces_container_and_serialized_bounds(limit):
    profile = copy.deepcopy(PROFILE)
    group = {"bool": copy.deepcopy(PROFILE["schema"]["defaults"]["bool"])}
    if limit == "container":
        profile["schema"]["keys"].update({str(i): group for i in range(65536)})
    else:
        profile["schema"]["keys"].update({str(i) + "x" * (4 * 1024 * 1024 - 1): group for i in range(4)})
    with pytest.raises(VectorStoreError, match="collection_contract"):
        chroma_profile_sha256(profile["configuration_json"], profile["schema"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kinds", [("string",), ("int",), ("float",), ("bool",), ("string", "int", "float", "bool")]
)
async def test_each_scalar_inference_preserves_fresh_readiness(kinds):
    wire = Wire()
    wire.profile["schema"]["keys"]["custom"] = {
        kind: copy.deepcopy(PROFILE["schema"]["defaults"][kind]) for kind in kinds
    }
    async with store(wire) as client:
        assert await client.search([1, 0], namespace="n") == []
    assert chroma_profile_sha256(wire.profile["configuration_json"], wire.profile["schema"]) == PROFILE_HASH


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        "empty_group",
        "missing_index",
        "unknown_type",
        "unknown_key",
        "empty_key",
        "invalid_utf8_key",
        "vector",
        "sparse",
        "function",
        "source",
        "unknown_config",
        "bool_as_integer",
        "reserved_int",
        "reserved_mixed",
        "document_changed",
        "document_unknown",
        "default_vector_enabled",
        "embedding_disabled",
        "missing_default",
    ],
)
async def test_excluded_metadata_is_validated_even_with_matching_projection(change):
    wire = Wire()
    schema = wire.profile["schema"]
    group = {"int": copy.deepcopy(schema["defaults"]["int"])}
    schema["keys"]["custom"] = group
    if change == "empty_group":
        group.clear()
    elif change == "missing_index":
        group["int"].clear()
    elif change == "unknown_type":
        group["other"] = {}
    elif change == "unknown_key":
        schema["keys"]["#other"] = group
    elif change == "empty_key":
        schema["keys"][""] = group
    elif change == "invalid_utf8_key":
        schema["keys"]["\ud800"] = group
    elif change == "vector":
        group["float_list"] = copy.deepcopy(schema["keys"]["#embedding"]["float_list"])
    elif change == "sparse":
        group["sparse_vector"] = copy.deepcopy(schema["defaults"]["sparse_vector"])
    elif change in {"function", "source", "unknown_config"}:
        name = {"function": "embedding_function", "source": "source_key", "unknown_config": "other"}[change]
        group["int"]["int_inverted_index"]["config"][name] = "untrusted"
    elif change == "bool_as_integer":
        group["int"]["int_inverted_index"]["enabled"] = 1
    elif change == "reserved_int":
        schema["keys"]["_namespace"] = group
    elif change == "reserved_mixed":
        schema["keys"]["_koinon_logical_id"] = {
            **group,
            "string": copy.deepcopy(schema["defaults"]["string"]),
        }
    elif change == "document_changed":
        schema["keys"]["#document"]["string"]["fts_index"]["enabled"] = False
    elif change == "document_unknown":
        schema["keys"]["#document"]["string"]["extra"] = {}
    elif change == "default_vector_enabled":
        schema["defaults"]["float_list"]["vector_index"]["enabled"] = True
    elif change == "embedding_disabled":
        schema["keys"]["#embedding"]["float_list"]["vector_index"]["enabled"] = False
    else:
        del schema["defaults"]["float"]
    client = store(wire)
    pin_profile(client, wire)
    if change == "invalid_utf8_key":
        # JSON parser rejects malformed UTF8 independently; exercise the pure
        # provisioning boundary directly without serializing the invalid key.
        with pytest.raises(VectorStoreError, match="collection_contract"):
            chroma_profile_sha256(wire.profile["configuration_json"], schema)
    else:
        with pytest.raises(VectorStoreError, match="collection_contract"):
            await client.initialise()
        assert len(wire.requests) == 1
    await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["default", "vector", "old_digest"])
async def test_profile_drift_and_old_digest_require_explicit_provisioning(change):
    wire = Wire()
    client = store(wire)
    if change == "default":
        wire.profile["schema"]["defaults"]["int"]["int_inverted_index"]["enabled"] = False
    elif change == "vector":
        wire.profile["configuration_json"]["hnsw"]["ef_search"] = 101
    else:
        client._profile_sha256 = hashlib.sha256(
            json.dumps(PROFILE, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
    with pytest.raises(VectorStoreError, match="collection_contract") as rejected:
        await client.initialise()
    assert "verify the collection" in str(rejected.value)
    assert "provisioning" in str(rejected.value)
    with pytest.raises(VectorStoreError, match="not_ready"):
        await client.delete(["d"], namespace="n")
    assert len(wire.requests) == 1
    await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        None,
        True,
        {},
        {"deleted": True},
        {"deleted": 1.0},
        {"deleted": -1},
        {"deleted": 2**32},
        {"deleted": 2},
        {"deleted": 0, "extra": 1},
    ],
)
async def test_delete_rejects_invalid_or_excessive_count(reply):
    wire = Wire()
    async with store(wire) as client:
        wire.reply = (
            httpx.Response(200, json=reply)
            if reply is not None
            else httpx.Response(200, content=b"null", headers={"content-type": "application/json"})
        )
        with pytest.raises(VectorStoreError, match="response_mutation"):
            await client.delete(["d", "d"], namespace="n")
    assert len(wire.requests) == 2


@pytest.mark.asyncio
async def test_delete_reply_is_not_an_upsert_acknowledgement():
    wire = Wire()
    async with store(wire) as client:
        wire.reply = httpx.Response(200, json={"deleted": 0})
        with pytest.raises(VectorStoreError, match="response_mutation"):
            await client.upsert([VectorDocument(id="d", text="inert", embedding=[1, 0])], namespace="n")
    assert len(wire.requests) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("features", ["embedding_link", "disabled_sparse", "both"])
async def test_source_backed_normalized_profile_accepts_explicit_vector_writes(features):
    wire = Wire()
    if features == "embedding_link":
        del wire.profile["schema"]["defaults"]["sparse_vector"]["sparse_vector_index"]["config"]["bm25"]
    if features == "disabled_sparse":
        del wire.profile["schema"]["keys"]["#embedding"]["float_list"]["vector_index"]["config"]["source_key"]
    client = store(wire)
    pin_profile(client, wire)
    async with client:
        await client.upsert([VectorDocument(id="d", text="inert", embedding=[1, 0])], namespace="n")
        results = await client.search([1, 0], namespace="n")
        assert results[0].document.id == "d"
        assert results[0].document.text == "inert"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        "default_source",
        "other_key_source",
        "other_source",
        "known_function",
        "sparse_enabled",
        "sparse_source",
        "sparse_bm25",
        "sparse_numeric_bm25",
        "sparse_known_function",
        "sparse_extra",
    ],
)
async def test_normalized_profile_does_not_authorize_functions_or_other_source_links(change):
    wire = Wire()
    schema = wire.profile["schema"]
    embedding = schema["keys"]["#embedding"]["float_list"]["vector_index"]["config"]
    sparse = schema["defaults"]["sparse_vector"]["sparse_vector_index"]
    if change == "default_source":
        schema["defaults"]["float_list"]["vector_index"]["config"]["source_key"] = "#document"
    elif change == "other_key_source":
        schema["keys"]["other"] = copy.deepcopy(schema["keys"]["#embedding"])
    elif change == "other_source":
        embedding["source_key"] = "other"
    elif change == "known_function":
        embedding["embedding_function"] = {"type": "known", "name": "untrusted", "config": {}}
    elif change == "sparse_enabled":
        sparse["enabled"] = True
    elif change == "sparse_source":
        sparse["config"]["source_key"] = "#document"
    elif change == "sparse_bm25":
        sparse["config"]["bm25"] = True
    elif change == "sparse_numeric_bm25":
        sparse["config"]["bm25"] = 0
    elif change == "sparse_known_function":
        sparse["config"]["embedding_function"] = {"type": "known", "name": "untrusted", "config": {}}
    else:
        sparse["config"]["extra"] = False
    client = store(wire)
    pin_profile(client, wire)
    with pytest.raises(VectorStoreError, match="collection_contract"):
        await client.initialise()
    with pytest.raises(VectorStoreError, match="not_ready"):
        await client.upsert([VectorDocument(id="d", text="private", embedding=[1, 0])], namespace="n")
    assert len(wire.requests) == 1
    assert not wire.records
    await client.close()


@pytest.mark.asyncio
async def test_equal_logical_ids_remain_isolated_on_write_update_delete():
    wire = Wire()
    inner = store(wire)
    assert isinstance(inner, VectorStoreProtocol)
    scoped = TenantScopedVectorStore(inner)
    async with inner:
        for tenant in ("a", "b"):
            await scoped.upsert(
                [VectorDocument(id="same", text=tenant, embedding=[1, 0])], tenant_id=tenant, workspace_id="w"
            )
        assert len(wire.records) == 2
        await scoped.upsert(
            [VectorDocument(id="same", text="updated", embedding=[1, 0])], tenant_id="a", workspace_id="w"
        )
        result = await scoped.search([1, 0], tenant_id="b", workspace_id="w")
        assert result[0].document.id == "same"
        assert result[0].document.text == "b"
        assert result[0].score == 0.75
        assert result[0].document.metadata == {"tenant_id": "b", "workspace_id": "w"}
        await scoped.delete(["same"], tenant_id="a", workspace_id="w")
        assert len(wire.records) == 1
        assert (await scoped.search([1, 0], tenant_id="b", workspace_id="w"))[0].document.text == "b"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "operator,value",
    [("eq", "s"), ("ne", "other"), ("gt", 1), ("lt", 3), ("gte", 2), ("lte", 2), ("in", ["s", "t"])],
)
async def test_every_filter_is_sent_and_enforced(operator, value):
    wire = Wire()
    async with store(wire) as client:
        metadata_value = "s" if operator in {"eq", "ne", "in"} else 2
        await client.upsert(
            [VectorDocument(id="d", text="text", embedding=[1, 0], metadata={"source_id": metadata_value})],
            namespace="n",
        )
        results = await client.search(
            [1, 0], namespace="n", filters=[SearchFilter(field="source_id", operator=operator, value=value)]
        )
        assert len(results) == 1
        assert json.loads(wire.requests[-1].content)["where"]["$and"][1] == {
            "source_id": {"$" + operator: value}
        }
        wire.records[next(iter(wire.records))][2]["source_id"] = (
            "foreign" if isinstance(metadata_value, str) else 99
        )
        if operator == "ne":
            wire.records[next(iter(wire.records))][2]["source_id"] = "other"
        if operator in {"gt", "gte"}:
            wire.records[next(iter(wire.records))][2]["source_id"] = -1
        with pytest.raises(VectorStoreError, match="result_contract"):
            await client.search(
                [1, 0],
                namespace="n",
                filters=[SearchFilter(field="source_id", operator=operator, value=value)],
            )


@pytest.mark.asyncio
async def test_empty_operations_do_not_send_wildcards():
    wire = Wire()
    async with store(wire) as client:
        await client.delete([], namespace="n")
        assert (
            await client.search(
                [1, 0], namespace="n", filters=[SearchFilter(field="source_id", operator="in", value=[])]
            )
            == []
        )
        assert len(wire.requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", ["id", "dimension", "metric", "function", "schema", "marker"])
async def test_collection_contract_fails_closed_and_revokes_readiness(mutation):
    wire = Wire()
    client = store(wire)
    await client.initialise()
    if mutation == "id":
        wire.profile["id"] = "a" * 36
    if mutation == "dimension":
        wire.profile["dimension"] = 3
    if mutation == "metric":
        wire.profile["configuration_json"]["hnsw"]["space"] = "l2"
    if mutation == "function":
        wire.profile["schema"]["defaults"]["float_list"]["vector_index"]["config"]["embedding_function"] = {
            "type": "known",
            "name": "untrusted",
            "config": {},
        }
    if mutation == "schema":
        wire.profile["schema"]["extra"] = True
    if mutation == "marker":
        wire.profile["metadata"]["_koinon_profile"] = "old"
    with pytest.raises(VectorStoreError, match="collection_contract"):
        await client.initialise()
    with pytest.raises(VectorStoreError, match="not_ready"):
        await client.search([1, 0], namespace="n")
    await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field,value",
    [
        ("_namespace", "foreign"),
        ("_koinon_logical_id", "other"),
        ("_koinon_generation", "unpublished"),
        ("_koinon_manifest", "different"),
        ("_koinon_incarnation", "previous"),
    ],
)
async def test_reserved_metadata_rejected_before_io(field, value):
    wire = Wire()
    async with store(wire) as client:
        with pytest.raises(VectorStoreError, match="input"):
            await client.upsert(
                [VectorDocument(id="d", text="x", embedding=[1, 0], metadata={field: value})], namespace="n"
            )
        assert len(wire.requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [[float("nan"), 0], [float("inf"), 0], [1], [True, 0]])
async def test_invalid_query_vectors_fail_before_io(value):
    wire = Wire()
    async with store(wire) as client:
        with pytest.raises(VectorStoreError, match="input"):
            await client.search(value, namespace="n")
        assert len(wire.requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["scope", "logical", "physical", "alignment", "duplicate", "distance"])
async def test_malformed_results_fail_without_partial_payload(change):
    wire = Wire()
    async with store(wire) as client:
        await client.upsert([VectorDocument(id="d", text="private", embedding=[1, 0])], namespace="n")
        row = next(iter(wire.records.values()))
        payload = {"ids": [[row[0]]], "documents": [[row[1]]], "metadatas": [[row[2]]], "distances": [[0.5]]}
        if change == "scope":
            row[2]["_namespace"] = "foreign"
        if change == "logical":
            row[2]["_koinon_logical_id"] = "other"
        if change == "physical":
            payload["ids"] = [["wrong"]]
        if change == "alignment":
            payload["documents"] = [[]]
        if change == "duplicate":
            for values in payload.values():
                values[0] *= 2
        if change == "distance":
            payload["distances"] = [[True]]
        wire.reply = httpx.Response(200, json=payload)
        with pytest.raises(VectorStoreError, match="result_contract"):
            await client.search([1, 0], namespace="n")


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [b'{"id":1,"id":2}', b'{"n":NaN}', b"[" * 17 + b"0" + b"]" * 17])
async def test_json_parser_rejects_duplicate_nonfinite_deep_payloads(body):
    client = store(
        lambda request: httpx.Response(200, content=body, headers={"content-type": "application/json"})
    )
    with pytest.raises(VectorStoreError, match="response"):
        await client.initialise()
    await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [301, 401, 403, 500])
async def test_status_failures_are_redacted_and_never_retried(status):
    wire = Wire()
    async with store(wire) as client:
        wire.reply = httpx.Response(
            status, text="private fixture-credential", headers={"location": "https://attacker.invalid"}
        )
        with pytest.raises(VectorStoreError) as caught:
            await client.delete(["d"], namespace="n")
        assert "private" not in str(caught.value)
        assert "fixture-credential" not in str(caught.value)
        assert len(wire.requests) == 2


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://localhost:8000",
        "https://u:p@host",
        "https://@host",
        "https://:@host",
        "https://host?x=1",
        "https://host/#x",
        "https://host/%2fadmin",
        "https://host/../admin",
    ],
)
def test_unsafe_endpoints_are_rejected(endpoint):
    with pytest.raises(VectorStoreError, match="configuration"):
        JsonChromaVectorStore(
            endpoint=endpoint,
            api_key="fixture",
            tenant="t",
            database="d",
            collection_name="c",
            collection_id=COLLECTION_ID,
            dimension=2,
            profile_sha256=PROFILE_HASH,
        )


@pytest.mark.parametrize("name", ["..", ".", "a/b", "a\\b", "%2F", "%252f", "%2e%2e"])
def test_encoded_or_dot_path_components_are_rejected(name):
    with pytest.raises(VectorStoreError, match="configuration"):
        JsonChromaVectorStore(
            endpoint="https://host",
            api_key="fixture",
            tenant=name,
            database="d",
            collection_name="c",
            collection_id=COLLECTION_ID,
            dimension=2,
            profile_sha256=PROFILE_HASH,
        )


@pytest.mark.asyncio
async def test_partial_batch_failure_is_not_success_and_has_no_retry():
    wire = Wire()

    def fail_second(request):
        if len(wire.requests) == 2:
            wire.reply = httpx.Response(500)
        return wire(request)

    async with store(fail_second, batch_size=1) as client:
        with pytest.raises(VectorStoreError):
            await client.upsert(
                [VectorDocument(id=str(i), text="x", embedding=[1, 0]) for i in range(3)], namespace="n"
            )
        assert len(wire.records) == 1
        assert len(wire.requests) == 3


@pytest.mark.asyncio
async def test_close_and_cancellation_release_transport():
    wire = Wire()
    entered = asyncio.Event()
    released = asyncio.Event()

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            entered.set()
            await asyncio.Future()
            yield b""

        async def aclose(self):
            released.set()

    def handler(request):
        if request.method == "GET":
            return wire(request)
        return httpx.Response(200, stream=Stream(), headers={"content-type": "application/json"})

    client = store(handler)
    await client.initialise()
    task = asyncio.create_task(client.search([1, 0], namespace="n"))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert released.is_set()
    await client.close()
    with pytest.raises(VectorStoreError, match="not_ready"):
        await client.search([1, 0], namespace="n")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "filters",
    [
        [SearchFilter(field="_namespace", operator="eq", value="other")],
        [SearchFilter(field="source_id", operator="in", value=["x"] * 1001)],
        [SearchFilter(field="source_id", operator="in", value=["x", 1])],
        [SearchFilter(field="source_id", operator="gt", value=True)],
        [SearchFilter.model_construct(field="source_id", operator="like", value="x")],
    ],
)
async def test_invalid_filters_rejected_without_io(filters):
    wire = Wire()
    async with store(wire) as client:
        with pytest.raises(VectorStoreError):
            await client.search([1, 0], namespace="n", filters=filters)
        assert len(wire.requests) == 1


@pytest.mark.asyncio
async def test_oversized_record_is_rejected_before_any_partial_write():
    wire = Wire()
    async with store(wire) as client:
        with pytest.raises(VectorStoreError, match="input"):
            await client.upsert(
                [
                    VectorDocument(id="small", text="ok", embedding=[1, 0]),
                    VectorDocument(id="big", text="x" * (4 * 1024 * 1024), embedding=[1, 0]),
                ],
                namespace="n",
            )
        assert not wire.records
        assert len(wire.requests) == 1


@pytest.mark.asyncio
async def test_request_splits_only_at_record_boundaries():
    wire = Wire()
    async with store(wire) as client:
        await client.upsert(
            [VectorDocument(id=str(i), text="x" * (2 * 1024 * 1024), embedding=[1, 0]) for i in range(2)],
            namespace="n",
        )
        assert len(wire.records) == 2
        assert len(wire.requests) == 3
        assert all(len(r.content) <= 4 * 1024 * 1024 for r in wire.requests)


@pytest.mark.asyncio
async def test_identity_response_size_is_bounded():
    raw = b'"' + b"x" * (16 * 1024 * 1024) + b'"'
    client = store(
        lambda request: httpx.Response(
            200,
            content=raw,
            headers={"content-type": "application/json", "content-encoding": "identity"},
        )
    )
    with pytest.raises(VectorStoreError, match="response_size"):
        await client.initialise()
    await client.close()


@pytest.mark.asyncio
async def test_response_arrays_are_bounded():
    client = store(lambda request: httpx.Response(200, json=[0] * 65537))
    with pytest.raises(VectorStoreError, match="response_array"):
        await client.initialise()
    await client.close()


@pytest.mark.asyncio
async def test_transport_failure_is_redacted_and_not_retried():
    calls = []

    def fail(request):
        calls.append(request)
        raise httpx.ReadTimeout("fixture-credential private source")

    client = store(fail)
    with pytest.raises(VectorStoreError, match="transport") as caught:
        await client.initialise()
    assert "fixture-credential" not in str(caught.value)
    assert caught.value.__cause__ is None
    assert len(calls) == 1
    await client.close()


@pytest.mark.asyncio
async def test_no_remote_embedding_on_text_search_or_missing_vector():
    wire = Wire()
    async with store(wire) as client:
        with pytest.raises(VectorStoreError, match="explicit_vector_required"):
            await client.search_text("private", namespace="n")
        with pytest.raises(VectorStoreError, match="input"):
            await client.upsert([VectorDocument(id="d", text="private")], namespace="n")
        assert len(wire.requests) == 1


@pytest.mark.asyncio
async def test_matching_hash_does_not_allow_unknown_function_configuration():
    wire = Wire()
    wire.profile["configuration_json"]["hnsw"]["embedding_function"] = {"type": "known", "name": "untrusted"}
    client = store(wire)
    pin_profile(client, wire)
    with pytest.raises(VectorStoreError, match="collection_contract"):
        await client.initialise()
    await client.close()


@pytest.mark.asyncio
async def test_empty_scalar_metadata_is_preserved():
    wire = Wire()
    async with store(wire) as client:
        await client.upsert(
            [VectorDocument(id="d", text="", embedding=[1, 0], metadata={"source_id": ""})], namespace="n"
        )
        result = await client.search(
            [1, 0], namespace="n", filters=[SearchFilter(field="source_id", operator="eq", value="")]
        )
        assert result[0].document.metadata["source_id"] == ""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "encodings", [["gzip"], ["br"], ["unknown"], ["identity", "identity"], ["identity", "gzip"]]
)
async def test_compressed_stream_is_refused_before_expansion(encodings):
    read = []
    closed = []

    class Compressed(httpx.AsyncByteStream):
        async def __aiter__(self):
            read.append(True)
            yield b"untrusted encoded bytes"

        async def aclose(self):
            closed.append(True)

    client = store(
        lambda request: httpx.Response(
            200,
            stream=Compressed(),
            headers=[
                ("content-type", "application/json"),
                *[("content-encoding", value) for value in encodings],
            ],
        )
    )
    with pytest.raises(VectorStoreError, match="response_encoding"):
        await client.initialise()
    assert not read
    assert closed == [True]
    await client.close()


@pytest.mark.asyncio
async def test_folder_publication_probes_live_projection_after_startup():
    from types import SimpleNamespace

    from flycanon.core.services.retrieval.index_service import IndexService
    from flycanon.core.services.retrieval.projection_ports import BoundSearchProjection

    wire = Wire()
    async with store(wire) as transport:
        context = SimpleNamespace(
            dense_backend=SimpleNamespace(supports_source_publication=True),
            search_projection=BoundSearchProjection(1, "first", transport),
        )
        index = IndexService(context=context)
        assert await index.check_source_publication()
        wire.profile["dimension"] = 8
        with pytest.raises(VectorStoreError, match="collection_contract"):
            await index.check_source_publication()
        wire.profile["dimension"] = 2
        assert await index.check_source_publication()
