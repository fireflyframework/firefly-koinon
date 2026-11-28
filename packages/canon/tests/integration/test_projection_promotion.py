# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""The source pipeline stages durable search output before switching native visibility."""

from types import SimpleNamespace

import pytest
from pyfly.kernel import ServiceUnavailableException

from flycanon.core.services.sources.lineage.dtos import SourcePublicationBinding
from flycanon.core.services.sources.lineage.pipeline import DocumentLineagePipeline

from .test_projection_journal import route as route
from .test_source_head_revision import database as database


async def test_configured_projection_requires_its_bound_transport_before_admission():
    pipeline = DocumentLineagePipeline(
        SimpleNamespace(
            settings=SimpleNamespace(
                store_originals=True, vector_store="pgvector", search_projection="chroma"
            ),
            indexer=SimpleNamespace(supports_source_publication=True, search_projection=None),
        ),
        object(),
    )
    with pytest.raises(ServiceUnavailableException) as failure:
        await pipeline.run(
            request=None,
            content=b"file",
            tenant_id="tenant",
            workspace_id="docs",
            actor="owner",
            filename="index.txt",
            content_type="text/plain",
            logical_key="file",
            operation_id="v1",
            source_publication=SourcePublicationBinding("attempt", "0" * 64),
        )
    assert failure.value.code == "DOCUMENT_SEARCH_PROJECTION_UNAVAILABLE"


@pytest.fixture
def projected_runtime(route, tmp_path):
    import json
    import os
    import runpy
    import secrets
    from pathlib import Path

    import psycopg
    from psycopg import sql
    from sqlalchemy.engine import make_url

    from .test_source_head_revision import ROOT

    config = os.environ.get("KOINON_CHROMA_RUNTIME_CONFIG")
    if not config:
        pytest.skip("Requires a disposable TLS Chroma 1.5.9 collection with 64-dimensional vectors")
    settings = json.loads(Path(config).read_text())
    assert settings.pop("fixture") == "koinon-disposable-chroma-1.5.9"
    assert settings["dimension"] == 64
    assert settings["endpoint"].startswith("https://127.0.0.1:")
    assert settings["collection_name"] == "koinon_runtime_qualification"
    settings["api_key"] = Path(settings.pop("token_file")).read_text()

    db, role, _ = route
    password = secrets.token_urlsafe()
    provision = runpy.run_path(str(ROOT / "deploy/provision_roles.py"))
    with psycopg.connect(db) as conn:
        for (table,) in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'"):
            if table.startswith("canon_"):
                provision["grant_table"](conn, table, role)
        conn.execute(
            sql.SQL(
                "GRANT EXECUTE ON FUNCTION public.canon_claim_source_writes(text,text,text[]) TO {}"
            ).format(sql.Identifier(role))
        )
        conn.execute(
            sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(password))
        )
        conn.execute("SELECT canon_revision.enforce_writers(true)")
    return (make_url(db).set(drivername="postgresql+asyncpg", username=role, password=password), settings)


