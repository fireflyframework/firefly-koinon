# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Durability before transformations without changing the standalone source schema."""

from hashlib import sha256

import pytest
from sqlalchemy import inspect, select, text


@pytest.fixture
async def lineage(repositories, engine, tmp_path):
    from flycanon.core.services.sources.lineage.service import DocumentLineage
    from flycanon.core.services.storage.local_fs import LocalFsObjectStore
    from flycanon.models.entities.source_lineage import metadata

    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
        await connection.execute(text("DROP INDEX uq_canon_sources_tenant_workspace_content_sha256"))
    return DocumentLineage(repositories["source"], LocalFsObjectStore(str(tmp_path)))


async def test_admitted_raw_original_is_committed_and_verified_in_a_fresh_session(lineage, session_factory):
    from flycanon.core.services.sources.lineage.dtos import DocumentScope
    from flycanon.models.entities.source_lineage import source_versions

    scope = DocumentScope("t", "w", "actor")
    admitted = await lineage.admit(
        scope,
        logical_key="doc1",
        operation_id="upload1",
        content=b"raw",
        filename="one.txt",
        media_type="text/plain",
    )
    async with session_factory() as session:
        version = (await session.execute(select(source_versions))).mappings().one()
    assert version["id"] == admitted.version_id
    assert admitted.sha256 == sha256(b"raw").hexdigest()
    assert (
        await lineage.original(scope, admitted.source_id, admitted.version_id, max_bytes=3)
    ).content == b"raw"


async def test_equal_raw_originals_with_different_logical_keys_never_alias(lineage):
    from flycanon.core.services.sources.lineage.dtos import DocumentScope

    scope = DocumentScope("t", "w", "actor")
    first = await lineage.admit(
        scope,
        logical_key="doc1",
        operation_id="upload1",
        content=b"same",
        filename="one.txt",
        media_type="text/plain",
    )
    second = await lineage.admit(
        scope,
        logical_key="doc2",
        operation_id="upload2",
        content=b"same",
        filename="two.txt",
        media_type="text/plain",
    )
    assert first.source_id != second.source_id
    assert first.version_id != second.version_id


async def test_operation_retry_is_idempotent_but_changed_payload_conflicts(lineage):
    from pyfly.kernel import ConflictException

    from flycanon.core.services.sources.lineage.dtos import DocumentScope

    scope = DocumentScope("t", "w", "actor")
    kwargs = dict(logical_key="doc", operation_id="upload", filename="one.txt", media_type="text/plain")
    first = await lineage.admit(scope, content=b"raw", **kwargs)
    assert (await lineage.admit(scope, content=b"raw", **kwargs)).version_id == first.version_id
    with pytest.raises(ConflictException):
        await lineage.admit(scope, content=b"different", **kwargs)


@pytest.mark.parametrize("change", ["digest", "attempt", "remove", "adopt"])
async def test_source_publication_binding_is_immutable_on_exact_document_operation(
    lineage, session_factory, change
):
    from dataclasses import asdict, replace

    from pyfly.kernel import ConflictException

    from flycanon.core.services.sources.lineage.dtos import DocumentScope, SourcePublicationBinding
    from flycanon.models.entities.source_lineage import source_versions

    binding = SourcePublicationBinding(attempt_id="source-attempt", descriptor_sha256="a" * 64)
    original = None if change == "adopt" else binding
    scope = DocumentScope("tenant", "workspace", "actor")
    kwargs = dict(
        logical_key="source",
        operation_id="upload:source",
        content=b"raw",
        filename="one.txt",
        media_type="text/plain",
        source_publication=original,
    )
    first = await lineage.admit(scope, **kwargs)
    assert (await lineage.admit(scope, **kwargs)).version_id == first.version_id
    async with session_factory() as session:
        stored = (await session.execute(select(source_versions))).mappings().one()
    assert stored["source_publication_json"] == (asdict(original) if original else None)
    changed = {
        "digest": replace(binding, descriptor_sha256="b" * 64),
        "attempt": replace(binding, attempt_id="other-attempt"),
        "remove": None,
        "adopt": binding,
    }[change]
    with pytest.raises(ConflictException):
        await lineage.admit(scope, **{**kwargs, "source_publication": changed})
    async with session_factory() as session:
        assert len((await session.execute(select(source_versions))).all()) == 1


