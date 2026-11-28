# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bounded explicit-vector Chroma 1.5.9 v2 transport, with no Chroma SDK imports.

Provision a new cosine collection with no embedding/sparse functions, metadata
``_koinon_profile=koinon.chroma-record.v1``, and pin its UUID and profile digest.
Provisioning and runtime share ``chroma_profile_sha256``. Its versioned digest
retains immutable configuration and validates inferred scalar metadata before
omitting it. Old whole-schema hashes require an explicit provisioning update.
A digest is a drift check, never permission for functions.
Wire shapes follow chroma-core/chroma tag 1.5.9: chromadb/types.py Collection.from_json,
api/types.py Schema.serialize_to_json, and api/fastapi.py data operations.
Real server, ingress and projection transition qualification are separate gates.
Only identity response encoding is supported; compressed bodies are refused
before expansion. Provision ingress to preserve this bounded transport profile.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import ssl
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, TypeGuard, cast
from urllib.parse import quote, urlsplit
from uuid import UUID, uuid4

import httpx
from pyfly.agentic.exceptions import VectorStoreError
from pyfly.agentic.vectorstores.types import SearchFilter, SearchResult, VectorDocument

from flycanon.core.projection_manifest import projection_manifest_sha256
from flycanon.core.services.retrieval.projection_ports import (
    MAX_SELECTED_SOURCES,
    ConfirmedProjectionMismatch,
    GenerationHit,
    SuspectProjectionPartition,
)

_RESERVED = {
    "_namespace",
    "_koinon_logical_id",
    "_koinon_generation",
    "_koinon_manifest",
    "_koinon_incarnation",
}
_MAX_REQUEST = 4 * 1024 * 1024
_MAX_RESPONSE = 16 * 1024 * 1024
_MAX_DEPTH = 16
_MAX_ARRAY = 65536
_MAX_GENERATION_BYTES = 64 * 1024 * 1024


_GENERATION_QUERY_GROUP = 1000


class ChromaContractError(VectorStoreError):
    """Safe diagnostic with no remote message, URL, source data, or credential."""

    def __init__(self, code: str, *, retryable: bool = False):
        self.code = code
        self.retryable = retryable or code in {"transport", "generation_missing"}
        self.correlation_id = uuid4().hex
        guidance = (
            ": verify the collection and regenerate its approved versioned profile through provisioning"
            if code == "collection_contract"
            else ""
        )
        super().__init__(f"Chroma {code} ({self.correlation_id}){guidance}")


class _SuspectPartition(ChromaContractError, SuspectProjectionPartition):
    def __init__(self, error: ChromaContractError, generations: list[str]):
        super().__init__(error.code)
        self.generations = tuple(generations)


class _ConfirmedMismatch(ChromaContractError, ConfirmedProjectionMismatch):
    pass


class UnsupportedChromaFilterError(ChromaContractError):
    def __init__(self):
        super().__init__("unsupported_filter")


def _require(condition: bool, code: str = "input") -> None:
    if not condition:
        raise ChromaContractError(code)


def _text(value: Any) -> TypeGuard[str]:
    if not isinstance(value, str) or not value or len(value) > _MAX_REQUEST:
        return False
    try:
        value.encode("utf-8")
    except UnicodeError:
        return False
    return True


def _number(value: Any) -> bool:
    return type(value) in (int, float) and abs(value) <= 3.4028234663852886e38 and math.isfinite(value)


def _scalar(value: Any) -> bool:
    return type(value) is bool or _number(value) or _text(value) or type(value) is str and value == ""


def _json_bytes(value: Any, *, sorted_keys: bool = False) -> bytes:
    try:
        return json.dumps(
            value, ensure_ascii=False, separators=(",", ":"), sort_keys=sorted_keys, allow_nan=False
        ).encode("utf-8")
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ChromaContractError("input") from None


def _physical_id(namespace: str, logical_id: str) -> str:
    return hashlib.sha256(_json_bytes(["koinon.chroma-record.v1", namespace, logical_id])).hexdigest()


def _generation_id(namespace: str, generation_id: str, logical_id: str) -> str:
    return hashlib.sha256(
        _json_bytes(["koinon.chroma-generation.v1", namespace, generation_id, logical_id])
    ).hexdigest()


def _generation_scope(namespace: str, generation_id: str, incarnation: str) -> list[dict]:
    _require(all(_text(value) and len(value) <= 1024 for value in (namespace, generation_id, incarnation)))
    return [{"_namespace": {"$eq": namespace}}, {"_koinon_generation": {"$eq": generation_id}}]


