# Copyright 2024-2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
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

"""Factory for the BM25 corpus + dense-vector projection.

flycanon does hybrid retrieval in two halves fused by Reciprocal Rank Fusion.
The **lexical** half (BM25 over the GENERATED ``tsv`` column of ``canon_chunks``,
:class:`PostgresCorpus`) always rides on the canonical Postgres instance. The
**dense** half is pluggable, selected by ``FLYCANON_VECTOR_STORE``:

* ``pgvector`` (default) -- :class:`RlsPgVectorVectorStore`, co-located with the
  canonical Postgres and protected by namespace-keyed Row-Level Security.
* ``qdrant`` -- the framework's :class:`QdrantVectorStore`.
* ``chroma`` -- the bounded JSON-only :class:`JsonChromaVectorStore`.

Whatever the backend, the dense store is wrapped in
:class:`~pyfly.agentic.vectorstores.TenantScopedVectorStore` so every
read/write/delete is confined to ``(tenant_id, workspace_id)`` via the canonical
``t/<tenant>/w/<workspace>`` namespace -- the explicit, fail-loud scope contract.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from pyfly.agentic.vectorstores import TenantScopedVectorStore
from pyfly.agentic.vectorstores.scoped import ScopedVectorStore
from pyfly.context.lifecycle import post_construct, pre_destroy

from flycanon.config import CanonSettings
from flycanon.core.services.retrieval.projection_ports import BoundSearchProjection as BoundSearchProjection

logger = logging.getLogger(__name__)

# Dense backends flycanon can route to. Lexical/BM25 always stays on Postgres.
SUPPORTED_BACKENDS = ("pgvector", "qdrant", "chroma")


@dataclass(slots=True)
class CorpusContext:
    """Lifecycle handles for the retrieval index."""

    corpus: object
    vector_store: ScopedVectorStore
    backend: str
    search_projection: BoundSearchProjection | None = None

    @property
    def dense_backend(self) -> object:
        """The unwrapped dense store, for the operations scope cannot express.

        ``TenantScopedVectorStore`` folds ``(tenant, workspace)`` into a
        namespace and exposes only the data surface. Building an embedding
        set's ANN index and dropping a set are DDL against the whole table,
        not reads or writes inside one scope, so they live on the backend
        itself -- and only the pgvector backend has them.
        """
        return getattr(self.vector_store, "_inner", self.vector_store)

    @post_construct
    async def initialise(self) -> None:
        """Open the corpus + dense store and create every required schema.

        Idempotent. Both halves are initialised eagerly so a misconfigured
        backend fails at boot rather than on the first request.
        """
        await self.corpus.initialise()  # type: ignore[attr-defined]
        await self.vector_store.initialise()
        if self.search_projection is not None:
            await self.search_projection.transport.initialise()

    @pre_destroy
    async def close(self) -> None:
        if self.search_projection is not None:
            await self.search_projection.transport.close()
        await self.corpus.close()  # type: ignore[attr-defined]
        await self.vector_store.close()


def build_corpus_context(*, settings: CanonSettings) -> CorpusContext:
    """Resolve ``FLYCANON_VECTOR_STORE`` into a populated context."""
    backend = (settings.vector_store or "pgvector").strip().lower()

    from flycanon.core.services.retrieval.postgres_corpus import PostgresCorpus

    projection = None
    if getattr(settings, "search_projection", None) is not None:
        if settings.search_projection != "chroma" or backend != "pgvector":
            raise ValueError("FLYCANON_SEARCH_PROJECTION=chroma requires FLYCANON_VECTOR_STORE=pgvector")
        if settings.chroma_route_revision is None or not settings.chroma_collection_incarnation:
            raise ValueError("Chroma search requires a configured route revision and collection incarnation")
        projection = BoundSearchProjection(
            settings.chroma_route_revision,
            settings.chroma_collection_incarnation,
            _build_dense_store("chroma", settings),
        )
    corpus = PostgresCorpus(
        datasource=settings.native_datasource(),
        search_config=settings.bm25_text_search_config,
    )
    vector_store = TenantScopedVectorStore(_build_dense_store(backend, settings))
    logger.info(
        "retrieval index ready backend=%s dim=%d",
        backend,
        settings.embedding_dimensions,
    )
    return CorpusContext(
        corpus=corpus, vector_store=vector_store, backend=backend, search_projection=projection
    )


def _build_dense_store(backend: str, settings: CanonSettings):
    """Construct the (unscoped) dense backend named by *backend*.

    Backend client libraries are imported lazily so only the selected backend's
    optional dependency needs to be installed.
    """
    if backend == "pgvector":
        from flycanon.core.services.retrieval.pgvector_store import RlsPgVectorVectorStore

        return RlsPgVectorVectorStore(
            datasource=settings.native_datasource(),
            dimension=settings.embedding_dimensions,
            table_name=settings.pgvector_table,
            hnsw_m=settings.pgvector_hnsw_m,
            hnsw_ef_construction=settings.pgvector_hnsw_ef_construction,
            hnsw_ef_search=settings.pgvector_hnsw_ef_search,
        )

    if backend == "qdrant":
        from pyfly.agentic.vectorstores import QdrantVectorStore

        return QdrantVectorStore(
            collection_name=settings.qdrant_collection,
            url=settings.qdrant_url,
            api_key=settings.qdrant_api_key,
            vector_size=settings.embedding_dimensions,
        )

    if backend == "chroma":
        from flycanon.core.services.retrieval.chroma_store import JsonChromaVectorStore

        if not settings.chroma_endpoint or not settings.chroma_collection_id or not settings.chroma_api_key:
            raise ValueError(
                "Chroma configuration migration required: set FLYCANON_CHROMA_ENDPOINT (HTTPS), "
                "FLYCANON_CHROMA_COLLECTION_ID, FLYCANON_CHROMA_API_KEY and FLYCANON_CHROMA_PROFILE_SHA256 "
                "for a preprovisioned collection; host/port and ephemeral clients are no longer supported."
            )
        credential = settings.chroma_api_key
        return JsonChromaVectorStore(
            endpoint=settings.chroma_endpoint,
            api_key=credential.get_secret_value(),
            tenant=settings.chroma_tenant,
            database=settings.chroma_database,
            collection_name=settings.chroma_collection,
            collection_id=settings.chroma_collection_id,
            dimension=settings.embedding_dimensions,
            profile_sha256=settings.chroma_profile_sha256,
            ca_file=settings.chroma_ca_file,
            client_cert=settings.chroma_client_cert,
            client_key=settings.chroma_client_key,
            batch_size=settings.chroma_batch_size,
        )

    raise ValueError(
        f"unsupported FLYCANON_VECTOR_STORE={backend!r}; supported backends: {', '.join(SUPPORTED_BACKENDS)}."
    )
