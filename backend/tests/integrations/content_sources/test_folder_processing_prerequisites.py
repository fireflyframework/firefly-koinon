# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Folder activation checks the effective embedding assignments used by bulk intake."""

import asyncio
from dataclasses import replace

import psycopg
import pytest
from sqlalchemy import insert, text, update
from test_connection_lifecycle import lifecycle as lifecycle
from test_folder_mapping_service import folder_source as folder_source
from test_folder_readiness_postgres import installed_readiness as installed_readiness
from test_folder_readiness_postgres import readiness_port as readiness_port
from test_mapping_review import review as review
from test_source_migration_postgres import source_database as source_database

from koinon.assistants.entities import Provider
from koinon.catalog.entities import CatalogEntry
from koinon.knowledge.connections.entities import KnowledgeConnection
from koinon.security.authority import primary_authority


def assignment(role, *, workspace=None, enabled=True):
    return {
        "id": f"{workspace or 'default'}-{role}",
        "tenant_id": "retained",
        "workspace_id": workspace,
        "scope_key": workspace or "",
        "domain": role.split(".")[0],
        "role": role,
        "mode": "provider",
        "provider_id": "ingest",
        "model_id": "embedding",
        "dimensions": 768,
        "embedding_fingerprint": "e" * 64,
        "enabled": enabled,
        "created_by": "operator",
        "updated_by": "operator",
    }


@pytest.mark.integration
async def test_workspace_activation_requires_valid_embeddings_for_its_selected_modes(
    source_database, installed_readiness, readiness_port
):
    engine = source_database[2]
    mixed = replace(installed_readiness.requirements, tenant_id="retained", workspace_id="workspace")
    documents = replace(mixed, modes=("document",))
    datasets = replace(mixed, modes=("dataset",))
    with engine.begin() as setup:
        setup.execute(
            insert(CatalogEntry).values(
                id="workspace",
                workspace_id="workspace",
                tenant_id="retained",
                kind="workspace",
                name="Workspace",
                created_by="operator",
            )
        )
        setup.execute(
            insert(Provider).values(
                id="ingest",
                tenant_id="retained",
                name="Ingest",
                kind="ollama",
                base_url="https://unused.invalid",
                model_ids=["embedding"],
                revision=1,
                validated_revision=1,
            )
        )
        setup.execute(insert(KnowledgeConnection).values(**assignment("documents.embedding")))

    assert (await readiness_port.inspect(installed_readiness.requirements)).available
    assert (await readiness_port.inspect(documents)).available
    incomplete = await readiness_port.inspect(mixed)
    assert not incomplete.available
    assert incomplete.missing_roles == ("structured.embedding",)

    with engine.begin() as setup:
        setup.execute(insert(KnowledgeConnection).values(**assignment("structured.embedding")))
    observed = await readiness_port.inspect(mixed)
    assert observed.available
    async with primary_authority(read_only=False):
        assert await readiness_port.hold(mixed, observed.observation_id) == observed
        # The assignment writer takes the tenant row before inserting an override.
        with pytest.raises(psycopg.errors.LockNotAvailable):
            installed_readiness.admin.execute(
                "SELECT id FROM lattice_tenants WHERE id='retained' FOR UPDATE NOWAIT"
            )
        with pytest.raises(psycopg.errors.LockNotAvailable):
            installed_readiness.admin.execute(
                "SELECT id FROM koinon_providers WHERE id='ingest' FOR UPDATE NOWAIT"
            )

    async def admit_after_inspection():
        async with primary_authority(read_only=False):
            return await readiness_port.hold(mixed, observed.observation_id)

    # The writer takes the tenant lock before inserting an override. Admission
    # must not lock its workspace first, or neither transaction can complete.
    async with asyncio.TaskGroup() as tasks, installed_readiness.api.begin() as writer:
        await writer.execute(text("SET LOCAL lock_timeout='500ms'"))
        await writer.execute(text("SELECT id FROM lattice_tenants WHERE id='retained' FOR UPDATE"))
        writer_pid = await writer.scalar(text("SELECT pg_backend_pid()"))
        admission = tasks.create_task(admit_after_inspection())
        async with asyncio.timeout(5):
            while not installed_readiness.admin.execute(
                "SELECT EXISTS (SELECT FROM pg_stat_activity WHERE %s=ANY(pg_blocking_pids(pid)))",
                (writer_pid,),
            ).fetchone()[0]:
                assert not admission.done()
                await asyncio.sleep(0)
        await writer.execute(
            insert(KnowledgeConnection).values(
                **assignment("documents.embedding", workspace="workspace", enabled=False)
            )
        )
    changed = await admission
    assert not changed.available and changed.missing_roles == ("documents.embedding",)
    assert (await readiness_port.inspect(datasets)).available

    with engine.begin() as setup:
        setup.execute(update(Provider).where(Provider.id == "ingest").values(revision=2))
    assert (await readiness_port.inspect(datasets)).missing_roles == ("structured.embedding",)


async def test_review_preserves_preview_and_apply_names_the_missing_role(folder_source):
    from types import SimpleNamespace
    from uuid import uuid4

    from pyfly.kernel import ServiceUnavailableException

    from koinon.integrations.content_sources.mapping_v2_dtos import (
        FolderPolicyReviewInput,
        current_folder_processing,
    )
    from koinon.integrations.content_sources.mapping_v2_service import FolderPolicies
    from koinon.integrations.content_sources.processing_presentation import SourceProcessing
    from koinon.integrations.content_sources.sync_dtos import SourcePolicyApplyInput

    owner, tenant, browser = "issuer|alice", "tenant", "browser-a"
    policies = folder_source.context.get_bean(FolderPolicies)
    current = current_folder_processing(folder_source.context.get_bean(SourceProcessing))
    request = FolderPolicyReviewInput(
        **folder_source.request.model_dump(exclude={"mode", "formats", "root_id", "schema_version"}),
        schema_version=2,
        source_kind="folder",
        root_id="other",
        operation_id=str(uuid4()),
        processing_policy={
            "kind": "by_file_type",
            "routing_revision": current.routing_revision,
            "included_formats": [".pdf", ".xlsx"],
        },
    )

    class DocumentOnlyWorkspace:
        async def inspect(self, required):
            assert required.workspace_id == request.destination.workspace_id
            return SimpleNamespace(
                available=False,
                reason="not_configured",
                observation_id=None,
                missing_roles=("structured.embedding",),
            )

    policies.execution_readiness = DocumentOnlyWorkspace()
    review = await policies.review(owner, tenant, browser, request)
    page = await policies.items(owner, tenant, review.policy_id, browser_session=browser)
    assert {item.resolved_mode for item in page.items} == {"document", "dataset"}
    assert not page.can_apply
    assert page.processing_unavailable_reason == "not_configured"
    assert page.missing_processing_roles == ["structured.embedding"]

    activation = SourcePolicyApplyInput(
        review_id=review.policy_id,
        review_digest=review.review_digest,
        expected_revision=review.result_policy_revision,
        operation_id=str(uuid4()),
    )
    with pytest.raises(ServiceUnavailableException, match=r"structured\.embedding") as denied:
        await policies.apply(owner, tenant, browser, review.mapping_id, activation)
    assert denied.value.code == "SOURCE_PROCESSING_UNAVAILABLE"
