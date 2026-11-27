# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise share binding originals under the deployed API database grants."""

import json
import re
from contextlib import asynccontextmanager
from copy import deepcopy
from types import SimpleNamespace

import httpx
import jwt
import psycopg
import pytest
from flycanon.models.entities.source import SourceRow
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.kernel import ConflictException, GoneException
from pyfly.security.context_holder import SecurityContextHolder
from sqlalchemy import event, select, update

from koinon.answers.contexts import context_hash
from koinon.answers.receipts import AnswerRelease, digest
from koinon.app import create_application
from koinon.assistants.entities import ChatMessage, ChatRun, ChatThread, ToolResult
from koinon.assistants.memory.dtos import MemoryManifest
from koinon.assistants.memory.entities import ChatMemoryManifest
from koinon.catalog.entities import Membership
from koinon.catalog.errors import AccessDenied
from koinon.catalog.service import CatalogService
from koinon.evidence.entities import EvidenceReview
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.read_repository import SourceReadRepository
from koinon.knowledge.service import KnowledgeFacade
from koinon.organization_chat.dtos import OrganizationMemoryPolicy
from koinon.security.identity import identity_from_request
from koinon.security.oidc import IdentityTokenValidator
from koinon.sharing.controllers import ShareController
from koinon.sharing.dtos import ShareCreate, ShareReviewInput
from koinon.sharing.entities import ConversationShare
from tests.answers.test_release_proof_postgres import insert_release, seed
from tests.integrations.content_sources.test_source_migration_postgres import process_role_urls
from tests.integrations.content_sources.test_source_migration_postgres import (
    source_database as source_database,
)
from tests.operations.test_role_composition import config as api_config
from tests.security.test_identity import ISSUER, KEY, request, token, validator

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def signed(sub):
    verified = validator().to_security_context(token(sub=sub))
    return request(context=verified), verified


@asynccontextmanager
async def deployed(database, tmp_path, monkeypatch):
    monkeypatch.setenv("FLYQUERY_OBJECT_STORE_BASE", str(tmp_path / "structured"))
    with process_role_urls(database[0], tmp_path, monkeypatch) as roles:

        def address(key):
            return roles[key].set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)

        config = api_config()
        config["koinon"]["security"].update(
            issuer=ISSUER, jwks_uri=ISSUER + "/keys", api_audience="koinon-api"
        )
        key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
        key.update(kid="test-key", use="sig", alg="RS256")
        configure_validator = IdentityTokenValidator.__init__

        def local_keys(self, uri, **kwargs):
            kwargs["jwks_fetcher"] = lambda uri, **limits: json.dumps({"keys": [key]}).encode()
            configure_validator(self, uri, **kwargs)

        monkeypatch.setattr(IdentityTokenValidator, "__init__", local_keys)
        config["pyfly"] = {
            "banner": {"mode": "off"},
            "eda": {"provider": "memory"},
            "data": {
                "relational": {
                    "enabled": True,
                    "ddl-auto": "none",
                    "url": address("KOINON_DATABASE_URL"),
                    "datasources": {
                        name.lower(): {"url": address(f"KOINON_{name}_DATABASE_URL"), "ddl-auto": "none"}
                        for name in ("CANON", "CANON_ADMIN", "STRUCTURED", "STRUCTURED_ADMIN")
                    },
                }
            },
        }
        app = create_application(config)
        context = app.state.context
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as web,
        ):
            yield context, roles, web