@dataclass(frozen=True)
class VerifiedChromaGeneration:
    namespace: str
    generation_id: str
    incarnation: str
    collection_id: str
    manifest_sha256: str
    record_count: int

    def metadata(self, logical_id: str) -> dict:
        return {
            "_namespace": self.namespace,
            "_koinon_logical_id": logical_id,
            "_koinon_generation": self.generation_id,
            "_koinon_manifest": self.manifest_sha256,
            "_koinon_incarnation": self.incarnation,
        }


def _manifest(records: Sequence[dict], error: str) -> str:
    try:
        return projection_manifest_sha256(records)
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise ChromaContractError(error) from None


def _generation_batches(
    records: dict[str, dict], target: VerifiedChromaGeneration, batch_size: int
) -> Iterator[dict]:
    columns = ("ids", "documents", "metadatas", "embeddings")
    batch: dict[str, list] = {key: [] for key in columns}
    size = len(_json_bytes(batch))
    for physical, record in records.items():
        values = (
            physical,
            record["text"],
            record["metadata"] | target.metadata(record["id"]),
            record["embedding"],
        )
        row_size = sum(len(_json_bytes(value)) for value in values)
        if batch["ids"] and (
            len(batch["ids"]) == batch_size or size + row_size + len(columns) > _MAX_REQUEST
        ):
            yield batch
            batch = {key: [] for key in columns}
            size = len(_json_bytes(batch))
        size += row_size + (len(columns) if batch["ids"] else 0)
        _require(size <= _MAX_REQUEST, "generation_budget")
        for key, value in zip(columns, values, strict=True):
            batch[key].append(value)
    if batch["ids"]:
        yield batch


def _hnsw(value: Any, *, collection: bool = False) -> None:
    """Allow only the numeric HNSW knobs in the pinned wire schema."""
    code = "collection_contract"
    integers = {
        "ef_construction",
        "max_neighbors",
        "ef_search",
        "num_threads",
        "batch_size",
        "sync_threshold",
    }
    allowed = integers | {"resize_factor"} | ({"space"} if collection else set())
    _require(isinstance(value, dict) and set(value) <= allowed, code)
    for key, setting in value.items():
        if key == "space":
            _require(setting == "cosine", code)
        elif key in integers:
            _require(type(setting) is int and 0 < setting <= 2**31 - 1, code)
        else:
            _require(_number(setting) and setting > 0, code)


def _profile_primitives(value: object) -> None:
    """Bound primitive input before serialization, including provisioning calls."""
    pending: list[tuple[Any, int]] = [(value, 0)]
    size = 0
    while pending:
        item, depth = pending.pop()
        kind = type(item)
        if kind in (dict, list):
            _require(depth < _MAX_DEPTH and len(item) <= _MAX_ARRAY, "collection_contract")
            size += 2 + max(0, len(item) - 1)
            if kind is dict:
                for key, child in item.items():
                    _require(
                        type(key) is str and _text(key) and len(key.encode("utf-8")) <= _MAX_REQUEST,
                        "collection_contract",
                    )
                    size += len(_json_bytes(key)) + 1
                    _require(size <= _MAX_RESPONSE, "collection_contract")
                    pending.append((child, depth + 1))
            else:
                pending.extend((child, depth + 1) for child in item)
        else:
            _require(kind in (str, int, float, bool, type(None)), "collection_contract")
            if kind is float:
                _require(math.isfinite(item), "collection_contract")
            if kind is str:
                _require(len(item) <= _MAX_RESPONSE, "collection_contract")
            try:
                size += len(_json_bytes(item))
            except ChromaContractError:
                raise ChromaContractError("collection_contract") from None
        _require(size <= _MAX_RESPONSE, "collection_contract")