@pytest.mark.parametrize("interruption", ["authority_revoked", "lost_add_response"])
async def test_restart_reuses_output_and_rechecks_committed_generation(
    projected_runtime, route, tmp_path, interruption, monkeypatch
):
    from uuid import uuid4

    import psycopg
    from pyfly.agentic.content.binary import BinaryNormalizer
    from pyfly.agentic.vectorstores import TenantScopedVectorStore
    from pyfly.core import Config
    from pyfly.data.relational.datasource_registry import DataSourceRegistry

    from flycanon.config import CanonSettings
    from flycanon.core.services.embeddings.embedding_sets import EmbeddingSetService
    from flycanon.core.services.ingestion.chunker import ParagraphChunker
    from flycanon.core.services.ingestion.ingestion_service import IngestionService
    from flycanon.core.services.ingestion.loaders import default_registry
    from flycanon.core.services.metadata import MetadataExtractor
    from flycanon.core.services.retrieval.chroma_store import ChromaContractError, JsonChromaVectorStore
    from flycanon.core.services.retrieval.corpus_factory import BoundSearchProjection, CorpusContext
    from flycanon.core.services.retrieval.index_service import IndexService
    from flycanon.core.services.retrieval.pgvector_store import RlsPgVectorVectorStore
    from flycanon.core.services.retrieval.postgres_corpus import PostgresCorpus
    from flycanon.core.services.sources.intake_runtime import build_intake_components
    from flycanon.core.services.sources.lineage.projection_journal import ProjectionTarget
    from flycanon.core.services.sources.lineage.service import DocumentLineage
    from flycanon.core.services.storage.local_fs import LocalFsObjectStore
    from flycanon.data import TenantGucCustomizer
    from flycanon.interfaces.dtos.source import SubmitSourceRequest
    from flycanon.interfaces.enums import SourceKind
    from flycanon.models.repositories.chunk_repository import ChunkRepository
    from flycanon.models.repositories.embedding_set_repository import EmbeddingSetRepository
    from flycanon.models.repositories.source_repository import SourceRepository
    from flycanon.web.conventions.context import TenantContext, set_tenant_context

    from .test_projection_acknowledgement import projected_hold
    from .test_projection_journal import journal, runtime

    url, remote = projected_runtime
    db, role, _ = route
    ds = DataSourceRegistry(
        Config({"pyfly": {"data": {"relational": {"url": url.render_as_string(hide_password=False)}}}})
    )
    native = ds.primary
    ds.add_customizer(TenantGucCustomizer(native.name), datasource=native.name)
    object_store = LocalFsObjectStore(str(tmp_path / "originals"))
    sources = SourceRepository(native.sessionmaker, engine=native.engine)
    settings = CanonSettings(store_originals=True, search_projection="chroma", pii_policy="disabled")
    model_calls = []

    class Embedder:
        model = "local:fixed"

        async def embed(self, texts):
            model_calls.extend(texts)
            assert len(model_calls) == 1, "A restarted worker called the embedding provider again"
            return [[0.1] + [1.0] * 63 for _ in texts]

    class Audit:
        async def record(self, **event):
            assert event["event_type"] == "source.version_committed"

    async def reject():
        raise RuntimeError("publication authority was withdrawn")

    operation = str(uuid4())
    arguments = dict(
        request=SubmitSourceRequest(kind=SourceKind.text),
        content=f"Useful notes for {interruption}.".encode(),
        tenant_id="tenant",
        workspace_id="docs",
        actor="owner",
        filename="file.txt",
        content_type="text/plain",
        logical_key=operation,
        operation_id=operation,
        source_revision="provider-v1",
        processor_revision="parser-v1",
        source_publication=SourcePublicationBinding(operation, "d" * 64),
    )

    async def pipeline(transport):
        profile = BoundSearchProjection(1, "blue", transport)
        corpus = CorpusContext(
            PostgresCorpus(datasource=native),
            TenantScopedVectorStore(
                RlsPgVectorVectorStore(datasource=native, dimension=64, create_schema=False)
            ),
            "pgvector",
            profile,
        )
        await corpus.initialise()
        loaders = default_registry()
        return DocumentLineagePipeline(
            build_intake_components(
                binary_normalizer=BinaryNormalizer(),
                ingestion=IngestionService(loaders=loaders, chunker=ParagraphChunker()),
                loaders=loaders,
                embeddings=Embedder(),
                indexer=IndexService(context=corpus),
                metadata_extractor=MetadataExtractor(),
                source_repository=sources,
                chunk_repository=ChunkRepository(native.sessionmaker, engine=native.engine),
                audit=Audit(),
                event_publisher=None,
                object_store=object_store,
                settings=settings,
                embedding_sets=EmbeddingSetService(
                    repository=EmbeddingSetRepository(native.sessionmaker, engine=native.engine),
                    settings=settings,
                ),
                embedding_registry=SimpleNamespace(for_binding=lambda binding: Embedder()),
            ),
            DocumentLineage(sources, object_store),
        )

    token = set_tenant_context(
        TenantContext(tenant_id="tenant", workspace_id="docs", actor="owner", correlation_id=operation)
    )
    try:
        async with JsonChromaVectorStore(**remote) as transport:
            first = await pipeline(transport)
            publish = transport.publish_generation

            async def publish_without_transaction(*args, **kwargs):
                from pyfly.data.transaction import current_unit_of_work

                unit = current_unit_of_work(native.name)
                assert unit is None or unit.completed, (
                    "External generation writes cannot hold the SQL transaction"
                )
                return await publish(*args, **kwargs)

            monkeypatch.setattr(transport, "publish_generation", publish_without_transaction)
            if interruption == "authority_revoked":
                with pytest.raises(RuntimeError, match="publication authority was withdrawn"):
                    await first.run(**arguments, validate_publication=reject)
            else:
                mutate = transport._mutate

                async def lose_response(operation, batch):
                    await mutate(operation, batch)
                    if operation == "add":
                        raise ConnectionError("Worker lost the remote add response")

                with monkeypatch.context() as patch:
                    patch.setattr(transport, "_mutate", lose_response)
                    with pytest.raises(ServiceUnavailableException) as failure:
                        await first.run(**arguments)
                    assert failure.value.code == "DOCUMENT_SEARCH_PROJECTION_UNAVAILABLE"
        with psycopg.connect(db) as conn:
            runtime(conn, role)
            pending = journal(conn, "lookup", "tenant", "docs", operation)
            assert pending["state"] == "prepared"
            target = pending["target"]
            source_id = target["source_id"]
            assert conn.execute(
                "SELECT version_id,extraction_id FROM canon_source_heads WHERE source_id=%s", (source_id,)
            ).fetchone() == (None, None)
            conn.execute("RESET ROLE")
            # Simulate the previous worker's lease expiring before its replacement starts.
            conn.execute(
                "UPDATE canon_revision.projection_targets SET lease_until=clock_timestamp(),retry_after=NULL WHERE operation_id=%s",
                (operation,),
            )
        async with JsonChromaVectorStore(**remote) as transport:
            restarted = await pipeline(transport)
            from pyfly.kernel import ConflictException

            for changed in ({"processor_revision": "different"}, {"source_revision": "different"}):
                with pytest.raises(ConflictException) as refused:
                    await restarted.run(**(arguments | changed))
                assert refused.value.code == "DOCUMENT_OPERATION_CONFLICT"
            with pytest.raises(RuntimeError, match="publication authority was withdrawn"):
                await restarted.run(**arguments, authorize_commit=reject)
            # The rejected worker must leave the claim available to an authorized retry.
            committed = await restarted.run(**arguments)
            assert committed.id == source_id and committed.n_chunks == 1

            async def outage(*args, **kwargs):
                raise ChromaContractError("transport")

            with monkeypatch.context() as patch:
                patch.setattr(transport, "verify_generation", outage)
                with pytest.raises(ServiceUnavailableException) as unavailable:
                    await restarted.run(**arguments)
                assert unavailable.value.code == "DOCUMENT_SEARCH_PROJECTION_UNAVAILABLE"
            assert (await restarted.run(**arguments)).id == committed.id
            with pytest.raises(RuntimeError, match="publication authority was withdrawn"):
                await restarted.run(**arguments, validate_publication=reject)
            with psycopg.connect(db) as conn:
                runtime(conn, role)
                ready = journal(conn, "lookup", "tenant", "docs", operation)
                assert ready == {**pending, "state": "ready"}
                assert conn.execute(
                    "SELECT count(*) FROM canon_source_lineage_events WHERE source_id=%s AND status='committed'",
                    (source_id,),
                ).fetchone() == (1,)
                assert conn.execute(
                    "SELECT version_id,extraction_id FROM canon_source_heads WHERE source_id=%s", (source_id,)
                ).fetchone() == (target["version_id"], target["extraction_id"])
                lease = journal(conn, "pin", "tenant", "docs", [source_id], 1, "blue", 60)
                assert journal(conn, "pin_valid", "tenant", "docs", lease["lease_id"])
                conn.execute("RESET ROLE")
                assert projected_hold(conn, ProjectionTarget(**target))
            import json

            ids = [r["id"] for r in json.loads(ready["payload"])["records"]]
            await transport.delete_generation(
                ids, namespace="t/tenant/w/docs", generation_id=target["generation_id"], incarnation="blue"
            )
            with pytest.raises(ServiceUnavailableException) as failure:
                await restarted.run(**arguments)
            assert failure.value.code == "DOCUMENT_SEARCH_PROJECTION_UNAVAILABLE"
            with psycopg.connect(db) as conn:
                runtime(conn, role)
                assert journal(conn, "lookup", "tenant", "docs", operation)["state"] == "failed"
                assert not journal(conn, "pin_valid", "tenant", "docs", lease["lease_id"])
                with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState), conn.transaction():
                    journal(conn, "pin", "tenant", "docs", [source_id], 1, "blue", 60)
                conn.execute("RESET ROLE")
                assert not projected_hold(conn, ProjectionTarget(**target))
    finally:
        token.var.reset(token.token)
        await ds.close()


