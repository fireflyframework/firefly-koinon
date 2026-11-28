# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Public search against the actual migrated journal and disposable Chroma 1.5.9 TLS server."""

import hashlib
import json
import os
import secrets
import socket
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.types.json import Jsonb
from pyfly.core import Config
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from sqlalchemy.engine import make_url

from flycanon.config import CanonSettings
from flycanon.core.configuration import CanonCoreConfiguration
from flycanon.core.projection_manifest import projection_manifest_sha256
from flycanon.core.services.embeddings import EmbeddingSetBinding
from flycanon.core.services.query import provenance
from flycanon.core.services.query.search_service import SearchService
from flycanon.core.services.retrieval import candidate_reuse, chroma_store, curated_corpus
from flycanon.core.services.retrieval.projection_search import SearchProjectionUnavailable
from flycanon.data import TenantGucCustomizer
from flycanon.interfaces.dtos.query import SearchRequest
from flycanon.web.conventions.context import TenantContext, set_tenant_context

from .test_projection_acknowledgement import projected_hold
from .test_projection_journal import database as database
from .test_projection_journal import journal, native_write, prepare, scope, seed
from .test_projection_journal import route as route


class QueryEmbedder:
    model = "local:fixed"
    dimensions = 64

    async def embed_one(self, text):
        return [1.0] + [0.0] * 63


async def publish(conn, embedding_set, transport, source, *, empty=False):
    with conn.transaction():
        target, body = prepare(conn, embedding_set, source, empty=empty)
    records = json.loads(body)["records"]
    await transport.publish_generation(
        records,
        namespace="t/tenant/w/docs",
        generation_id=target.generation_id,
        incarnation="blue",
        manifest_sha256=target.manifest_digest,
    )
    serialized = Jsonb(asdict(target))
    with conn.transaction():
        scope(conn)
        fence = journal(conn, "claim", serialized, 60)
    with conn.transaction():
        scope(conn)
        journal(conn, "begin", serialized, fence)
        native_write(conn, target, body)
        for row in records:
            conn.execute(
                """INSERT INTO canon_source_parts(id,tenant_id,workspace_id,source_id,extraction_id,
                kind,ordinal,text,sha256,projection_chunk_id) VALUES(%s,'tenant','docs',%s,%s,
                'chunk',0,%s,%s,%s)""",
                (
                    str(uuid4()),
                    source,
                    target.extraction_id,
                    row["text"],
                    hashlib.sha256(row["text"].encode()).hexdigest(),
                    row["id"],
                ),
            )
        journal(conn, "activate", serialized, fence, target.manifest_digest, len(records))
    return target, records