def chroma_profile_sha256(configuration_json: object, schema: object) -> str:
    """Validate inert configuration and hash its stable, versioned security profile.

    This pure helper is shared with explicit provisioning. Every omitted dynamic
    scalar entry is validated first; matching a digest never authorizes unknown
    schema content. Collection identity must be checked separately by the caller.
    """
    code = "collection_contract"
    _profile_primitives({"configuration_json": configuration_json, "schema": schema})
    _require(type(configuration_json) is dict and type(schema) is dict, code)
    config = cast(dict[str, Any], configuration_json)
    schema = cast(dict[str, Any], schema)
    _require(set(config) <= {"hnsw", "spann", "embedding_function"}, code)
    _require(
        isinstance(config.get("hnsw"), dict)
        and config["hnsw"].get("space") == "cosine"
        and config.get("spann") is None
        and config.get("embedding_function") in (None, {"type": "legacy"}),
        code,
    )
    _hnsw(config["hnsw"], collection=True)
    _require(
        set(schema) == {"defaults", "keys"}
        and isinstance(schema["defaults"], dict)
        and isinstance(schema["keys"], dict),
        code,
    )
    value_types = {
        "string": {"fts_index", "string_inverted_index"},
        "int": {"int_inverted_index"},
        "float": {"float_inverted_index"},
        "bool": {"bool_inverted_index"},
        "float_list": {"vector_index"},
        "sparse_vector": {"sparse_vector_index"},
    }
    defaults, keys = schema["defaults"], schema["keys"]
    _require(set(defaults) == set(value_types) and "#embedding" in keys, code)
    document = {
        "string": {
            "fts_index": {"enabled": True, "config": {}},
            "string_inverted_index": {"enabled": False, "config": {}},
        }
    }
    for key, group in [(None, defaults), *keys.items()]:
        _require(isinstance(group, dict) and bool(group) and set(group) <= set(value_types), code)
        if key == "#embedding":
            _require(set(group) == {"float_list"}, code)
        elif key == "#document":
            _require(_json_bytes(group, sorted_keys=True) == _json_bytes(document, sorted_keys=True), code)
        elif key is not None:
            _require(not key.startswith("#") and set(group) <= {"string", "int", "float", "bool"}, code)
            _require(key not in _RESERVED or set(group) == {"string"}, code)
        for kind, indexes in group.items():
            _require(isinstance(indexes, dict) and set(indexes) == value_types[kind], code)
            if key is not None and not key.startswith("#"):
                _require(
                    _json_bytes(indexes, sorted_keys=True) == _json_bytes(defaults[kind], sorted_keys=True),
                    code,
                )
            for index, details in indexes.items():
                _require(
                    isinstance(details, dict)
                    and set(details) == {"enabled", "config"}
                    and type(details["enabled"]) is bool
                    and isinstance(details["config"], dict),
                    code,
                )
                item = details["config"]
                if index == "vector_index":
                    _require(
                        details["enabled"] is (key == "#embedding")
                        and set(item) <= {"space", "embedding_function", "hnsw", "spann", "source_key"}
                        and item.get("embedding_function") in (None, {"type": "legacy"})
                        and (
                            item.get("source_key") is None
                            or key == "#embedding"
                            and item["source_key"] == "#document"
                        )
                        and item.get("spann") is None
                        and item.get("space") == "cosine",
                        code,
                    )
                    if item.get("hnsw") is not None:
                        _hnsw(item["hnsw"])
                elif index == "sparse_vector_index":
                    _require(
                        not details["enabled"]
                        and set(item) <= {"embedding_function", "bm25"}
                        and (
                            "embedding_function" not in item
                            or item["embedding_function"] == {"type": "unknown"}
                        )
                        and ("bm25" not in item or item["bm25"] is False),
                        code,
                    )
                else:
                    _require(item == {}, code)
    projection = {
        "profile_version": "koinon.chroma-profile.v1",
        "configuration_json": config,
        "schema": {"defaults": defaults, "keys": {"#embedding": keys["#embedding"], "#document": document}},
    }
    return hashlib.sha256(_json_bytes(projection, sorted_keys=True)).hexdigest()


def _component(value: str) -> str:
    _require(
        _text(value)
        and value not in {".", ".."}
        and len(value) <= 512
        and not any(c in value for c in "/\\%?#")
        and all(ord(c) >= 32 and ord(c) != 127 for c in value),
        "configuration",
    )
    return quote(value, safe="")


def _decode(raw: bytes) -> Any:
    # Scan nesting before the recursive JSON decoder allocates nested containers.
    depth, quoted, escaped = 0, False, False
    for char in raw:
        if quoted:
            if escaped:
                escaped = False
            elif char == 92:
                escaped = True
            elif char == 34:
                quoted = False
        elif char == 34:
            quoted = True
        elif char in (91, 123):
            depth += 1
            _require(depth <= _MAX_DEPTH, "response_depth")
        elif char in (93, 125):
            depth -= 1

    def pairs(items):
        result = {}
        for key, value in items:
            _require(key not in result, "response_duplicate_key")
            result[key] = value
        return result

    def constant(_):
        raise ChromaContractError("response_nonfinite")

    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, UnicodeError, RecursionError):
        raise ChromaContractError("response_json") from None
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, (dict, list)):
            _require(len(item) <= _MAX_ARRAY, "response_array")
            pending.extend(item.values() if isinstance(item, dict) else item)
        elif type(item) is float:
            _require(math.isfinite(item), "response_nonfinite")
        elif isinstance(item, str):
            try:
                item.encode("utf-8")
            except UnicodeError:
                raise ChromaContractError("response_unicode") from None
    return value