async def test_foreign_scope_cannot_read_admitted_original(lineage):
    from pyfly.kernel import ResourceNotFoundException

    from flycanon.core.services.sources.lineage.dtos import DocumentScope

    first = await lineage.admit(
        DocumentScope("t", "w", "actor"),
        logical_key="doc",
        operation_id="upload",
        content=b"raw",
        filename="one.txt",
        media_type="text/plain",
    )
    with pytest.raises(ResourceNotFoundException):
        await lineage.original(
            DocumentScope("other", "w", "actor"), first.source_id, first.version_id, max_bytes=3
        )


async def test_original_schema_source_crud_has_no_unconditional_sidecar_dependency(repositories, engine):
    from flycanon.models.entities.source import SourceRow

    async with engine.connect() as connection:
        columns = await connection.run_sync(
            lambda sync: {item["name"] for item in inspect(sync).get_columns("canon_sources")}
        )
    assert "current_source_version_id" not in columns
    row = SourceRow(
        id="standalone",
        tenant_id="t",
        workspace_id="w",
        kind="text",
        status="pending",
        content_sha256="legacy",
        content_bytes=3,
        metadata_json={},
    )
    await repositories["source"].add(row)
    found = await repositories["source"].get(row.id, tenant_id="t", workspace_id="w")
    assert found.content_sha256 == "legacy"
    found.filename = "changed.txt"
    await repositories["source"].update(found)
    await repositories["source"].delete(found)
    assert await repositories["source"].get(row.id, tenant_id="t", workspace_id="w") is None


def intake_fixture(lineage, repositories, normalized=b"normalized text", *, normalizer=None, settings=None):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from pyfly.agentic.content.binary import BinaryArtifact

    from flycanon.config import CanonSettings
    from flycanon.core.services.ingestion.chunker import ParagraphChunker
    from flycanon.core.services.ingestion.ingestion_service import IngestionService
    from flycanon.core.services.ingestion.loaders import default_registry

    registry = default_registry()
    normalizer = normalizer or SimpleNamespace(
        normalise=AsyncMock(
            return_value=[
                BinaryArtifact(bytes=normalized, media_type="text/plain", kind="text", filename="one.txt")
            ]
        )
    )
    service = _versioned_intake(
        dict(
            binary_normalizer=normalizer,
            ingestion=IngestionService(loaders=registry, chunker=ParagraphChunker()),
            loaders=registry,
            embeddings=SimpleNamespace(
                model="controlled", embed=AsyncMock(side_effect=lambda texts: [[1.0] for _ in texts])
            ),
            indexer=SimpleNamespace(
                supports_source_publication=True, replace_for_source=AsyncMock(return_value=1)
            ),
            metadata_extractor=SimpleNamespace(
                extract=Mock(return_value=SimpleNamespace(to_dict=lambda: {}))
            ),
            source_repository=repositories["source"],
            chunk_repository=repositories["chunk"],
            audit=SimpleNamespace(record=AsyncMock()),
            event_publisher=None,
            object_store=lineage.store,
            settings=settings or CanonSettings(store_originals=True, pii_policy="disabled"),
        )
    )
    return service


async def submit(intake, content=b"raw original", logical="doc1", operation="upload1"):
    from flycanon.interfaces.dtos.source import SubmitSourceRequest

    return await intake.submit(
        request=SubmitSourceRequest(),
        content=content,
        tenant_id="t",
        workspace_id="w",
        actor="actor",
        filename="one.txt",
        logical_source_key=logical,
        operation_id=operation,
    )


async def test_native_intake_commits_the_explicit_binding_and_safe_receipt_projection(lineage, repositories):
    from dataclasses import asdict

    from flycanon.core.services.sources.lineage.dtos import DocumentScope, SourcePublicationBinding
    from flycanon.core.services.sources.lineage.ports import LineageQuery
    from flycanon.interfaces.dtos.source import SubmitSourceRequest

    intake = intake_fixture(lineage, repositories)
    binding = SourcePublicationBinding(attempt_id="attempt", descriptor_sha256="a" * 64)
    source = await intake.submit(
        request=SubmitSourceRequest(),
        content=b"raw",
        tenant_id="t",
        workspace_id="w",
        actor="actor",
        filename="one.txt",
        logical_source_key="source",
        operation_id="upload:source",
        source_publication=binding,
    )
    scope = DocumentScope("t", "w", "actor")
    async with lineage.repository.read() as unit:
        receipt = await unit.first(
            LineageQuery(
                "version",
                scope,
                source_id=source.id,
                equal={"operation_id": "upload:source"},
                projection="intake_receipt",
            )
        )
    assert receipt["source_publication_json"] == asdict(binding)
    assert "filename" not in receipt and "media_type" not in receipt
    assert await lineage.committed(scope, source.id, receipt["id"]) is not None


