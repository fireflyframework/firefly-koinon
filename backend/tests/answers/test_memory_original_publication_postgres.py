# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise original-to-native Memory translation through the isolated maintenance role."""

import json
from inspect import unwrap

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from test_release_proof_postgres import (
    _proof_database,
    claim_coverage,
    insert_release,
    seed,
    seed_memory,
    seed_source_catalog,
)

from koinon.answers.release_backfill import MaintenanceUnit
from koinon.answers.release_proof_dtos import ReleaseProjectionClaim
from koinon.assistants.memory.mappers import digest

pytestmark = pytest.mark.integration


@pytest.fixture
def original_database():
    yield from _proof_database("heads")


async def test_verified_empty_attachment_set_survives_restart(original_database):
    db = original_database
    case = seed(db)
    seed_source_catalog(db, case)
    seed_memory(db, case)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
    await publish(db, case)

    with psycopg.connect(str(db.url)) as owner:
        row = owner.execute(
            "SELECT original_attachment_sha256, jsonb_array_length(links) "
            "FROM koinon_memory_attachment_attestations WHERE release_result_id=%s AND dependency_run_id=%s",
            (case.ids["release"], case.ids["run"]),
        ).fetchone()
        assert row == (digest([]), 0)


def replace_manifest(db, case, body):
    from sqlalchemy import update

    from koinon.assistants.memory.entities import ChatMemoryManifest

    with db.engine.begin() as connection:
        connection.execute(
            update(ChatMemoryManifest)
            .where(ChatMemoryManifest.generation_id == case.ids["generation"])
            .values(manifest_json=body, manifest_sha256=digest(body), folder_id=body.get("folder_id"))
        )


async def publish(db, case, *, new_job=None):
    if new_job is None:
        claim = ReleaseProjectionClaim.model_validate(claim_coverage(db, case))
    else:
        with psycopg.connect(str(db.url.set(username=db.roles["maintenance"]))) as maintenance:
            value = maintenance.execute(
                "SELECT public.koinon_claim_release_coverage(%s,'claim',%s,NULL)",
                (new_job, case.ids["tenant"]),
            ).fetchone()[0]
            claim = ReleaseProjectionClaim.model_validate(value)
    engine = create_async_engine(
        db.url.set(drivername="postgresql+asyncpg", username=db.roles["maintenance"])
    )
    try:
        async with AsyncSession(engine) as session, session.begin():
            unit = MaintenanceUnit(session)
            (cursor,) = await unit.candidates(claim, limit=1)
            _, outcome = await unit.process(claim, cursor)
            assert outcome in {"projected", "already_present", "provenance_incomplete"}
    finally:
        await engine.dispose()


def compared_originals(owner, case, environment):
    return owner.execute(
        "SELECT memory_origin,memory_attachments FROM public.koinon_matching_memory_originals("
        "jsonb_build_array(public.koinon_stored_release_memory(%s)),%s,%s,%s)",
        (case.ids["release"], environment.deployment, environment.managed, environment.issuer),
    ).fetchone()


