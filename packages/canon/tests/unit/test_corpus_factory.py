# Copyright 2024-2026 Firefly Software Foundation
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Coverage for :func:`build_corpus_context`.

The factory keeps BM25 on Postgres (:class:`PostgresCorpus`, lexical half) and
routes the dense half to the backend named by ``FLYCANON_VECTOR_STORE``:
``pgvector`` (RLS-scoped, the default), ``qdrant``, or ``chroma``. Every dense
backend is wrapped in :class:`TenantScopedVectorStore` so reads/writes are
confined to ``(tenant_id, workspace_id)``. Unknown backends fail loud.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pydantic import SecretStr
from pyfly.agentic.vectorstores import TenantScopedVectorStore

from flycanon.core.services.retrieval import corpus_factory


def _settings(**overrides) -> object:
    base: dict = {
        "vector_store": "pgvector",
        "embedding_dimensions": 1536,
        "database_url": "postgresql+asyncpg://canon:canon@localhost:5432/flycanon",
        "pgvector_table": "canon_chunk_vectors",
        "pgvector_hnsw_m": 16,
        "pgvector_hnsw_ef_construction": 64,
        "pgvector_hnsw_ef_search": 200,
        "bm25_text_search_config": "simple",
        "qdrant_url": "http://localhost:6333",
        "qdrant_api_key": None,
        "qdrant_collection": "canon_vectors",
        "chroma_host": "",
        "chroma_port": 8000,
        "chroma_collection": "canon_vectors",
        "chroma_endpoint": "https://chroma.internal",
        "chroma_tenant": "default_tenant",
        "chroma_database": "default_database",
        "chroma_collection_id": "5b350812-9338-43b1-8583-816e2db287c1",
        "chroma_api_key": SecretStr("fixture-credential"),
        "chroma_profile_sha256": "a" * 64,
        "chroma_ca_file": None,
        "chroma_client_cert": None,
        "chroma_client_key": None,
        "chroma_batch_size": 256,
    }
    base["allow_in_memory_adapters"] = True
    base["native_datasource"] = lambda: "canon-test"
    base.update(overrides)
    return SimpleNamespace(**base)


class TestBackendSelection:
    def test_pgvector_routes_to_rls_store_wrapped_in_scope(self):
        settings = _settings()
        with (
            patch("flycanon.core.services.retrieval.postgres_corpus.PostgresCorpus") as corpus_mock,
            patch("flycanon.core.services.retrieval.pgvector_store.RlsPgVectorVectorStore") as store_mock,
        ):
            ctx = corpus_factory.build_corpus_context(settings=settings)
        assert ctx.backend == "pgvector"
        corpus_mock.assert_called_once_with(
            datasource=settings.native_datasource(),
            search_config=settings.bm25_text_search_config,
        )
        store_mock.assert_called_once_with(
            datasource=settings.native_datasource(),
            dimension=settings.embedding_dimensions,
            table_name=settings.pgvector_table,
            hnsw_m=settings.pgvector_hnsw_m,
            hnsw_ef_construction=settings.pgvector_hnsw_ef_construction,
            hnsw_ef_search=settings.pgvector_hnsw_ef_search,
        )
        assert isinstance(ctx.vector_store, TenantScopedVectorStore)
        assert ctx.vector_store._inner is store_mock.return_value

    def test_default_backend_is_pgvector(self):
        settings = _settings(vector_store="")
        with (
            patch("flycanon.core.services.retrieval.postgres_corpus.PostgresCorpus"),
            patch("flycanon.core.services.retrieval.pgvector_store.RlsPgVectorVectorStore"),
        ):
            ctx = corpus_factory.build_corpus_context(settings=settings)
        assert ctx.backend == "pgvector"

    def test_qdrant_routes_to_qdrant_store_wrapped_in_scope(self):
        settings = _settings(vector_store="qdrant")
        with (
            patch("flycanon.core.services.retrieval.postgres_corpus.PostgresCorpus"),
            patch("pyfly.agentic.vectorstores.QdrantVectorStore") as store_mock,
        ):
            ctx = corpus_factory.build_corpus_context(settings=settings)
        assert ctx.backend == "qdrant"
        store_mock.assert_called_once_with(
            collection_name=settings.qdrant_collection,
            url=settings.qdrant_url,
            api_key=settings.qdrant_api_key,
            vector_size=settings.embedding_dimensions,
        )
        assert isinstance(ctx.vector_store, TenantScopedVectorStore)
        assert ctx.vector_store._inner is store_mock.return_value

    def test_chroma_never_constructs_sdk_models(self):
        settings = _settings(vector_store="chroma")
        with (
            patch("flycanon.core.services.retrieval.postgres_corpus.PostgresCorpus"),
            patch("pyfly.agentic.vectorstores.ChromaVectorStore") as unsafe,
        ):
            ctx = corpus_factory.build_corpus_context(settings=settings)
        assert not unsafe.called, "factory must not construct Chroma SDK-backed models"
        assert ctx.backend == "chroma"
        assert isinstance(ctx.vector_store, TenantScopedVectorStore)
        assert type(ctx.dense_backend).__name__ == "JsonChromaVectorStore"

    @pytest.mark.parametrize("backend", ["sqlite-vec", "memory", "pinecone", "weaviate", "bogus"])
    def test_unsupported_backends_raise(self, backend: str):
        settings = _settings(vector_store=backend)
        with pytest.raises(ValueError, match="unsupported FLYCANON_VECTOR_STORE"):
            corpus_factory.build_corpus_context(settings=settings)


def test_actual_settings_require_explicit_chroma_migration_and_hide_credential():
    from flycanon.config import CanonSettings

    settings = CanonSettings(
        _env_file=None, vector_store="chroma", chroma_host="localhost", allow_in_memory_adapters=True
    )
    with pytest.raises(ValueError, match="configuration migration required"):
        corpus_factory._build_dense_store("chroma", settings)
    settings = CanonSettings(_env_file=None, chroma_api_key="fixture-credential")
    assert settings.vector_store == "pgvector"
    assert "fixture-credential" not in repr(settings)
    assert "fixture-credential" not in settings.model_dump_json()


def test_opt_in_composes_the_search_generation_transport_with_the_native_writer():
    from flycanon.core.services.retrieval.chroma_store import JsonChromaVectorStore
    from flycanon.core.services.retrieval.index_service import IndexService
    from flycanon.core.services.retrieval.pgvector_store import RlsPgVectorVectorStore

    settings = _settings(
        search_projection="chroma", chroma_route_revision=3, chroma_collection_incarnation="green"
    )
    context = corpus_factory.build_corpus_context(settings=settings)
    writer = IndexService(context=context)
    assert writer.supports_source_publication
    assert isinstance(context.dense_backend, RlsPgVectorVectorStore)
    assert writer.search_projection is not None
    assert isinstance(writer.search_projection.transport, JsonChromaVectorStore)
    assert (writer.search_projection.route_revision, writer.search_projection.collection_incarnation) == (
        3,
        "green",
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"vector_store": "chroma"},
        {"search_projection": "unknown"},
        {"chroma_route_revision": None},
        {"chroma_collection_incarnation": None},
    ],
)
def test_incomplete_or_ambiguous_projection_profiles_fail_at_composition(overrides):
    fields = dict(search_projection="chroma", chroma_route_revision=3, chroma_collection_incarnation="green")
    with pytest.raises(ValueError, match="requires"):
        corpus_factory.build_corpus_context(settings=_settings(**(fields | overrides)))