async def saved_answer(database, context, request, *, with_manifest=True):
    db = SimpleNamespace(engine=database[2], url=database[0])
    case = seed(db)
    ids = case.ids
    owner = identity_from_request(request).subject
    with db.engine.begin() as conn:
        conn.execute(
            ChatThread.__table__.update().where(ChatThread.id == ids["thread"]).values(subject=owner)
        )
        conn.execute(
            Membership.__table__.insert().values(
                id="owner", subject=owner, tenant_id=ids["tenant"], role="admin"
            )
        )
    catalog = context.get_bean(CatalogService)
    parent = None
    for kind in ("workspace", "project", "collection", "source", "document"):
        parent = await catalog.create(
            owner, ids["tenant"], kind=kind, name=kind, parent_id=parent.id if parent else None
        )
        if kind == "workspace":
            workspace = parent
        if kind == "source":
            source_id = parent.id
    ref = dict(case.payload["source_manifest"]["sources"][0], asset_id=parent.id, source_id=source_id)
    knowledge = context.get_bean(KnowledgeFacade)
    from uuid import uuid4

    workspace_id, document_id = str(uuid4()), str(uuid4())
    await knowledge._bind(owner, ids["tenant"], workspace, "canon", workspace_id, workspace_id)
    await knowledge._bind(owner, ids["tenant"], parent, "canon", document_id, workspace_id)
    with db.engine.begin() as conn:
        conn.execute(
            SourceRow.__table__.insert().values(
                id=document_id,
                tenant_id=ids["tenant"],
                workspace_id=workspace_id,
                kind="text",
                status="ingested",
                filename="facts.txt",
                content_sha256="e" * 64,
                content_bytes=8,
            )
        )
    for key in (
        "source_version_id",
        "extraction_id",
        "source_part_id",
        "source_part_sha256",
        "page_basis",
        "recorded_page",
    ):
        ref.pop(key)
    ref["used_revision"] = "document-revision:1"
    case.payload["source_manifest"]["sources"] = [ref]
    case.payload["asset_ids"] = [parent.id]
    case.artifacts[0]["kind"] = "openui"
    release = case.release["release"]
    release["artifacts_sha256"] = digest(case.artifacts)
    release["source_refs"] = [ref]
    release["result_pins"][0]["sha256"] = digest({"kind": "search", "payload": case.payload})
    case.release["release"] = AnswerRelease.model_validate(release).model_dump(mode="json")
    case.release["seal_sha256"] = digest(case.release["release"])
    case.release["context_sha256"] = context_hash(case.release["seal_sha256"], 0)
    memory = MemoryManifest(
        generation_id=ids["generation"],
        run_id=ids["run"],
        thread_id=ids["thread"],
        subject=owner,
        tenant_id=ids["tenant"],
        mode="current_thread",
        scope_sha256=digest({}),
        organization_policy_revision=0,
        effective_policy=OrganizationMemoryPolicy(),
        input_sha256=digest([]),
        created_at=case.now,
    )
    with db.engine.begin() as conn:
        if with_manifest:
            conn.execute(
                ChatMemoryManifest.__table__.insert().values(
                    id="manifest",
                    generation_id=memory.generation_id,
                    run_id=memory.run_id,
                    thread_id=memory.thread_id,
                    subject=owner,
                    tenant_id=ids["tenant"],
                    start_sequence=1,
                    scope_sha256=memory.scope_sha256,
                    created_at=memory.created_at,
                    manifest_json=memory.model_dump(mode="json"),
                    manifest_sha256=digest(memory.model_dump(mode="json")),
                )
            )
        conn.execute(
            ChatMessage.__table__.update()
            .where(ChatMessage.id == ids["message"])
            .values(artifacts=case.artifacts)
        )
        conn.execute(
            ToolResult.__table__.update()
            .where(ToolResult.id == ids["generation"])
            .values(
                payload={
                    "generation": {"start_sequence": 1, "status": "completed" if with_manifest else "started"}
                }
            )
        )
        conn.execute(
            ToolResult.__table__.update().where(ToolResult.id == ids["pin"]).values(payload=case.payload)
        )
    with psycopg.connect(db.url.render_as_string(hide_password=False)) as conn:
        insert_release(conn, case)
    return case


def add_second_answer(database, case):
    """A second reviewed answer on the same thread uses its own generation and pins."""
    original = case.ids
    ids = {
        name: "second-" + original[name]
        for name in ("user", "message", "run", "generation", "pin", "release")
    }
    artifacts = [{"id": ids["pin"], "run_id": ids["run"], "kind": "openui"}]
    payload = {**case.payload, "generation_id": ids["generation"]}
    receipt = deepcopy(case.release["release"])
    receipt.update(
        run_id=ids["run"],
        generation_id=ids["generation"],
        message_id=ids["message"],
        artifacts_sha256=digest(artifacts),
        result_pins=[{"id": ids["pin"], "sha256": digest({"kind": "search", "payload": payload})}],
    )
    seal = digest(receipt)
    with database[2].begin() as db:
        for role in ("user", "message"):
            message = dict(
                db.execute(select(ChatMessage.__table__).where(ChatMessage.id == original[role]))
                .mappings()
                .one()
            )
            if role == "message":
                message["artifacts"] = artifacts
            db.execute(ChatMessage.__table__.insert().values(**{**message, "id": ids[role]}))
        run = dict(
            db.execute(select(ChatRun.__table__).where(ChatRun.id == original["run"])).mappings().one()
        )
        run.update(
            id=ids["run"],
            message_id=ids["message"],
            user_message_id=ids["user"],
            client_request_id=ids["run"],
        )
        db.execute(ChatRun.__table__.insert().values(**run))
        for name, kind, material in (
            ("generation", "generation", {"generation": {"start_sequence": 1, "status": "started"}}),
            ("pin", "search", payload),
            (
                "release",
                "answer_release",
                {
                    "release": receipt,
                    "generation_id": ids["generation"],
                    "reset_sequence": 0,
                    "seal_sha256": seal,
                    "context_sha256": context_hash(seal, 0),
                },
            ),
        ):
            db.execute(
                ToolResult.__table__.insert().values(
                    id=ids[name], kind=kind, run_id=ids["run"], payload=material
                )
            )
    return ids