async def test_source_publication_binding_cannot_enter_unversioned_intake(lineage, repositories):
    from flycanon.core.services.sources.lineage.dtos import SourcePublicationBinding
    from flycanon.interfaces.dtos.source import SubmitSourceRequest

    intake = intake_fixture(lineage, repositories)
    with pytest.raises(ValueError, match="versioned source"):
        await intake.submit(
            request=SubmitSourceRequest(), content=b"raw", tenant_id="t", workspace_id="w",
            actor="actor", filename="one.txt",
            source_publication=SourcePublicationBinding("attempt", "a" * 64),
        )


async def test_retry_of_failed_admission_after_another_commit_stops_before_normalizer_and_embedding(
    lineage, repositories
):
    from pyfly.kernel import ConflictException

    from flycanon.core.services.sources.lineage.dtos import DocumentScope
    from flycanon.interfaces.dtos.source import SubmitSourceRequest

    intake = intake_fixture(lineage, repositories)
    first = await submit(intake)
    previous = await lineage.head(DocumentScope("t", "w", "actor"), first.id)
    arguments = dict(
        source_id=first.id,
        request=SubmitSourceRequest(),
        content=b"new original",
        tenant_id="t",
        workspace_id="w",
        actor="actor",
        filename="one.txt",
        logical_source_key="doc1",
        expected_source_version_id=previous["version_id"],
        expected_extraction_id=previous["extraction_id"],
    )
    intake._binary_normalizer.normalise.side_effect = RuntimeError("controlled failure")
    with pytest.raises(RuntimeError):
        await intake.replace(**arguments, operation_id="failed-operation")
    intake._binary_normalizer.normalise.side_effect = None
    await intake.replace(**arguments, operation_id="winning-operation")
    calls = (intake._binary_normalizer.normalise.await_count, intake._embeddings.embed.await_count)
    with pytest.raises(ConflictException) as failure:
        await intake.replace(**arguments, operation_id="failed-operation")
    assert failure.value.code == "DOCUMENT_VERSION_CONFLICT"
    assert (intake._binary_normalizer.normalise.await_count, intake._embeddings.embed.await_count) == calls


async def test_strict_intake_admits_before_normalizer_and_never_aliases_normalized_content(
    lineage, repositories, session_factory
):
    from flycanon.models.entities.source_lineage import source_versions

    intake = intake_fixture(lineage, repositories)
    original = intake._binary_normalizer.normalise.side_effect

    async def normalize(*args, **kwargs):
        async with session_factory() as session:
            assert (await session.execute(select(source_versions))).mappings().all()
        return intake._binary_normalizer.normalise.return_value

    intake._binary_normalizer.normalise.side_effect = normalize
    first = await submit(intake)
    second = await submit(intake, b"another original", "doc2", "upload2")
    assert first.id != second.id
    assert first.content_sha256 == second.content_sha256
    assert original is None


async def test_replace_preserves_old_immutable_bytes_sections_and_chunks(lineage, repositories):
    from flycanon.core.services.sources.lineage.dtos import DocumentScope
    from flycanon.interfaces.dtos.source import SubmitSourceRequest

    scope = DocumentScope("t", "w", "actor")
    intake = intake_fixture(lineage, repositories)
    first = await submit(intake)
    old = dict(await lineage.head(scope, first.id))
    from pyfly.agentic.content.binary import BinaryArtifact

    intake._binary_normalizer.normalise.return_value = [
        BinaryArtifact(bytes=b"new normalized", media_type="text/plain", kind="text", filename="one.txt")
    ]
    updated = await intake.replace(
        source_id=first.id,
        request=SubmitSourceRequest(),
        content=b"new raw",
        tenant_id="t",
        workspace_id="w",
        actor="actor",
        logical_source_key="doc1",
        operation_id="replace1",
        expected_source_version_id=old["version_id"],
        expected_extraction_id=old["extraction_id"],
    )
    current = await lineage.head(scope, first.id)
    assert updated.id == first.id and current["extraction_id"] != old["extraction_id"]
    assert (
        await lineage.original(scope, first.id, old["version_id"], max_bytes=100)
    ).content == b"raw original"
    parts = await lineage.parts(scope, first.id, old["extraction_id"])
    assert any(part["kind"] == "section" and part["text"] == "normalized text" for part in parts.items)
    assert any(part["kind"] == "chunk" and part["text"] == "normalized text" for part in parts.items)