async def test_restart_before_sql_preparation_reuses_identical_derived_bytes(tmp_path):
    from flycanon.core.services.sources.lineage.dtos import Admission, DocumentScope
    from flycanon.core.services.sources.lineage.projection_service import retain_artifact
    from flycanon.core.services.sources.lineage.service import DocumentLineage
    from flycanon.core.services.storage.local_fs import LocalFsObjectStore

    scope = DocumentScope("tenant", "docs", "owner")
    admission = Admission("source", "version", "original", "0" * 64, 12, "original/key")

    async def retain(content):
        lineage = DocumentLineage(None, LocalFsObjectStore(str(tmp_path)))
        return await retain_artifact(lineage, scope, admission, content, "normalized", "text/plain", 0)

    first = await retain(b"derived")
    path = tmp_path / first["object_key"]
    first_stat = path.stat()
    assert await retain(b"derived") == first
    assert path.stat().st_mtime_ns == first_stat.st_mtime_ns
    changed = await retain(b"different")
    assert changed["object_key"] != first["object_key"]
    assert path.read_bytes() == b"derived"
    path.write_bytes(b"altered")
    with pytest.raises(ServiceUnavailableException) as rejected:
        await retain(b"derived")
    assert rejected.value.code == "DOCUMENT_ORIGINAL_UNAVAILABLE"
    assert path.read_bytes() == b"altered"