async def test_signed_create_captures_selected_originals_before_share_release(
    source_database, tmp_path, monkeypatch
):
    owner, security = signed("owner")
    async with deployed(source_database, tmp_path, monkeypatch) as (context, roles, web):
        with SecurityContextHolder.using(security):
            case = await saved_answer(source_database, context, owner)
            ids = case.ids
            api = context.get_bean(ShareController)
            other = add_second_answer(source_database, case)
            selection = ShareReviewInput(
                thread_id=ids["thread"], message_ids=[ids["message"], other["message"]]
            )
            endpoint = f"/api/v1/tenants/{ids['tenant']}/shares"
            owner_headers = {"Authorization": "Bearer " + token(sub="owner")}
            recipient_headers = {"Authorization": "Bearer " + token(sub="recipient")}
            review_response = await web.post(
                endpoint + "/reviews", headers=owner_headers, json=selection.model_dump(mode="json")
            )
            assert review_response.status_code == 201, review_response.text
            review = review_response.json()
            body = ShareCreate(review_id=review["id"], expected_revision=review["revision"])
            created = await web.post(endpoint, headers=owner_headers, json=body.model_dump(mode="json"))
            assert created.status_code == 201, created.text
            share = created.json()
            args = (ids["tenant"], share["id"], [ids["message"]], "source-a", review["revision"])
            selected = ((ids["run"], ids["generation"]),)
            returned_columns = []
            engine = context.get_bean(DataSourceRegistry).primary.engine.sync_engine

            def observe_columns(_connection, cursor, _statement, _args, _context, _many):
                if cursor.description:
                    returned_columns.append({item[0] for item in cursor.description})

            event.listen(engine, "after_cursor_execute", observe_columns)
            try:
                identity = await api.shares.recorded_context(*args, selected_generations=selected)
            finally:
                event.remove(engine, "after_cursor_execute", observe_columns)
            assert any("native" in columns for columns in returned_columns)
            assert not set().union(*returned_columns) & {
                "body",
                "payload",
                "text",
                "manifest_json",
                "snapshot_json",
                "recorded_binding_originals",
            }
            assert re.fullmatch(r"[a-f0-9]{64}", identity.binding_originals_sha256)
            assert {
                pin["id"]
                for binding in json.loads(identity.memory_bindings_json)
                if binding["run_id"] == ids["run"]
                for pin in binding["results"]
            } == {ids["generation"], ids["pin"], ids["release"]}
            with pytest.raises(AccessDenied):
                await api.shares.recorded_context("another-tenant", *args[1:], selected_generations=selected)
            both = (*args[:2], [ids["message"], other["message"]], *args[3:])
            all_pairs = (*selected, (other["run"], other["generation"]))
            combined = await api.shares.recorded_context(*both, selected_generations=all_pairs)
            assert combined.binding_originals_sha256 != identity.binding_originals_sha256
            with source_database[2].begin() as db:
                original_other = db.scalar(select(ToolResult.payload).where(ToolResult.id == other["pin"]))
                db.execute(
                    update(ToolResult)
                    .where(ToolResult.id == other["pin"])
                    .values(payload={**original_other, "number": 11})
                )
            assert (await api.shares.recorded_context(*args, selected_generations=selected)) == identity
            with pytest.raises(AccessDenied):
                await api.shares.recorded_context(*both, selected_generations=all_pairs)
            with pytest.raises(AccessDenied):
                await api.shares.recorded_context(*both, selected_generations=selected)
            with source_database[2].begin() as db:
                db.execute(
                    update(ToolResult).where(ToolResult.id == other["pin"]).values(payload=original_other)
                )
            assert (await api.shares.recorded_context(*args)).binding_originals_sha256 is None
            guest, guest_security = signed("recipient")
            with source_database[2].begin() as db:
                db.execute(
                    Membership.__table__.insert().values(
                        id="recipient",
                        subject=identity_from_request(guest).subject,
                        tenant_id=ids["tenant"],
                        role="viewer",
                    )
                )
            with SecurityContextHolder.using(guest_security):
                response = await web.get(endpoint + "/" + share["id"], headers=recipient_headers)
                assert response.status_code == 200, response.text
                opened = response.json()
                assert opened["messages"][0]["id"] == ids["message"]
                assert "binding_originals_sha256" not in opened["share"]
            with source_database[2].begin() as db:
                db.execute(update(Membership).where(Membership.id == "recipient").values(active=False))
            denied = await web.get(endpoint + "/" + share["id"], headers=recipient_headers)
            assert denied.status_code == 403, denied.text

            # A retained review from before companion issuance stays readable by ordinary sharing.
            with source_database[2].begin() as db:
                original_review = dict(
                    db.execute(select(EvidenceReview.__table__).where(EvidenceReview.id == review["id"]))
                    .mappings()
                    .one()
                )
                db.execute(
                    EvidenceReview.__table__.insert().values(**{**original_review, "id": "legacy-review"})
                )
                original_share = dict(
                    db.execute(select(ConversationShare.__table__).where(ConversationShare.id == share["id"]))
                    .mappings()
                    .one()
                )
                db.execute(
                    ConversationShare.__table__.insert().values(
                        **{**original_share, "id": "legacy-share", "review_id": "legacy-review"}
                    )
                )
            assert (
                json.loads((await api.get(ids["tenant"], "legacy-share", owner)).body)["share"]["id"]
                == "legacy-share"
            )
            with pytest.raises(AccessDenied):
                await api.shares.recorded_context(
                    ids["tenant"], "legacy-share", *args[2:], selected_generations=selected
                )
            api_url = (
                roles["KOINON_DATABASE_URL"]
                .set(drivername="postgresql")
                .render_as_string(hide_password=False)
            )
            with psycopg.connect(api_url) as runtime, pytest.raises(psycopg.errors.CheckViolation):
                runtime.execute(
                    "UPDATE koinon_conversation_shares SET recorded_binding_originals=NULL WHERE id=%s",
                    (share["id"],),
                )

            with psycopg.connect(api_url) as runtime, pytest.raises(psycopg.errors.CheckViolation):
                runtime.execute("DELETE FROM koinon_conversation_shares WHERE id=%s", (share["id"],))

            # A copied review seal cannot be used to insert a different current native pin.
            with psycopg.connect(api_url) as runtime:
                companion = runtime.execute(
                    "SELECT recorded_binding_originals FROM koinon_conversation_shares WHERE id=%s",
                    (share["id"],),
                ).fetchone()[0]
                companion["share"] = "forged"
                release_pin = next(
                    p for b in companion["bindings"] for p in b["results"] if p[0] == ids["release"]
                )
                assert release_pin[2] == digest({"kind": "answer_release", "payload": case.release})
                assert (
                    release_pin[3]
                    == runtime.execute(
                        "SELECT koinon_release_native_hash('release',"
                        "jsonb_build_array(id,run_id,kind,payload::text)) "
                        "FROM koinon_chat_tool_results WHERE id=%s",
                        (ids["release"],),
                    ).fetchone()[0]
                )
                release_pin[3] = "0" * 64
                with pytest.raises(psycopg.errors.CheckViolation, match="differ from retained members"):
                    runtime.execute(
                        "INSERT INTO koinon_conversation_shares "
                        "(id,review_id,tenant_id,owner_subject,created_at,expires_at,"
                        "recorded_binding_originals) "
                        "SELECT 'forged',review_id,tenant_id,owner_subject,created_at,expires_at,%s::jsonb "
                        "FROM koinon_conversation_shares WHERE id=%s",
                        (json.dumps(companion), share["id"]),
                    )

            # Keep row identifiers unchanged and vary each protected member independently.
            for name in ("pin", "generation"):
                with source_database[2].begin() as db:
                    original = db.scalar(select(ToolResult.payload).where(ToolResult.id == ids[name]))
                    db.execute(
                        update(ToolResult)
                        .where(ToolResult.id == ids[name])
                        .values(payload={**original, "changed": True})
                    )
                with pytest.raises(AccessDenied):
                    await api.shares.recorded_context(*args, selected_generations=selected)
                with source_database[2].begin() as db:
                    db.execute(update(ToolResult).where(ToolResult.id == ids[name]).values(payload=original))
            with source_database[2].begin() as db:
                db.execute(
                    ToolResult.__table__.insert().values(
                        id="extra",
                        run_id=ids["run"],
                        kind="search",
                        payload={"generation_id": ids["generation"]},
                    )
                )
            with pytest.raises(AccessDenied):
                await api.shares.recorded_context(*args, selected_generations=selected)
            with source_database[2].begin() as db:
                db.execute(ToolResult.__table__.delete().where(ToolResult.id == "extra"))
            assert (await api.shares.recorded_context(*args, selected_generations=selected)) == identity
            # Older retained permission to the same document never admits a new private attachment.
            with source_database[2].begin() as db:
                db.execute(update(Membership).where(Membership.id == "recipient").values(active=True))
                db.execute(
                    ToolResult.__table__.insert().values(
                        id="private-attachment",
                        run_id=ids["run"],
                        kind="attachment",
                        payload={"generation_id": ids["generation"]},
                    )
                )
            with pytest.raises(ConflictException) as denied:
                await api.review(ids["tenant"], selection, owner)
            assert denied.value.code == "PRIVATE_ATTACHMENT_SHARE_BLOCKED"
            with SecurityContextHolder.using(guest_security), pytest.raises(AccessDenied):
                await api.shares.recorded_context(*args, selected_generations=selected)
            revoked = await web.delete(endpoint + "/" + share["id"], headers=owner_headers)
            assert revoked.status_code == 204, revoked.text
            with pytest.raises(GoneException):
                await api.shares.recorded_context(*args, selected_generations=selected)