@pytest.mark.parametrize("changed_before_publication", [False, True])
async def test_original_authority_requires_original_canonical_equality(
    original_database, monkeypatch, changed_before_publication
):
    from sqlalchemy import select

    from koinon.answers.memory_origin_publication import MemoryOriginEnvironment
    from koinon.assistants.memory.authority_repository import ChatMemoryAuthorityRepository
    from koinon.assistants.memory.dtos import MemoryManifest
    from koinon.assistants.memory.entities import ChatMemoryManifest
    from koinon.corporate_identity.member_projection import membership_rows

    db = original_database
    monkeypatch.setenv("KOINON_OIDC_ISSUER", "https://identity.example.invalid")
    environment = MemoryOriginEnvironment.from_maintenance()
    case = seed(db, value=10.0)
    seed_source_catalog(db, case)
    seed_memory(db, case)
    with db.engine.connect() as connection:
        body = connection.scalar(
            select(ChatMemoryManifest.manifest_json).where(ChatMemoryManifest.run_id == case.ids["run"])
        )
    # The selected manifest must not refer to its own digest.
    for ref in (*body["dependencies"], *body["turns"]):
        ref["generation_id"] = None
    include_authority_fixture(db, case, body)
    value = MemoryManifest.model_validate_json(json.dumps(body))
    engine = create_async_engine(
        db.url.set(drivername="postgresql+asyncpg"),
        connect_args={"server_settings": {"TimeZone": "Asia/Kathmandu"}},
    )
    try:
        async with AsyncSession(engine) as session:
            authority = ChatMemoryAuthorityRepository(session=session)
            # Run the ordinary authority query on the owned session with production membership rows.
            stamps = await unwrap(ChatMemoryAuthorityRepository.observe_bound)(
                authority, (value,), membership_rows(environment.issuer), None, environment.deployment
            )
    finally:
        await engine.dispose()
    body["authority_sha256"] = stamps[value.generation_id].origin_sha256
    replace_manifest(db, case, body)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
        if changed_before_publication:
            owner.execute(
                "UPDATE koinon_chat_threads SET archived_at=now() WHERE id=%s", (case.ids["thread"],)
            )
    await publish(db, case)

    from dataclasses import replace

    proof = await api_comparison(db, case, environment)
    assert proof.memory.state == "manifest_present"
    assert tuple(group.dependency_run_id for group in proof.memory_attachments) == (case.ids["run"],)
    different = await api_comparison(db, case, replace(environment, deployment="e" * 64))
    assert different.memory_origin is None and different.memory_attachments == proof.memory_attachments
    other_issuer = await api_comparison(
        db, case, replace(environment, issuer="https://other.example.invalid")
    )
    assert other_issuer.memory_origin is None
    with psycopg.connect(str(db.url)) as owner:
        origin, groups = compared_originals(owner, case, environment)
        assert len(groups) == 1 and groups[0]["links"] == []
        if changed_before_publication:
            assert origin is None
            assert owner.execute("SELECT count(*) FROM koinon_memory_origin_attestations").fetchone() == (0,)
        else:
            assert origin is not None
            assert origin["original_authority_sha256"] == body["authority_sha256"]
            assert proof.memory_origin is not None
            assert proof.memory_origin.native_material_sha256 == origin["native_material_sha256"]
            owner.execute(
                "UPDATE koinon_chat_threads SET archived_at=now() WHERE id=%s", (case.ids["thread"],)
            )
            assert compared_originals(owner, case, environment)[0] is None
        assert owner.execute("SELECT state FROM koinon_answer_memory_attestations").fetchone() == (
            "manifest_present",
        )
    after = await api_comparison(db, case, environment)
    assert after.memory_origin is None
    assert after.memory_attachments == proof.memory_attachments
    if changed_before_publication:
        with psycopg.connect(str(db.url)) as owner:
            owner.execute(
                "UPDATE koinon_chat_threads SET archived_at=NULL WHERE id=%s", (case.ids["thread"],)
            )
        assert (await api_comparison(db, case, environment)).memory_origin is None
        await publish(db, case, new_job="original-authority-restored")
        restored = await api_comparison(db, case, environment)
        assert restored.memory_origin.original_authority_sha256 == body["authority_sha256"]
        assert restored.memory.native_state_sha256 == proof.memory.native_state_sha256