@pytest.mark.asyncio
async def test_public_search_selects_current_generations_and_rejects_incomplete_reads(route, monkeypatch):
    config_path = os.environ.get("KOINON_PROJECTION_SEARCH_RUNTIME")
    if not config_path:
        pytest.skip("Requires a disposable TLS Chroma 1.5.9 collection of dimension 64")
    runtime = json.loads(Path(config_path).read_text())
    assert runtime["fixture"] == "koinon-disposable-chroma-1.5.9" and runtime["dimension"] == 64
    assert urlsplit(runtime["endpoint"]).hostname in {"localhost", "127.0.0.1"}
    assert runtime["collection_name"] == "koinon_runtime_qualification"
    db, role, embedding_set = route
    password = secrets.token_hex(24)
    with psycopg.connect(db) as admin:
        admin.execute(
            sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(password))
        )
        admin.execute(
            sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}").format(sql.Identifier(role))
        )
    read_url = make_url(db).set(drivername="postgresql+asyncpg", username=role, password=password)
    registry = DataSourceRegistry(
        Config({"pyfly": {"data": {"relational": {"url": read_url.render_as_string(hide_password=False)}}}})
    )
    registry.add_customizer(TenantGucCustomizer(registry.primary.name), datasource=registry.primary.name)
    settings = CanonSettings(
        _env_file=None,
        datasource_name=registry.primary.name,
        embedding_dimensions=64,
        search_projection="chroma",
        chroma_route_revision=1,
        chroma_collection_incarnation="blue",
        chroma_collection=runtime["collection_name"],
        chroma_collection_id=runtime["collection_id"],
        chroma_profile_sha256=runtime["profile_sha256"],
        chroma_endpoint=runtime["endpoint"],
        chroma_api_key=Path(runtime["token_file"]).read_text(),
        chroma_ca_file=runtime["ca_file"],
    )
    settings.bind_native_resources(None, registry)
    configuration = CanonCoreConfiguration()
    context = configuration.corpus_context(settings)
    transport = context.search_projection.transport
    embedder = QueryEmbedder()

    class Sets:
        async def active_binding(self, **scope):
            return EmbeddingSetBinding(embedding_set, "local", "fixed", 64)

    retrieval = configuration.retrieval_service(
        context,
        embedder,
        SimpleNamespace(default=embedder, for_binding=lambda _: embedder),
        Sets(),
        configuration.source_repository(settings),
        configuration.chunk_repository(settings),
        configuration.knowledge_repository(settings),
        settings,
    )
    service = SearchService(retrieval=retrieval)

    async def search(sources, *, query="no lexical overlap", workspace="docs", k=1):
        token = set_tenant_context(
            TenantContext(
                tenant_id="tenant", workspace_id=workspace, actor="reader", correlation_id="projection-search"
            )
        )
        try:
            return await service.search(
                SearchRequest(query=query, source_ids=sources, per_query_k=k),
                tenant_id="tenant",
                workspace_id=workspace,
            )
        finally:
            token.var.reset(token.token)

    try:
        await context.initialise()
        with psycopg.connect(db, autocommit=True) as conn:
            source, empty_source, unready = [str(uuid4()) for _ in range(3)]
            with conn.transaction():
                for identifier in (source, empty_source, unready):
                    seed(conn, identifier)
            previous, _ = await publish(conn, embedding_set, transport, source)
            current, records = await publish(conn, embedding_set, transport, source)
            await publish(conn, embedding_set, transport, empty_source, empty=True)
            # A closer staged record in this namespace, and a closer row under the current
            # generation ID in another namespace, must never consume the one-result ANN budget.
            distractor = [
                {"id": str(uuid4()), "text": "unpublished", "metadata": {}, "embedding": [1.0] + [0.0] * 63}
            ]
            for namespace, generation in (
                ("t/tenant/w/docs", str(uuid4())),
                ("t/tenant/w/other", current.generation_id),
            ):
                await transport.publish_generation(
                    distractor,
                    namespace=namespace,
                    generation_id=generation,
                    incarnation="blue",
                    manifest_sha256=projection_manifest_sha256(distractor),
                )
            result = await search([source, empty_source])
            assert [(h.chunk_id, h.content, h.metadata["extraction_id"]) for h in result.hits] == [
                (records[0]["id"], records[0]["text"], current.extraction_id)
            ]
            assert previous.extraction_id != current.extraction_id
            assert (await search([empty_source])).hits == []
            assert (await search([source], workspace="other")).hits == []
            with pytest.raises(SearchProjectionUnavailable):
                await search([source, unready])
            with pytest.raises(SearchProjectionUnavailable):
                await search([str(i) for i in range(10_001)])
            assert conn.execute("SELECT count(*) FROM canon_revision.projection_readers").fetchone() == (0,)

            async def no_curated_hits(**kwargs):
                return []

            with curated_corpus.bind(
                tenant_id="tenant", workspace_id="docs", documents=False, retrieve=no_curated_hits
            ):
                assert (await search([unready])).hits == []

            # Both partitions return one candidate at the same cosine score. Tie-breaking
            # is by logical ID after querying every partition.
            other = str(uuid4())
            with conn.transaction():
                seed(conn, other)
            second, more = await publish(conn, embedding_set, transport, other)
            selection = {t.generation_id: (t.manifest_digest, t.record_count) for t in (current, second)}
            with monkeypatch.context() as patch:
                patch.setattr(chroma_store, "_GENERATION_QUERY_GROUP", 1)
                winners = await transport.search_generations(
                    await embedder.embed_one("query"),
                    namespace="t/tenant/w/docs",
                    incarnation="blue",
                    generations=selection,
                    top_k=1,
                )
                assert [hit.chunk_id for hit in winners] == [min(records[0]["id"], more[0]["id"])]

            # Real ingress refuses the query. A perfect lexical match still cannot return a result.
            with monkeypatch.context() as patch:
                patch.setitem(transport._client.headers, "Authorization", "Bearer invalid-test-credential")
                with pytest.raises(SearchProjectionUnavailable) as failure:
                    await search([source], query="sample")
                assert failure.value.code == "search_projection_unavailable"

            with socket.socket() as unavailable, monkeypatch.context() as patch:
                unavailable.bind(("127.0.0.1", 0))
                port = unavailable.getsockname()[1]
                patch.setattr(transport, "_data", f"https://127.0.0.1:{port}/collection")
                with pytest.raises(SearchProjectionUnavailable):
                    await search([source], query="sample")

            # Candidate reuse cannot substitute results collected under a previous publication.
            async def stale_candidate_cache(*args, **kwargs):
                raise AssertionError("A generation search consulted the unversioned candidate cache")

            with monkeypatch.context() as patch:
                patch.setattr(retrieval, "_reranker", None)
                patch.setattr(candidate_reuse, "candidates", stale_candidate_cache)
                assert [hit.chunk_id for hit in (await search([source])).hits] == [records[0]["id"]]

            # Both generations belong to this reader. Swapping which generation a logical ID
            # came from must still fail its canonical chunk/extraction check.
            original = transport.search_generations

            async def misbound(*args, **kwargs):
                hits = await original(*args, **kwargs)
                return [
                    replace(
                        h,
                        generation_id=(
                            second.generation_id
                            if h.generation_id == current.generation_id
                            else current.generation_id
                        ),
                    )
                    for h in hits
                ]

            with monkeypatch.context() as patch:
                patch.setattr(transport, "search_generations", misbound)
                with pytest.raises(SearchProjectionUnavailable):
                    await search([source, other])

            class ReaderAuthority:
                requires_source_authority = True
                revoked = False

                async def authorize(self):
                    if self.revoked:
                        raise PermissionError("Reader lost access")

                def document_model(self, stage, prompt, hits, scope):
                    assert not self.revoked and all(hit.source_id == source for hit in hits)

                async def admit_document_candidates(self, pins):
                    return tuple(p for p in pins if p.source_id == source and not self.revoked)

                async def authorize_document_pins(self, pins):
                    if self.revoked and pins:
                        raise PermissionError("Reader lost access")
                    assert all(p.source_id == source for p in pins)

                def document_database(self, context, rows):
                    assert all(row.source_id == source for row in rows)

                def document_read_hits(self, hits, scope):
                    assert all(hit.source_id == source for hit in hits)

            authority = ReaderAuthority()
            with provenance.observe(
                authority,
                tenant_id="tenant",
                workspace_id="docs",
                actor="reader",
                source_ids=[source, unready],
            ):
                # The unavailable generation of an unauthorized source cannot block an authorized reader.
                assert [hit.chunk_id for hit in (await search([source, unready])).hits] == [records[0]["id"]]
                original = transport.search_generations

                async def revoke(*args, **kwargs):
                    result = await original(*args, **kwargs)
                    authority.revoked = True
                    return result

                with monkeypatch.context() as patch:
                    patch.setattr(transport, "search_generations", revoke)
                    with pytest.raises(PermissionError, match="Reader lost access"):
                        await search([source])

            # An approximate ranking anomaly alone cannot revoke either current receipt.
            with monkeypatch.context() as patch:

                def sparse(*args):
                    raise chroma_store.ChromaContractError("generation_missing")

                patch.setattr(transport, "_generation_results", sparse)
                with pytest.raises(SearchProjectionUnavailable):
                    await search([source, other])
            with conn.transaction():
                assert projected_hold(conn, current) and projected_hold(conn, second)

            # Lose one generation after publication. A single-source read observes the loss.
            # A healthy result cannot subsequently mask it in a top-one multi-source search.
            async def remove(target, rows):
                await transport.delete_generation(
                    [row["id"] for row in rows],
                    namespace="t/tenant/w/docs",
                    generation_id=target.generation_id,
                    incarnation="blue",
                )

            await remove(current, records)
            with pytest.raises(SearchProjectionUnavailable):
                await search([source])
            with conn.transaction():
                assert not projected_hold(conn, current)
                assert projected_hold(conn, second)
            with pytest.raises(SearchProjectionUnavailable):
                await search([source, other])
            assert [hit.chunk_id for hit in (await search([other])).hits] == [more[0]["id"]]

            # A confirmed metadata mismatch in a mixed selection revokes only that publication.
            corrupt_source = str(uuid4())
            with conn.transaction():
                seed(conn, corrupt_source)
            corrupt, corrupt_rows = await publish(conn, embedding_set, transport, corrupt_source)
            physical = chroma_store._generation_id(
                "t/tenant/w/docs", corrupt.generation_id, corrupt_rows[0]["id"]
            )
            columns = ["documents", "metadatas", "embeddings"]
            fixture = await transport._get({"ids": [physical]}, columns)
            fixture["metadatas"][0]["_koinon_manifest"] = "0" * 64
            await transport._mutate("upsert", {name: fixture[name] for name in ("ids", *columns)})
            # Include both candidates in this ANN partition so the damaged metadata is visible.
            with pytest.raises(SearchProjectionUnavailable):
                await search([other, corrupt_source], k=2)
            with conn.transaction():
                assert not projected_hold(conn, corrupt)
                assert projected_hold(conn, second)
            with pytest.raises(SearchProjectionUnavailable):
                await search([other, corrupt_source])

            # Supersession between the exact verification and its SQL write protects the new head.
            await remove(second, more)
            verify = transport.verify_generation
            replacements = []

            async def supersede(*args, **kwargs):
                try:
                    return await verify(*args, **kwargs)
                finally:
                    replacements.append(await publish(conn, embedding_set, transport, other))

            with monkeypatch.context() as patch:
                patch.setattr(transport, "verify_generation", supersede)
                with pytest.raises(SearchProjectionUnavailable):
                    await search([other])
            replacement, replacement_rows = replacements.pop()
            with conn.transaction():
                assert projected_hold(conn, replacement)
            assert [hit.chunk_id for hit in (await search([other])).hits] == [replacement_rows[0]["id"]]

            # A route invalidation after ANN, before return, invalidates the entire result.
            original = transport.search_generations

            async def invalidate(*args, **kwargs):
                result = await original(*args, **kwargs)
                conn.execute("UPDATE canon_revision.projection_routes SET enabled=false")
                return result

            with monkeypatch.context() as patch:
                patch.setattr(transport, "search_generations", invalidate)
                with pytest.raises(SearchProjectionUnavailable):
                    await search([other], query="sample")
            assert conn.execute("SELECT count(*) FROM canon_revision.projection_readers").fetchone() == (0,)
    finally:
        await context.close()
        await registry.close()