async def test_changed_original_rolls_back_review_consumption_and_allows_retry(
    source_database, tmp_path, monkeypatch
):
    owner, security = signed("owner")
    async with deployed(source_database, tmp_path, monkeypatch) as (context, _roles, _web):
        with SecurityContextHolder.using(security):
            case = await saved_answer(source_database, context, owner, with_manifest=False)
            ids = case.ids
            api = context.get_bean(ShareController)
            selection = ShareReviewInput(thread_id=ids["thread"], message_ids=[ids["message"]])
            review = json.loads((await api.review(ids["tenant"], selection, owner)).body)
            body = ShareCreate(review_id=review["id"], expected_revision=review["revision"])
            original_claim = api.shares.reviews.claim_local

            async def change_after_claim(*args, **kwargs):
                row = await original_claim(*args, **kwargs)
                changed = deepcopy(row.snapshot_json)
                release_pin = next(
                    pin
                    for binding in changed["memory_bindings"]
                    for pin in binding["results"]
                    if pin["id"] == ids["release"]
                )
                release_pin["sha256"] = "0" * 64
                row.snapshot_json = changed
                return row

            with monkeypatch.context() as fault:
                fault.setattr(api.shares.reviews, "claim_local", change_after_claim)
                with pytest.raises(AccessDenied):
                    await api.create(ids["tenant"], body, owner)
            with source_database[2].begin() as db:
                assert (
                    db.scalar(select(EvidenceReview.consumed_at).where(EvidenceReview.id == review["id"]))
                    is None
                )
                assert db.execute(select(ConversationShare.id)).all() == []
            created = json.loads((await api.create(ids["tenant"], body, owner)).body)
            assert created["status"] == "active"
            args = (ids["tenant"], created["id"], [ids["message"]], "source-a", review["revision"])
            selected = ((ids["run"], ids["generation"]),)
            assert (
                await api.shares.recorded_context(*args, selected_generations=selected)
            ).binding_originals_sha256
            with source_database[2].begin() as db:
                db.execute(
                    ChatMemoryManifest.__table__.insert().values(
                        id="restricted-manifest",
                        generation_id=ids["generation"],
                        run_id=ids["run"],
                        thread_id=ids["thread"],
                        subject=identity_from_request(owner).subject,
                        tenant_id=ids["tenant"],
                        start_sequence=1,
                        scope_sha256=digest({}),
                        created_at=case.now,
                        manifest_sha256=digest({}),
                        manifest_json={},
                    )
                )
                db.exec_driver_sql("ALTER TABLE koinon_chat_memory_manifests ENABLE ROW LEVEL SECURITY")
            binding = SimpleNamespace(
                run_id=ids["run"], generation_id=ids["generation"], manifest_sha256=None, results=()
            )
            with pytest.raises(SourceError, match="authority_changed"):
                await context.get_bean(SourceReadRepository).memory_references(
                    ids["tenant"], (binding,), identity_from_request(owner).subject
                )
            with pytest.raises(AccessDenied):
                await api.shares.recorded_context(*args, selected_generations=selected)