async def api_comparison(db, case, environment):
    from koinon.answers.recorded_context_repository import RecordedReleaseContext
    from koinon.answers.release_proof_dtos import ReleaseProofRequest
    from koinon.answers.release_proof_repository import AnswerReleaseProofRepository

    req = ReleaseProofRequest(
        tenant_id=case.ids["tenant"],
        owner_subject="issuer|owner",
        thread_id=case.ids["thread"],
        run_id=case.ids["run"],
        message_id=case.ids["message"],
        release_result_id=case.ids["release"],
    )
    engine = create_async_engine(db.url.set(drivername="postgresql+asyncpg", username=db.roles["api"]))
    try:
        async with AsyncSession(engine) as session:
            reader = RecordedReleaseContext(
                AnswerReleaseProofRepository(session=session), lambda: environment
            )
            (proof,) = await reader.compare_context((req,))
            return proof
    finally:
        await engine.dispose()


def test_ordinary_role_has_no_original_capture_privileges(original_database):
    db = original_database
    with psycopg.connect(str(db.url.set(username=db.roles["api"]))) as ordinary:
        privileges = ordinary.execute(
            "SELECT bool_or(has_function_privilege(current_user,p.oid,'EXECUTE')) "
            "FROM pg_proc p WHERE p.proname=ANY(%s)",
            (
                [
                    "koinon_prepare_memory_originals",
                    "koinon_prepare_memory_origin",
                    "koinon_publish_memory_originals",
                    "koinon_original_origin_material",
                    "koinon_matching_memory_originals",
                    "koinon_original_attachment_groups",
                ],
            ),
        ).fetchone()
        assert privileges == (False,)
        for table in ("koinon_memory_attachment_attestations", "koinon_memory_origin_attestations"):
            assert ordinary.execute(
                "SELECT has_table_privilege(current_user,%s,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')", (table,)
            ).fetchone() == (False,)


@pytest.mark.parametrize("incomplete", [False, True])
async def test_attachment_change_invalidates_only_its_original_translation(
    original_database, monkeypatch, incomplete
):
    from dataclasses import asdict
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from koinon.answers.memory_origin_publication import MemoryOriginEnvironment
    from koinon.assistants.memory.entities import ChatMemoryManifest
    from koinon.knowledge.attachments.entities import ChatAttachment, ChatAttachmentLink
    from koinon.knowledge.attachments.mappers import snapshot
    from koinon.knowledge.attachments.ports import AttachmentRef

    db = original_database
    monkeypatch.setenv("KOINON_OIDC_ISSUER", "https://identity.example.invalid")
    environment = MemoryOriginEnvironment.from_maintenance()
    case = seed(db)
    seed_source_catalog(db, case)
    seed_memory(db, case)
    ref = AttachmentRef(
        "attached",
        case.ids["tenant"],
        case.ids["thread"],
        "issuer|owner",
        "b" * 64,
        1,
        "private résumé 🟢.pdf",
        "application/pdf",
        "document",
        73,
        datetime.now(UTC) + timedelta(days=1),
    )
    with db.engine.begin() as owner:
        body = owner.scalar(
            select(ChatMemoryManifest.manifest_json).where(ChatMemoryManifest.run_id == case.ids["run"])
        )
        for dep in (*body["dependencies"], *body["turns"]):
            dep["attachment_sha256"] = digest([asdict(ref)])
        owner.execute(
            ChatAttachment.__table__.insert().values(
                **asdict(ref),
                request_key="attached",
                request_hash="b" * 64,
                status="ready",
            )
        )
        owner.execute(
            ChatAttachmentLink.__table__.insert().values(
                run_id=case.ids["run"],
                attachment_id=ref.id,
                message_id=case.ids["user"],
                tenant_id=ref.tenant_id,
                subject=ref.subject,
                thread_id=ref.thread_id,
                ordinal=0,
                sha256=ref.sha256,
                revision=ref.revision,
                snapshot=snapshot(ref),
            )
        )
    replace_manifest(db, case, body)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
        if incomplete:
            owner.execute(
                "UPDATE koinon_chat_attachment_links SET snapshot=snapshot::jsonb-'expires_at' "
                "WHERE run_id=%s",
                (case.ids["run"],),
            )
    await publish(db, case)
    with psycopg.connect(str(db.url)) as owner:
        origin, groups = compared_originals(owner, case, environment)
        assert origin is None
        if incomplete:
            assert groups == []
            assert owner.execute("SELECT state FROM koinon_answer_memory_attestations").fetchone() == (
                "manifest_present",
            )
            return
        assert len(groups) == 1
        assert groups[0]["original_attachment_sha256"] == digest([asdict(ref)])
        assert groups[0]["links"][0]["attachment_id"] == ref.id
        assert ref.filename not in json.dumps(groups, ensure_ascii=False)
        owner.execute(
            "UPDATE koinon_chat_attachment_links "
            "SET snapshot=jsonb_set(snapshot::jsonb,'{filename}',to_jsonb(%s::text)) "
            "WHERE run_id=%s AND attachment_id=%s",
            ("changed.pdf", case.ids["run"], ref.id),
        )
        assert compared_originals(owner, case, environment)[1] == []
        assert owner.execute("SELECT state FROM koinon_answer_memory_attestations").fetchone() == (
            "manifest_present",
        )