@pytest.mark.parametrize("failure", ["normalizer", "embedding", "index", "authority"])
async def test_failed_processing_or_promotion_preserves_exact_old_head_and_projection(
    lineage, repositories, failure
):
    from unittest.mock import AsyncMock

    from flycanon.core.services.sources.lineage.dtos import DocumentScope
    from flycanon.interfaces.dtos.source import SubmitSourceRequest

    scope = DocumentScope("t", "w", "actor")
    intake = intake_fixture(lineage, repositories)
    first = await submit(intake)
    old = dict(await lineage.head(scope, first.id))
    old_parts = await lineage.parts(scope, first.id, old["extraction_id"])
    callback = None
    if failure == "normalizer":
        intake._binary_normalizer.normalise.side_effect = RuntimeError("controlled failure")
    elif failure == "embedding":
        intake._embeddings.embed.side_effect = RuntimeError("controlled failure")
    elif failure == "index":
        intake._indexer.replace_for_source.side_effect = RuntimeError("controlled failure")
    else:
        callback = AsyncMock(side_effect=RuntimeError("controlled failure"))
    with pytest.raises(RuntimeError, match="controlled failure"):
        await intake.replace(
            source_id=first.id,
            request=SubmitSourceRequest(),
            content=b"new raw",
            tenant_id="t",
            workspace_id="w",
            actor="actor",
            logical_source_key="doc1",
            operation_id="replace1",
            expected_source_version_id=old["version_id"],
            expected_extraction_id=old["extraction_id"],
            authorize_commit=callback,
        )
    assert dict(await lineage.head(scope, first.id)) == old
    current = await repositories["source"].get(first.id, tenant_id="t", workspace_id="w")
    assert current.metadata_json["_source_lineage"]["extraction_id"] == old["extraction_id"]
    assert (await lineage.parts(scope, first.id, old["extraction_id"])).items == old_parts.items
    assert len((await lineage.history(scope, first.id)).items) == 2  # attempted raw admission remains durable


async def test_same_byte_reingest_changes_extraction_and_stale_extraction_cas_is_rejected(
    lineage, repositories
):
    from pyfly.kernel import ConflictException

    from flycanon.core.services.sources.lineage.dtos import DocumentScope
    from flycanon.interfaces.dtos.source import SubmitSourceRequest

    scope = DocumentScope("t", "w", "actor")
    intake = intake_fixture(lineage, repositories)
    first = await submit(intake)
    old = dict(await lineage.head(scope, first.id))
    kwargs = dict(
        source_id=first.id,
        request=SubmitSourceRequest(),
        content=b"raw original",
        tenant_id="t",
        workspace_id="w",
        actor="actor",
        logical_source_key="doc1",
        expected_source_version_id=old["version_id"],
        expected_extraction_id=old["extraction_id"],
    )
    await intake.replace(**kwargs, operation_id="reingest1")
    new = await lineage.head(scope, first.id)
    assert new["extraction_id"] != old["extraction_id"]
    with pytest.raises(ConflictException, match="extraction changed"):
        await intake.replace(**kwargs, operation_id="stale-reingest")


async def test_strict_storage_failure_makes_zero_normalizer_calls(lineage, repositories):
    from unittest.mock import AsyncMock

    from pyfly.kernel import ServiceUnavailableException

    intake = intake_fixture(lineage, repositories)
    intake._object_store.put = AsyncMock(side_effect=OSError("controlled storage failure"))
    with pytest.raises(ServiceUnavailableException):
        await submit(intake)
    intake._binary_normalizer.normalise.assert_not_awaited()


