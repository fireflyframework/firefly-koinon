# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Recover an interrupted replacement from the exact retained original."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from test_folder_sync_execution_postgres import (
    claim_native,
    dataset_native,
    document_native,
    next_folder_scan,
)
from test_folder_sync_execution_postgres import (
    empty_listing as empty_listing,
)
from test_folder_sync_execution_postgres import (
    lifecycle as lifecycle,
)
from test_folder_sync_execution_postgres import (
    mixed_intake as mixed_intake,
)
from test_folder_sync_execution_postgres import (
    producer as producer,
)
from test_folder_sync_execution_postgres import (
    review as review,
)
from test_folder_sync_execution_postgres import (
    source_database as source_database,
)
from test_folder_sync_execution_postgres import (
    source_files as source_files,
)
from test_folder_sync_execution_postgres import (
    source_sessions as source_sessions,
)

from koinon.integrations.content_sources.acknowledgement import PostgresAcknowledgements
from koinon.integrations.content_sources.import_entities import SourceImportAttempt
from koinon.integrations.content_sources.mapping_entities import SourceMapping
from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.mapping_v2_service import FolderMappings
from koinon.integrations.content_sources.publication_entities import SourcePublicationBaseline
from koinon.integrations.content_sources.replacement_repository import SqlReplacementAttempts
from koinon.integrations.content_sources.source_publication import SourcePublicationWriter
from koinon.integrations.content_sources.sync_entities import SourceMappingPolicy
from koinon.integrations.content_sources.sync_replacement import SourceReplacements
from koinon.integrations.content_sources.sync_runs import SourceRunRepository
from koinon.knowledge.bulk.retained_repository import SourceOriginalVersion
from koinon.knowledge.content import ContentUpdates
from koinon.security.authority import primary_authority


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed"], indirect=True)
@pytest.mark.parametrize("interruption", ["after_upload", "before_native", "before_acknowledgement"])
async def test_replacement_restart_uses_the_same_held_version_without_requesting_new_bytes(
    mixed_intake, source_database, tmp_path, monkeypatch, managed_originals, minio, interruption
):
    value = mixed_intake.producer
    checked_attempts = set()
    expected_attempts = set()
    original_writer = value.writer

    class CheckedLocations:
        def locate(self, admission, receipt, domains, structured_operations):
            location = original_writer.publication_locations.locate(
                admission, receipt, domains, structured_operations
            )

            async def require_shared_database():
                await location.require_shared_database()
                checked_attempts.add((admission.run_id, receipt.source_attempt_id))

            return SimpleNamespace(require_shared_database=require_shared_database)

    value.writer = SourcePublicationWriter(
        original_writer.intake,
        original_writer.authority,
        original_writer.mappings,
        original_writer.lineage,
        locations=CheckedLocations(),
        acknowledgements=PostgresAcknowledgements(),
    )
    document = None
    for _ in range(2):
        current = await claim_native(mixed_intake)
        if current.lease.mode == "document":
            native, _, _ = await document_native(current, source_database, tmp_path)
            document = native
        else:
            native, _, _ = await dataset_native(current, source_database, tmp_path, monkeypatch)
        native.retained = SimpleNamespace(get=managed_originals)
        receipt = await native.execute(current.lease, current.content)
        await native.acknowledge(current.lease, receipt)
        expected_attempts.add((value.admission.run_id, receipt.source_attempt_id))
    mappings = value.review.context.get_bean(FolderMappings)
    async with primary_authority():
        session = value.guard._require_session()
        mapping = await session.get(SourceMapping, value.admission.mapping_id)
        policy = await session.get(SourceMappingPolicy, value.execution.policy_id)
    capture = await mappings.remote_capture(value.admission.owner, value.admission.tenant_id, mapping, policy)
    async with primary_authority(read_only=False):
        await value.writer.authority.source_destination(value.admission)
        session = value.guard._require_session()
        assert await SourceRunRepository(session=session).finish(value.execution, capture=capture)
    value.changed["version"] = "v2"
    run, pins = await next_folder_scan(mixed_intake)
    admission = replace(value.admission, run_id=run.run_id, items=(pins[0],))

    def worker(originals):
        return SourceReplacements(
            SqlReplacementAttempts(
                value.writer,
                value.review.context.get_bean(SourceMappings),
                SimpleNamespace(get=lambda: ContentUpdates(document.facade())),
                SimpleNamespace(get=lambda: mixed_intake.files),
                retained=SimpleNamespace(get=lambda: originals),
            )
        )

    originals = managed_originals()
    settings = originals.resource.settings

    def versions():
        rows = minio[0].list_object_versions(Bucket=settings.s3_bucket, Prefix=settings.s3_prefix + "/")
        return {(row["Key"], row["VersionId"]) for row in rows.get("Versions", ())}

    initial_versions = versions()

    async def interrupt(*args, **kwargs):
        raise RuntimeError("worker interrupted")

    with monkeypatch.context() as interrupted:
        if interruption == "after_upload":
            interrupted.setattr(originals.ledger, "bind", interrupt)
        elif interruption == "before_native":
            interrupted.setattr(document.facade().domains, "replace_document", interrupt)
        else:
            interrupted.setattr(originals, "verify", interrupt)
        with pytest.raises(RuntimeError, match="worker interrupted"):
            await worker(originals).execute(admission, run)
    created = versions() - initial_versions
    assert len(created) == 1

    async with primary_authority():
        session = value.guard._require_session()
        attempt = (
            await session.scalars(
                select(SourceImportAttempt).where(SourceImportAttempt.content_operation_id.is_not(None))
            )
        ).one()
        version = await session.get(SourceOriginalVersion, attempt.id)
        if interruption == "after_upload":
            assert version is None
        else:
            assert (version.key, version.version_id) in created
        assert (await session.get(SourcePublicationBaseline, attempt.id)).acknowledgement_json is None

    # Metadata and permission checks still work; the provider no longer serves the old payload.
    del value.contents["file"]
    result = await worker(managed_originals()).execute(admission, run)
    assert result.outcome == "acknowledged" and result.attempt_id == attempt.id
    assert checked_attempts == expected_attempts | {(run.run_id, result.attempt_id)}
    async with primary_authority():
        session = value.guard._require_session()
        latest = await session.get(SourceOriginalVersion, attempt.id)
        header = await session.get(SourcePublicationBaseline, attempt.id)
        assert (latest.key, latest.version_id) in created
        assert header.acknowledgement_json["native_receipt"]["sha256"] == attempt.sha256
    assert versions() == initial_versions | created