def include_authority_fixture(db, case, body):
    """Exercise the ordinary origin partition with nullable, Unicode and ordered JSON fields."""
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import update

    from koinon.assistants.entities import ChatThread
    from koinon.assistants.history.entities import ChatFolder
    from koinon.authorized_applications.entities import AuthorizedApplication
    from koinon.catalog.entities import Membership
    from koinon.corporate_identity.entities import CorporateGrant, CorporateMapping, CorporateProvider
    from koinon.knowledge.curated.entities import CuratedCatalogState, CuratedSourceRoot
    from koinon.knowledge.entities import DomainBinding
    from koinon.mcp_applications.entities import McpOAuthClientRegistration
    from koinon.organization_chat.entities import OrganizationChatSetting
    from koinon.tokens.entities import PersonalToken

    tenant, actor = case.ids["tenant"], body["subject"]
    asset = case.payload["asset_ids"][0]
    body.update(asset_ids=[asset], folder_id="origin-folder", origin_token_id="auth-credential")
    now = datetime.now(UTC)
    expiry = now + timedelta(days=2)
    scopes = ["workspace:read", "documents:read"]
    with db.engine.begin() as session:
        session.execute(
            ChatFolder.__table__.insert().values(
                id="origin-folder",
                tenant_id=tenant,
                subject=actor,
                name="Plan 🟢",
                scope={"optional": None},
                memory_enabled=True,
            )
        )
        session.execute(
            update(ChatThread).where(ChatThread.id == case.ids["thread"]).values(folder_id="origin-folder")
        )
        session.execute(
            OrganizationChatSetting.__table__.insert().values(
                tenant_id=tenant,
                revision=1,
                updated_by=actor,
                updated_at=now,
                memory_policy_json={"allow_project_memory": True},
            )
        )
        session.execute(
            Membership.__table__.insert().values(
                id="origin-membership",
                subject=actor,
                tenant_id=tenant,
                workspace_id=None,
                role="admin",
            )
        )
        session.execute(
            CorporateProvider.__table__.insert().values(
                id="directory",
                tenant_id=tenant,
                kind="keycloak",
                name="Corporate directory",
                canonical_issuer="https://identity.example.invalid",
                source_key="@realm",
                status="active",
                created_by=actor,
                updated_by=actor,
            )
        )
        session.execute(
            CorporateMapping.__table__.insert().values(
                id="origin-mapping",
                tenant_id=tenant,
                provider_id="directory",
                group_id="consultants",
                group_name="Consultants",
                role="viewer",
                workspace_id=asset,
            )
        )
        session.execute(
            CorporateGrant.__table__.insert().values(
                id="directory-membership",
                tenant_id=tenant,
                provider_id="directory",
                mapping_id="origin-mapping",
                subject=actor,
                external_subject="consultant",
                workspace_id=asset,
                role="viewer",
                policy_revision=1,
                mapping_revision=1,
                observed_at=now,
                expires_at=expiry,
            )
        )
        session.execute(
            DomainBinding.__table__.insert().values(
                id="origin-binding",
                tenant_id=tenant,
                catalog_id=asset,
                workspace_id=asset,
                domain="canon",
                entity_kind="document",
                native_id="origin-document",
                native_workspace_id="origin-workspace",
                details_json={"score": 1.0, "label": "é"},
                created_by=actor,
            )
        )
        session.execute(
            CuratedCatalogState.__table__.insert().values(
                item_id=asset,
                tenant_id=tenant,
                workspace_id=asset,
                native_item_id="curated",
                native_workspace_id="origin-workspace",
                head_version=1,
                head_version_id="origin-version",
                head_operation_id="origin-operation",
                root_count=1,
            )
        )
        session.execute(
            CuratedSourceRoot.__table__.insert().values(
                id="origin-root",
                tenant_id=tenant,
                item_id=asset,
                native_version_id="origin-version",
                source_asset_id=case.payload["asset_ids"][1],
            )
        )
        session.execute(
            McpOAuthClientRegistration.__table__.insert().values(
                id="origin-registration",
                tenant_id=tenant,
                client_id="origin-client",
                name="CLI",
                client_type="public",
                redirect_uris=["http://127.0.0.1/callback"],
                scopes=scopes,
                enabled=True,
                revision=1,
                created_by=actor,
                updated_by=actor,
                created_at=now,
                updated_at=now,
            )
        )
        session.execute(
            AuthorizedApplication.__table__.insert().values(
                id="origin-application",
                subject=actor,
                client_id="origin-client",
                name="Koinon",
                resource="https://example.invalid",
                tenant_id=tenant,
                tenant_name="Consultants",
                workspace_id=asset,
                workspace_name="Projects",
                scopes=scopes,
                client_registration={"optional": None},
                connected_at=now,
                expires_at=expiry,
            )
        )
        session.execute(
            PersonalToken.__table__.insert().values(
                id="auth-credential",
                subject=actor,
                tenant_id=tenant,
                name="original",
                token_hash="a" * 64,
                prefix="local",
                purpose="application",
                authorized_application_id="origin-application",
                scopes=scopes,
                workspace_ids=[asset],
                expires_at=expiry,
            )
        )