async def test_locked_admission_cannot_rebase_authorization_onto_a_newer_extraction(lineage, repositories):
    from pyfly.kernel import ConflictException

    from flycanon.core.services.sources.lineage.dtos import DocumentScope
    from flycanon.interfaces.dtos.source import SubmitSourceRequest

    scope = DocumentScope("t", "w", "actor")
    intake = intake_fixture(lineage, repositories)
    first = await submit(intake)
    old = dict(await lineage.head(scope, first.id))
    await intake.replace(
        source_id=first.id,
        request=SubmitSourceRequest(),
        content=b"new",
        tenant_id="t",
        workspace_id="w",
        actor="actor",
        logical_source_key="doc1",
        operation_id="replacement",
        expected_source_version_id=old["version_id"],
        expected_extraction_id=old["extraction_id"],
    )
    with pytest.raises(ConflictException):
        await lineage.admit(
            scope,
            source_id=first.id,
            logical_key="doc1",
            operation_id="stale-admission",
            content=b"stale",
            filename="one.txt",
            media_type="text/plain",
            expected_source_version_id=old["version_id"],
            expected_extraction_id=old["extraction_id"],
        )


async def test_missing_recorded_pair_fails_before_admission_and_normalizer(lineage, repositories):
    from pyfly.kernel import ConflictException

    from flycanon.core.services.sources.lineage.dtos import DocumentScope
    from flycanon.interfaces.dtos.source import SubmitSourceRequest

    scope = DocumentScope("t", "w", "actor")
    intake = intake_fixture(lineage, repositories)
    first = await submit(intake)
    count = intake._binary_normalizer.normalise.await_count
    with pytest.raises(ConflictException):
        await intake.replace(
            source_id=first.id,
            request=SubmitSourceRequest(),
            content=b"new",
            tenant_id="t",
            workspace_id="w",
            actor="actor",
            logical_source_key="doc1",
            operation_id="unreviewed",
        )
    assert intake._binary_normalizer.normalise.await_count == count
    assert (await lineage.history(scope, first.id)).total == 1


def _versioned_intake(dependencies):
    from flycanon.core.services.sources.intake_runtime import build_intake_components
    from flycanon.core.services.sources.intake_service import IntakeService
    from flycanon.core.services.sources.lineage.pipeline import DocumentLineagePipeline
    from flycanon.core.services.sources.lineage.service import DocumentLineage

    pipeline = DocumentLineagePipeline(
        build_intake_components(**dependencies),
        DocumentLineage(dependencies["source_repository"], dependencies["object_store"]),
    )
    return IntakeService(**dependencies, lineage_pipeline=pipeline, intake_policy=pipeline.components.policy)


async def test_bulk_guard_owns_raw_admission_and_native_commit_but_never_parsing_or_embedding(
    lineage, repositories
):
    from contextlib import asynccontextmanager

    from flycanon.interfaces.dtos.source import SubmitSourceRequest

    intake = intake_fixture(lineage, repositories)
    held = []
    checks = []

    @asynccontextmanager
    async def guard():
        assert not held
        held.append(True)
        try:
            yield
        finally:
            held.pop()

    async def validate_processing():
        assert not held
        checks.append("processing")

    async def validate_publication():
        assert held
        checks.append("publication")

    original = intake._indexer.replace_for_source.side_effect

    async def indexed(**kwargs):
        assert held
        return 1

    intake._indexer.replace_for_source.side_effect = indexed
    source = await intake.submit(
        request=SubmitSourceRequest(),
        content=b"bulk original",
        tenant_id="t",
        workspace_id="w",
        actor="actor",
        filename="one.txt",
        logical_source_key="bulk-doc",
        operation_id="bulk-operation",
        publication_guard=guard,
        validate_processing=validate_processing,
        validate_publication=validate_publication,
    )
    assert (
        source.status == "ingested"
        and checks.count("processing") >= 2
        and checks.count("publication") == 1
        and not held
    )
    assert original is None