class JsonChromaVectorStore:
    """Own one authenticated TLS client and a preprovisioned immutable collection.

    No retries are performed. Multi-batch writes can partially complete on failure;
    caller ordering and source-version fences remain mandatory on any later replay.
    ``transport`` is an HTTPX transport seam, not an HTTP/TLS production bypass.
    """

    def __init__(
        self,
        *,
        endpoint: str,
        api_key: str,
        tenant: str,
        database: str,
        collection_name: str,
        collection_id: str,
        dimension: int,
        profile_sha256: str,
        ca_file: str | None = None,
        client_cert: str | None = None,
        client_key: str | None = None,
        batch_size: int = 256,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        try:
            parsed = urlsplit(endpoint)
            _require(
                parsed.scheme == "https"
                and bool(parsed.hostname)
                and parsed.path in {"", "/"}
                and parsed.username is None
                and parsed.password is None
                and not parsed.query
                and not parsed.fragment
                and not any(c in endpoint for c in "\\%?#")
                and all(32 < ord(c) < 127 for c in endpoint),
                "configuration",
            )
            _require(parsed.port is None or 1 <= parsed.port <= 65535, "configuration")
            _require(str(UUID(collection_id)) == collection_id, "configuration")
            _require(type(dimension) is int and 1 <= dimension <= _MAX_ARRAY, "configuration")
            _require(type(batch_size) is int and 1 <= batch_size <= 256, "configuration")
            _require(bool(re.fullmatch(r"[0-9a-f]{64}", profile_sha256)), "configuration")
            _require(_text(api_key) and all(32 < ord(c) < 127 for c in api_key), "configuration")
            _require(bool(client_cert) == bool(client_key), "configuration")
            path = f"/api/v2/tenants/{_component(tenant)}/databases/{_component(database)}/collections/"
            self._lookup = endpoint.rstrip("/") + path + _component(collection_name)
            self._data = endpoint.rstrip("/") + path + collection_id
            context = ssl.create_default_context(cafile=ca_file)
            if client_cert:
                context.load_cert_chain(client_cert, client_key)
        except ChromaContractError:
            raise
        except (ValueError, TypeError, OSError):
            raise ChromaContractError("configuration") from None
        self._client = httpx.AsyncClient(
            verify=context,
            trust_env=False,
            follow_redirects=False,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
                "Accept-Encoding": "identity",
            },
            timeout=httpx.Timeout(10, connect=5, pool=5),
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
            transport=transport,
        )
        self._identity = (collection_id, collection_name, tenant, database)
        self._dimension = dimension
        self._profile_sha256 = profile_sha256
        self._batch_size = batch_size
        self._ready = False
        self._closed = False

    @asynccontextmanager
    async def _operation(self) -> AsyncIterator[None]:
        _require(self._ready and not self._closed, "not_ready")
        try:
            async with asyncio.timeout(30):
                yield
        except (TimeoutError, httpx.HTTPError):
            raise ChromaContractError("transport") from None

    async def _request(self, method: str, url: str, body: bytes | None = None) -> Any:
        async with self._client.stream(
            method,
            url,
            content=body,
            headers={"Content-Type": "application/json"} if body is not None else None,
        ) as response:
            if not 200 <= response.status_code < 300:
                raise ChromaContractError(
                    "http_status", retryable=response.status_code in {408, 429} or response.status_code >= 500
                )
            # Refuse compression before HTTPX can allocate an expanded chunk.
            _require(response.headers.get("content-encoding", "identity") == "identity", "response_encoding")
            _require(
                response.headers.get("content-type", "").split(";")[0].strip() == "application/json",
                "response_content_type",
            )
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                _require(len(raw) + len(chunk) <= _MAX_RESPONSE, "response_size")
                raw.extend(chunk)
            return _decode(bytes(raw))

    def _profile(self, value: Any) -> None:
        code = "collection_contract"
        _require(isinstance(value, dict), code)
        _require(tuple(value.get(k) for k in ("id", "name", "tenant", "database")) == self._identity, code)
        _require(type(value.get("dimension")) is int and value["dimension"] == self._dimension, code)
        _require(
            isinstance(value.get("metadata"), dict)
            and value["metadata"].get("_koinon_profile") == "koinon.chroma-record.v1",
            code,
        )
        _require(
            chroma_profile_sha256(value.get("configuration_json"), value.get("schema"))
            == self._profile_sha256,
            code,
        )

    async def check_collection(self) -> None:
        """Read the pinned collection profile without changing the shared client lifecycle."""
        _require(not self._closed, "not_ready")
        try:
            async with asyncio.timeout(30):
                self._profile(await self._request("GET", self._lookup))
        except (TimeoutError, httpx.HTTPError):
            raise ChromaContractError("transport") from None

    async def initialise(self) -> None:
        self._ready = False
        await self.check_collection()
        self._ready = True

    async def close(self) -> None:
        self._ready = False
        self._closed = True
        await self._client.aclose()

    async def __aenter__(self) -> JsonChromaVectorStore:
        try:
            await self.initialise()
        except BaseException:
            await self.close()
            raise
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.close()

    def _vector(self, value: Any) -> None:
        _require(type(value) is list and len(value) == self._dimension and all(_number(v) for v in value))

    def _filters(self, namespace: str, filters: list[SearchFilter] | None) -> tuple[dict, bool]:
        _require(_text(namespace))
        predicates: list[dict[str, Any]] = [{"_namespace": {"$eq": namespace}}]
        empty = False
        _require(filters is None or type(filters) is list and len(filters) <= 1000)
        for item in filters or []:
            _require(_text(item.field) and item.field not in _RESERVED and not item.field.startswith("$"))
            op, value = item.operator, item.value
            if op not in {"eq", "ne", "gt", "lt", "gte", "lte", "in"}:
                raise UnsupportedChromaFilterError()
            if op == "in":
                _require(type(value) is list and len(value) <= 1000 and all(_scalar(v) for v in value))
                _require(not value or all(type(v) is type(value[0]) for v in value))
                empty |= not value
            else:
                _require(_number(value) if op in {"gt", "lt", "gte", "lte"} else _scalar(value))
            predicates.append({item.field: {"$" + op: value}})
        # Chroma requires at least two operands for $and.
        return (predicates[0] if len(predicates) == 1 else {"$and": predicates}), empty

    @staticmethod
    def _matches(metadata: dict, filters: list[SearchFilter] | None) -> bool:
        for item in filters or []:
            if item.field not in metadata:
                return False
            actual, expected, op = metadata[item.field], item.value, item.operator
            if op == "in":
                if not any(type(actual) is type(v) and actual == v for v in expected):
                    return False
                continue
            if type(actual) is not type(expected) and not (_number(actual) and _number(expected)):
                return False
            if op == "eq" and actual != expected:
                return False
            if op == "ne" and actual == expected:
                return False
            if op == "gt" and not actual > expected:
                return False
            if op == "lt" and not actual < expected:
                return False
            if op == "gte" and not actual >= expected:
                return False
            if op == "lte" and not actual <= expected:
                return False
        return True

    async def upsert(self, documents: list[VectorDocument], namespace: str = "default") -> None:
        async with self._operation():
            _require(_text(namespace) and type(documents) is list)
            # Validate all input before any write; only hold a bounded encoded batch.
            seen = set()
            for doc in documents:
                _require(
                    _text(doc.id)
                    and doc.id not in seen
                    and isinstance(doc.text, str)
                    and not _RESERVED.intersection(doc.metadata)
                    and all(_text(k) and _scalar(v) for k, v in doc.metadata.items())
                )
                self._vector(doc.embedding)
                seen.add(doc.id)
                _require(len(_json_bytes(self._batch([doc], namespace))) <= _MAX_REQUEST)
            batch = []
            for doc in documents:
                candidate = batch + [doc]
                if batch and (
                    len(candidate) > self._batch_size
                    or len(_json_bytes(self._batch(candidate, namespace))) > _MAX_REQUEST
                ):
                    await self._mutate("upsert", self._batch(batch, namespace))
                    batch = []
                batch.append(doc)
            if batch:
                await self._mutate("upsert", self._batch(batch, namespace))

    @staticmethod
    def _batch(documents: list[VectorDocument], namespace: str) -> dict:
        return {
            "ids": [_physical_id(namespace, d.id) for d in documents],
            "embeddings": [d.embedding for d in documents],
            "documents": [d.text for d in documents],
            "metadatas": [
                {**d.metadata, "_namespace": namespace, "_koinon_logical_id": d.id} for d in documents
            ],
        }

    async def _mutate(self, operation: str, payload: dict) -> None:
        body = _json_bytes(payload)
        _require(len(body) <= _MAX_REQUEST)
        result = await self._request("POST", self._data + "/" + operation, body)
        if operation == "delete":
            _require(
                isinstance(result, dict)
                and set(result) == {"deleted"}
                and type(result["deleted"]) is int
                and 0 <= result["deleted"] <= min(2**32 - 1, len(set(payload["ids"]))),
                "response_mutation",
            )
        else:
            _require(result is None or result is True or result == {}, "response_mutation")

    async def _get(self, selection: dict, include: list[str]) -> dict:
        body = _json_bytes({**selection, "include": include})
        _require(len(body) <= _MAX_REQUEST, "generation_budget")
        response = await self._request("POST", self._data + "/get", body)
        _require(type(response) is dict and type(response.get("ids")) is list, "generation_integrity")
        return response

    async def _inspect_generation(
        self, expected: dict[str, dict], target: VerifiedChromaGeneration, where: dict
    ) -> set[str]:
        # Enumerating the whole namespace + generation catches surplus rows even when
        # their manifest or incarnation metadata is corrupt. Do not filter on either.
        members: set[str] = set()
        while True:
            limit = min(self._batch_size, len(expected) + 1 - len(members))
            page = await self._get({"where": where, "limit": limit, "offset": len(members)}, [])
            ids = page["ids"]
            _require(len(ids) <= limit, "generation_integrity")
            for physical in ids:
                _require(_text(physical) and physical not in members, "generation_integrity")
                if physical not in expected:
                    raise _ConfirmedMismatch("generation_integrity")
                members.add(physical)
            if len(ids) < limit:
                break

        existing = {physical: record for physical, record in expected.items() if physical in members}
        decoded = {}
        decoded_bytes = 0
        for batch in _generation_batches(existing, target, self._batch_size):
            wanted = set(batch["ids"])
            columns = ["documents", "metadatas", "embeddings"]
            result = await self._get({"ids": batch["ids"], "where": where}, columns)
            ids = result["ids"]
            _require(
                len(ids) == len(wanted)
                and all(type(key) is str for key in ids)
                and set(ids) == wanted
                and all(type(result.get(c)) is list and len(result[c]) == len(ids) for c in columns),
                "generation_integrity",
            )
            for physical, text, meta, embedding in zip(ids, *(result[c] for c in columns), strict=True):
                logical = expected[physical]["id"]
                _require(type(meta) is dict, "generation_integrity")
                if any(meta.get(k) != v for k, v in target.metadata(logical).items()):
                    raise _ConfirmedMismatch("generation_integrity")
                row = {
                    "id": meta["_koinon_logical_id"],
                    "text": text,
                    "embedding": embedding,
                    "metadata": {k: v for k, v in meta.items() if k not in _RESERVED},
                }
                decoded_bytes += len(_json_bytes(row))
                # Chroma may spell float32 coordinates with more decimal digits than the input.
                _require(decoded_bytes <= 4 * _MAX_GENERATION_BYTES, "generation_budget")
                decoded[physical] = row

        actual_digest = _manifest([decoded[physical] for physical in existing], "generation_integrity")
        expected_digest = (
            target.manifest_sha256
            if len(existing) == len(expected)
            else _manifest(list(existing.values()), "input")
        )
        if actual_digest != expected_digest:
            raise _ConfirmedMismatch("generation_integrity")
        return expected.keys() - members

    async def _generation(
        self,
        records: Sequence[dict],
        namespace: str,
        generation_id: str,
        manifest_sha256: str,
        incarnation: str,
        *,
        publish: bool,
    ) -> VerifiedChromaGeneration:
        async with self._operation():
            where = {"$and": _generation_scope(namespace, generation_id, incarnation)}
            _require(type(records) in (tuple, list) and len(records) <= _MAX_ARRAY, "generation_budget")
            _require(
                type(manifest_sha256) is str and re.fullmatch("[0-9a-f]{64}", manifest_sha256) is not None
            )
            target = VerifiedChromaGeneration(
                namespace, generation_id, incarnation, self._identity[0], manifest_sha256, len(records)
            )
            # Freeze the prepared input before the first await. Bound retained input
            # and validate every individual row before making any remote mutation.
            expected = {}
            total_bytes = 0
            for supplied in records:
                _require(
                    type(supplied) is dict and supplied.keys() == {"id", "text", "embedding", "metadata"}
                )
                logical, text, metadata, embedding = (
                    supplied["id"],
                    supplied["text"],
                    supplied["metadata"],
                    supplied["embedding"],
                )
                _require(_text(logical) and type(text) is str and type(metadata) is dict)
                _require(type(embedding) in (tuple, list) and len(embedding) == self._dimension)
                _require(len(metadata) <= _MAX_ARRAY and len(text) <= _MAX_REQUEST, "generation_budget")
                # Validate before JSON encoding can convert non-string metadata keys.
                _require(
                    all(type(k) is str and type(v) in (str, float, int, bool) for k, v in metadata.items())
                )
                metadata = cast(dict[str, Any], metadata)
                field_chars = len(text) + sum(
                    len(k) + (len(v) if type(v) is str else 0) for k, v in metadata.items()
                )
                _require(field_chars <= _MAX_REQUEST, "generation_budget")
                record = {
                    "id": logical,
                    "text": text,
                    "metadata": metadata.copy(),
                    "embedding": list(embedding),
                }
                self._vector(record["embedding"])
                size = len(_json_bytes(record))
                total_bytes += size
                _require(size <= _MAX_REQUEST and total_bytes <= _MAX_GENERATION_BYTES, "generation_budget")
                physical = _generation_id(namespace, generation_id, logical)
                _require(physical not in expected)
                expected[physical] = record
            _require(_manifest(list(expected.values()), "input") == manifest_sha256, "generation_integrity")
            missing = await self._inspect_generation(expected, target, where)
            if missing and publish:
                absent = {key: record for key, record in expected.items() if key in missing}
                # Materialize a bounded plan so an oversized row late in the input
                # cannot leave a partial remote write after a permanent input failure.
                batches = list(_generation_batches(absent, target, self._batch_size))
                for batch in batches:
                    # Unlike upsert, add cannot replace a row between inspection and insertion.
                    await self._mutate("add", batch)
                missing = await self._inspect_generation(expected, target, where)
            if missing:
                raise _ConfirmedMismatch("generation_integrity" if publish else "generation_missing")
            return target

    async def publish_generation(
        self,
        records: Sequence[dict],
        *,
        namespace: str,
        generation_id: str,
        manifest_sha256: str,
        incarnation: str,
    ) -> VerifiedChromaGeneration:
        """Insert missing rows and verify the complete scoped generation against its prepared manifest."""
        return await self._generation(
            records, namespace, generation_id, manifest_sha256, incarnation, publish=True
        )

    async def verify_generation(
        self,
        records: Sequence[dict],
        *,
        namespace: str,
        generation_id: str,
        manifest_sha256: str,
        incarnation: str,
    ) -> VerifiedChromaGeneration:
        """Read-only verification against the same exact payload required for replay."""
        return await self._generation(
            records, namespace, generation_id, manifest_sha256, incarnation, publish=False
        )

    async def delete_generation(
        self, ids: Sequence[str], *, namespace: str, generation_id: str, incarnation: str
    ) -> None:
        """Delete the explicitly retired logical IDs under the caller's fenced GC claim."""
        async with self._operation():
            scope = _generation_scope(namespace, generation_id, incarnation)
            _require(type(ids) in (tuple, list) and len(ids) <= _MAX_ARRAY and all(_text(i) for i in ids))
            where = {"$and": [*scope, {"_koinon_incarnation": {"$eq": incarnation}}]}
            for offset in range(0, len(ids), self._batch_size):
                physical = [
                    _generation_id(namespace, generation_id, i)
                    for i in ids[offset : offset + self._batch_size]
                ]
                await self._mutate("delete", {"ids": physical, "where": where})

    async def search_generations(
        self,
        query_embedding: list[float],
        *,
        namespace: str,
        incarnation: str,
        generations: dict[str, tuple[str, int]],
        top_k: int,
    ) -> list[GenerationHit]:
        """Rank current generations in bounded partitions under one transport deadline."""
        async with self._operation():
            self._vector(query_embedding)
            _require(type(top_k) is int and 1 <= top_k <= 1000)
            _require(_text(namespace) and _text(incarnation) and len(generations) <= MAX_SELECTED_SOURCES)
            for generation, (manifest, count) in generations.items():
                _require(
                    _text(generation)
                    and len(generation) <= 1024
                    and bool(re.fullmatch(r"[0-9a-f]{64}", manifest))
                    and type(count) is int
                    and count >= 0
                )
            identifiers = sorted(key for key, (_, count) in generations.items() if count)
            ranked = {}
            for start in range(0, len(identifiers), _GENERATION_QUERY_GROUP):
                group = identifiers[start : start + _GENERATION_QUERY_GROUP]
                selected = {key: generations[key] for key in group}
                where = {
                    "$and": [
                        {"_namespace": {"$eq": namespace}},
                        {"_koinon_incarnation": {"$eq": incarnation}},
                        {"_koinon_generation": {"$in": group}},
                    ]
                }
                body = _json_bytes(
                    {
                        "query_embeddings": [query_embedding],
                        "n_results": top_k,
                        "where": where,
                        "include": ["metadatas", "distances"],
                    }
                )
                _require(len(body) <= _MAX_REQUEST, "generation_budget")
                payload = await self._request("POST", self._data + "/query", body)
                try:
                    hits = self._generation_results(payload, namespace, incarnation, selected, top_k)
                except ChromaContractError as error:
                    raise _SuspectPartition(error, group) from error
                for hit in hits:
                    if hit.chunk_id in ranked:
                        raise _SuspectPartition(
                            ChromaContractError("generation_integrity"),
                            [ranked[hit.chunk_id].generation_id, hit.generation_id],
                        )
                    ranked[hit.chunk_id] = hit
            return sorted(ranked.values(), key=lambda hit: (-hit.score, hit.chunk_id))[:top_k]

    @staticmethod
    def _generation_results(payload, namespace, incarnation, selected, top_k) -> list[GenerationHit]:
        code = "generation_integrity"
        _require(isinstance(payload, dict), code)
        columns = []
        for key in ("ids", "metadatas", "distances"):
            value = payload.get(key)
            _require(type(value) is list and len(value) == 1 and type(value[0]) is list, code)
            columns.append(value[0])
        expected = min(top_k, sum(count for _, count in selected.values()))
        _require(all(len(column) == expected for column in columns), "generation_missing")
        hits = []
        for physical, meta, distance in zip(*columns, strict=True):
            _require(isinstance(meta, dict) and _number(distance), code)
            logical, gen = meta.get("_koinon_logical_id"), meta.get("_koinon_generation")
            if not _text(logical) or not _text(gen):
                raise ChromaContractError(code)
            _require(
                gen in selected
                and meta.get("_namespace") == namespace
                and meta.get("_koinon_incarnation") == incarnation
                and meta.get("_koinon_manifest") == selected[gen][0]
                and physical == _generation_id(namespace, gen, logical),
                code,
            )
            hits.append(GenerationHit(logical, gen, 1.0 - distance))
        return hits

    async def search(
        self,
        query_embedding: list[float],
        top_k: int = 5,
        namespace: str = "default",
        filters: list[SearchFilter] | None = None,
    ) -> list[SearchResult]:
        async with self._operation():
            self._vector(query_embedding)
            _require(type(top_k) is int and 1 <= top_k <= 1000)
            where, empty = self._filters(namespace, filters)
            if empty:
                return []
            body = _json_bytes(
                {
                    "query_embeddings": [query_embedding],
                    "n_results": top_k,
                    "where": where,
                    "include": ["documents", "metadatas", "distances"],
                }
            )
            _require(len(body) <= _MAX_REQUEST)
            payload = await self._request("POST", self._data + "/query", body)
            return self._results(payload, top_k, namespace, filters)

    def _results(
        self, payload: Any, top_k: int, namespace: str, filters: list[SearchFilter] | None
    ) -> list[SearchResult]:
        code = "result_contract"
        _require(isinstance(payload, dict), code)
        columns = []
        for key in ("ids", "documents", "metadatas", "distances"):
            value = payload.get(key)
            _require(type(value) is list and len(value) == 1 and type(value[0]) is list, code)
            columns.append(value[0])
        _require(len(columns[0]) <= top_k and all(len(c) == len(columns[0]) for c in columns), code)
        seen, validated = set(), []
        for physical, text, metadata, distance in zip(*columns, strict=True):
            _require(
                _text(physical)
                and physical not in seen
                and isinstance(text, str)
                and isinstance(metadata, dict)
                and all(_text(k) and _scalar(v) for k, v in metadata.items())
                and _number(distance),
                code,
            )
            logical = metadata.get("_koinon_logical_id")
            _require(
                metadata.get("_namespace") == namespace
                and _text(logical)
                and physical == _physical_id(namespace, logical)
                and self._matches(metadata, filters),
                code,
            )
            seen.add(physical)
            validated.append(
                (logical, text, {k: v for k, v in metadata.items() if k not in _RESERVED}, distance)
            )
        return [
            SearchResult(
                document=VectorDocument(id=logical, text=text, metadata=metadata, namespace=namespace),
                score=1 - distance,
            )
            for logical, text, metadata, distance in validated
        ]

    async def search_text(
        self,
        query: str,
        top_k: int = 5,
        namespace: str = "default",
        filters: list[SearchFilter] | None = None,
    ) -> list[SearchResult]:
        raise ChromaContractError("explicit_vector_required")

    async def delete(self, ids: list[str], namespace: str = "default") -> None:
        async with self._operation():
            _require(_text(namespace) and type(ids) is list and all(_text(i) for i in ids))
            for offset in range(0, len(ids), self._batch_size):
                await self._mutate(
                    "delete",
                    {
                        "ids": [_physical_id(namespace, i) for i in ids[offset : offset + self._batch_size]],
                        "where": {"_namespace": {"$eq": namespace}},
                    },
                )