@pytest.mark.parametrize("abort", [False, True])
async def test_publisher_commits_original_attachments_with_answer_or_rolls_back(original_database, abort):
    from contextlib import nullcontext

    from pyfly.data.transaction import current_unit_of_work
    from test_release_publication_postgres import worker

    from koinon.answers.release_proofs import current_publication
    from koinon.assistants.entities import ToolResult
    from koinon.assistants.run_sources import run_source_unit

    db = original_database
    case = seed(db, catalog=True)
    seed_memory(db, case)
    async with worker(db) as (assistants, publisher):
        with pytest.raises(RuntimeError, match="simulated interruption") if abort else nullcontext():
            async with run_source_unit(
                assistants,
                case.ids["run"],
                "worker",
                write=True,
                purpose="release_answer",
                proof_publisher=publisher,
            ):
                admission = current_publication()
                release_id = admission.release_id
                session = current_unit_of_work("primary").resource
                session.add(
                    ToolResult(
                        id=release_id, run_id=case.ids["run"], kind="answer_release", payload=case.release
                    )
                )
                await publisher.publish_verified_release(admission, release_id)
                if abort:
                    raise RuntimeError("simulated interruption")
    with psycopg.connect(str(db.url)) as owner:
        for table in (
            "koinon_answer_release_proofs",
            "koinon_answer_memory_attestations",
            "koinon_memory_attachment_attestations",
        ):
            from psycopg import sql

            assert owner.execute(
                sql.SQL("SELECT count(*) FROM {} WHERE release_result_id=%s").format(sql.Identifier(table)),
                (release_id,),
            ).fetchone() == (0 if abort else 1,)