async def test_bulk_final_publication_denial_rolls_back_head_and_chunks_but_retains_original(
    lineage, repositories
):
    from contextlib import asynccontextmanager

    from flycanon.core.services.sources.lineage.dtos import DocumentScope
    from flycanon.interfaces.dtos.source import SubmitSourceRequest

    intake = intake_fixture(lineage, repositories)

    @asynccontextmanager
    async def guard():
        yield

    async def deny():
        raise RuntimeError("live generation was revoked before commit")

    with pytest.raises(RuntimeError, match="revoked before commit"):
        await intake.submit(
            request=SubmitSourceRequest(),
            content=b"bulk raw",
            tenant_id="t",
            workspace_id="w",
            actor="actor",
            filename="one.txt",
            logical_source_key="bulk-doc",
            operation_id="bulk-denied",
            publication_guard=guard,
            validate_publication=deny,
        )
    from flycanon.core.services.sources.lineage.ports import LineageQuery

    scope = DocumentScope("t", "w", "actor")
    async with lineage.repository.read() as unit:
        version = await unit.one(LineageQuery("version", scope, equal={"operation_id": "bulk-denied"}))
    head = await lineage.head(scope, version["source_id"])
    assert head["version_id"] is None and head["extraction_id"] is None
    assert await repositories["chunk"].list_for_source(version["source_id"]) == []
    assert (
        await lineage.original(scope, version["source_id"], version["id"], max_bytes=8)
    ).content == b"bulk raw"


async def test_pinned_original_is_reused_without_a_second_durable_copy(lineage, session_factory, tmp_path):
    from flycanon.core.services.sources.lineage.dtos import DocumentScope
    from flycanon.models.entities.source_lineage import source_artifacts

    path = tmp_path / "input"
    path.write_bytes(b"original file")
    reference = await lineage.store.create_file("koinon/t/w/pending/job/original", path)
    scope = DocumentScope("t", "w", "actor")
    admission = await lineage.admit(
        scope,
        logical_key="file",
        operation_id="file-upload",
        content=b"",
        filename="file.txt",
        media_type="text/plain",
        original_reference=reference,
    )
    async with session_factory() as session:
        artifact = (await session.execute(select(source_artifacts))).mappings().one()
    assert artifact["object_key"] == reference.key
    assert artifact["object_reference_json"] == reference.to_dict()
    assert admission.bytes == len(b"original file")
    assert (
        await lineage.original(scope, admission.source_id, admission.version_id, max_bytes=128)
    ).content == b"original file"
    # A later replacement under the same key cannot retarget the retained job or version.
    await lineage.store.put(reference.key, b"changed bytes")
    from koinon_storage.cloud import ObjectIntegrityError

    with pytest.raises(ObjectIntegrityError):
        await lineage.admit(
            scope,
            logical_key="file",
            operation_id="file-upload",
            content=b"",
            filename="file.txt",
            media_type="text/plain",
            original_reference=reference,
        )


async def test_file_intake_promotes_actual_office_text_and_preserves_raw_reference(
    lineage, repositories, tmp_path
):
    import zipfile

    from flycanon.interfaces.dtos.source import SubmitSourceRequest

    path = tmp_path / "source.docx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="urn:w"><w:body><w:p><w:r><w:t>Actual retained document text</w:t></w:r></w:p></w:body></w:document>',
        )
    ref = await lineage.store.create_file("koinon/t/w/pending/job/original", path)
    intake = intake_fixture(lineage, repositories)
    source = await intake.submit_file(
        path=path,
        original_reference=ref,
        request=SubmitSourceRequest(),
        tenant_id="t",
        workspace_id="w",
        actor="actor",
        filename="source.docx",
        logical_source_key="file",
        operation_id="file-upload",
    )
    assert source.status == "ingested" and source.object_store_key == ref.key
    assert source.n_chunks > 0


async def test_native_original_file_copy_is_pinned_and_never_returns_full_original_bytes(lineage, tmp_path):
    from flycanon.core.services.sources.lineage.dtos import DocumentScope

    path = tmp_path / "input"
    path.write_bytes(b"retained original")
    reference = await lineage.store.create_file("koinon/t/w/pending/file/original", path)
    scope = DocumentScope("t", "w", "actor")
    admitted = await lineage.admit(
        scope,
        logical_key="file",
        operation_id="file-copy",
        content=b"",
        filename="retained.bin",
        media_type="application/octet-stream",
        original_reference=reference,
    )
    target = tmp_path / "download"
    receipt = await lineage.copy_original(
        scope, admitted.source_id, admitted.version_id, target, max_bytes=128 * 1024**2
    )
    assert target.read_bytes() == b"retained original" and receipt.bytes == 17
    assert receipt.sha256 == reference.sha256 and not hasattr(receipt, "content")
    with pytest.raises(FileExistsError):
        await lineage.copy_original(
            scope, admitted.source_id, admitted.version_id, target, max_bytes=128 * 1024**2
        )
