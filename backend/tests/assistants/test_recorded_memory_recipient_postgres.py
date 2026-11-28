# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A signed share recipient reads retained evidence using the deployed API database role."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx
import jwt
import pytest
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from sqlalchemy import event, select, update

from koinon.answers.contexts import context_hash
from koinon.answers.receipts import AnswerRelease, digest
from koinon.app import create_application
from koinon.assistants.entities import ToolResult
from koinon.assistants.memory.egress_dtos import MemoryEgressBinding
from koinon.assistants.memory.entities import ChatMemoryManifest
from koinon.catalog.entities import Membership
from koinon.catalog.service import CatalogService
from koinon.evidence.controllers import EvidenceController
from koinon.evidence.entities import EvidenceReview
from koinon.knowledge.document_history.dtos import DocumentPartContent
from koinon.security.authority import primary_authority
from koinon.security.oidc import IdentityTokenValidator
from koinon.sharing.entities import ConversationShare
from koinon.sharing.recorded_bindings import save_with_originals
from koinon.sharing.repositories import ConversationShareRepository
from tests.assistants.test_recorded_memory_active import publish_active_memory
from tests.assistants.test_recorded_memory_composition import product_api_values, publish_recorded_answer
from tests.integrations.content_sources.test_source_migration_postgres import process_role_urls
from tests.integrations.content_sources.test_source_migration_postgres import (
    source_database as source_database,
)
from tests.security.test_identity import ISSUER, KEY, token

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def retained_share(context, database, case, *, consent, creator=None, origins=(), other=None):
    ids = case.ids
    now = datetime.now(UTC)
    owner = "issuer|owner"
    with database.engine.begin() as conn:
        messages, bindings = [], []
        for selected in (case.ids, other.ids) if other else (case.ids,):
            rows = conn.execute(
                select(ToolResult.id, ToolResult.kind, ToolResult.payload).where(
                    ToolResult.run_id == selected["run"]
                )
            ).all()
            manifest = conn.scalar(
                select(ChatMemoryManifest.manifest_sha256).where(
                    ChatMemoryManifest.generation_id == selected["generation"]
                )
            )
            binding = MemoryEgressBinding(
                run_id=selected["run"],
                generation_id=selected["generation"],
                manifest_sha256=manifest,
                results=[
                    {"id": row.id, "sha256": digest({"kind": row.kind, "payload": row.payload})}
                    for row in rows
                ],
            )
            message = {
                "id": selected["message"],
                "role": "assistant",
                "text": "Answer",
                "source_ids": ["source-a"],
                "result_ids": [selected["pin"]],
                "private_derived": False,
            }
            messages.append(message)
            bindings.append(binding)
        snapshot = {
            "owner_subject": owner,
            "tenant_id": ids["tenant"],
            "thread_id": ids["thread"],
            "messages": messages,
            "memory_transfer_consented": consent,
            "originating_token_ids": list(origins),
            "memory_bindings": [binding.model_dump(mode="json") for binding in bindings],
        }
        review = EvidenceReview(
            id=uuid4().hex,
            kind="share",
            title="Answer",
            tenant_id=ids["tenant"],
            owner_subject=owner,
            creator_token_id=creator,
            request_json={},
            manifest_json=case.payload["source_manifest"]["sources"],
            snapshot_json=snapshot,
            revision=digest(snapshot),
            created_at=now,
            consumed_at=now,
            expires_at=now + timedelta(hours=1),
        )
        conn.execute(
            EvidenceReview.__table__.insert().values(
                **{column.name: getattr(review, column.name) for column in EvidenceReview.__table__.columns}
            )
        )
    share = ConversationShare(
        id=uuid4().hex,
        review_id=review.id,
        owner_subject=owner,
        tenant_id=ids["tenant"],
        created_at=now,
        expires_at=review.expires_at,
    )
    async with primary_authority(read_only=False):
        session = context.get_bean(ConversationShareRepository)._require_session()
        await save_with_originals(
            session,
            share,
            review,
            SimpleNamespace(
                thread_id=ids["thread"],
                messages=[SimpleNamespace(**message) for message in messages],
                memory_bindings=bindings,
            ),
        )
    return {
        "kind": "share",
        "reader_source_connections": None,
        "share_id": share.id,
        "expected_revision": review.revision,
        "message_ids": [message["id"] for message in messages],
    }


def bind_source(db, case, ref):
    case.payload.update(
        asset_ids=[ref["asset_id"]], source_manifest={"version": 1, "complete": True, "sources": [ref]}
    )
    receipt = AnswerRelease.model_validate(
        {
            **case.release["release"],
            "source_refs": [ref],
            "result_pins": [
                {"id": case.ids["pin"], "sha256": digest({"kind": "search", "payload": case.payload})}
            ],
        }
    )
    material = receipt.model_dump(mode="json")
    seal = digest(material)
    case.release.update(release=material, seal_sha256=seal, context_sha256=context_hash(seal, 0))
    with db.engine.begin() as conn:
        conn.execute(update(ToolResult).where(ToolResult.id == case.ids["pin"]).values(payload=case.payload))


def publish_second_answer(db, case, worker_url):
    import psycopg
    from psycopg.types.json import Jsonb

    from tests.answers.test_release_proof_postgres import publish, seed

    other = seed(db, conversation=case)
    bind_source(db, other, case.payload["source_manifest"]["sources"][0])
    with psycopg.connect(
        worker_url.set(drivername="postgresql").render_as_string(hide_password=False)
    ) as worker:
        worker.execute("SELECT koinon_prepare_memory_publication(%s,'worker',1)", (other.ids["run"],))
        publish(db, other, connection=worker)
        original = worker.execute(
            "SELECT koinon_prepare_release_memory(%s,NULL,NULL,NULL,'worker',1)", (other.ids["release"],)
        ).fetchone()[0]
        worker.execute(
            "SELECT koinon_publish_release_memory(%s,NULL,NULL,NULL,'worker',1)", (Jsonb(original),)
        )
    return other


async def prepare_active_document(context, db, case, previous):
    """Give the active worker fixture one genuine canonical document and one native occurrence."""
    from hashlib import sha256

    catalog = context.get_bean(CatalogService)
    parent = None
    for kind in ("workspace", "project", "collection", "source", "document"):
        parent = await catalog.create(
            "issuer|owner", case.ids["tenant"], kind=kind, name=kind, parent_id=parent.id if parent else None
        )
        if kind == "source":
            source_id = parent.id
    text = "A paragraph retained with active memory."
    checksum = sha256(text.encode()).hexdigest()
    ref = {
        **case.payload["source_manifest"]["sources"][0],
        "asset_id": parent.id,
        "source_id": source_id,
        "source_part_sha256": checksum,
        "used_revision": "source-part-sha256:" + checksum,
    }
    bind_source(db, case, ref)
    with db.engine.begin() as conn:
        conn.execute(
            update(ToolResult)
            .where(ToolResult.id == previous.ids["pin"])
            .values(payload={"asset_ids": [parent.id], "generation_id": previous.ids["generation"]})
        )
    case.part = DocumentPartContent(
        document_id=parent.id,
        catalog_source_id=source_id,
        native_source_id="native-test-source",
        source_version_id=ref["source_version_id"],
        extraction_id=ref["extraction_id"],
        source_part_id=ref["source_part_id"],
        kind="chunk",
        sha256=checksum,
        text=text,
        recorded_page=1,
        page_basis="recorded_loader",
        raw_sha256=checksum,
        normalized_sha256=checksum,
        input_sha256=checksum,
    )


async def store_document(context, database, case, part, *, version_writer=None):
    from flycanon.core.services.sources.lineage.service import DocumentLineage
    from flycanon.models.entities.source import SourceRow
    from flycanon.models.entities.source_lineage import (
        source_artifacts,
        source_events,
        source_extractions,
        source_heads,
        source_parts,
        source_versions,
    )
    from flycanon.models.entities.workspace import Workspace

    from koinon.knowledge.service import KnowledgeFacade

    tenant = case.ids["tenant"]
    catalog = context.get_bean(CatalogService)
    knowledge = context.get_bean(KnowledgeFacade)
    document = await catalog.get("issuer|owner", tenant, part.document_id)
    workspace = await catalog.get("issuer|owner", tenant, document.workspace_id)
    native_workspace = str(uuid4())
    await knowledge._bind("issuer|owner", tenant, workspace, "canon", native_workspace, native_workspace)
    await knowledge._bind("issuer|owner", tenant, document, "canon", part.native_source_id, native_workspace)
    scope = dict(tenant_id=tenant, workspace_id=native_workspace, source_id=part.native_source_id)
    data = part.text.encode()
    artifacts = {role: str(uuid4()) for role in ("raw", "normalized")}
    lineage = context.get_bean(DocumentLineage)
    writer = DocumentLineage(lineage.sources, version_writer, lineage.repository) if version_writer else None
    references = {}
    for identifier in artifacts.values():
        if writer is None:
            await lineage.store.put(identifier, data)
        else:
            artifact = {"object_key": identifier, "bytes": len(data), "sha256": part.sha256}
            await writer._write_artifact(artifact, data, "text/plain")
            await writer._verified(artifact, len(data), read_content=False)
            references[identifier] = artifact["object_reference_json"]
    with database.engine.begin() as conn:
        conn.execute(Workspace.__table__.insert().values(id=native_workspace, tenant_id=tenant, name="Test"))
        conn.execute(
            SourceRow.__table__.insert().values(
                id=part.native_source_id,
                tenant_id=tenant,
                workspace_id=native_workspace,
                kind="text",
                status="ingested",
                filename="Test.txt",
                content_sha256=part.sha256,
                content_bytes=len(data),
            )
        )
        for role, identifier in artifacts.items():
            conn.execute(
                source_artifacts.insert().values(
                    **scope,
                    id=identifier,
                    role=role,
                    sha256=part.sha256,
                    bytes=len(data),
                    object_key=identifier,
                    **({"object_reference_json": references[identifier]} if version_writer else {}),
                )
            )
        conn.execute(
            source_versions.insert().values(
                **scope,
                id=part.source_version_id,
                artifact_id=artifacts["raw"],
                logical_key="source",
                operation_id="upload",
                filename="Test.txt",
                actor="issuer|owner",
                media_type="text/plain",
            )
        )
        conn.execute(
            source_extractions.insert().values(
                **scope,
                id=part.extraction_id,
                version_id=part.source_version_id,
                purpose="ingestion",
                normalized_artifact_id=artifacts["normalized"],
                implementation={},
                coverage="complete",
                projection={},
            )
        )
        conn.execute(
            source_parts.insert().values(
                **scope,
                id=part.source_part_id,
                extraction_id=part.extraction_id,
                kind="chunk",
                ordinal=1,
                artifact_id=artifacts["normalized"],
                text=part.text,
                sha256=part.sha256,
                page=1,
                projection_chunk_id="chunk",
                offset_basis="recorded_loader",
            )
        )
        conn.execute(
            source_events.insert().values(
                **scope,
                id=str(uuid4()),
                version_id=part.source_version_id,
                extraction_id=part.extraction_id,
                status="committed",
            )
        )
        if version_writer is not None:
            conn.execute(
                source_heads.insert().values(
                    **scope,
                    logical_key="source",
                    version_id=part.source_version_id,
                    extraction_id=part.extraction_id,
                )
            )


@pytest.mark.parametrize(
    ("remembered", "change"),
    [
        (False, "reader"),
        (False, "multiple"),
        (True, "owner"),
        (False, "share"),
        (True, "creator"),
        (False, "origin"),
        (False, "unrelated-origin"),
        (False, "reader-role"),
        (True, "private-attachment"),
        (True, "active"),
    ],
)
async def test_signed_recipient_requires_current_authority_through_final_read(
    source_database, tmp_path, monkeypatch, remembered, change
):
    monkeypatch.setenv("FLYQUERY_OBJECT_STORE_BASE", str(tmp_path / "structured"))
    with process_role_urls(source_database[0], tmp_path, monkeypatch) as roles:
        monkeypatch.setenv("FLYCANON_OBJECT_STORE_LOCALFS_ROOT", str(tmp_path / "objects"))
        config = product_api_values(roles)
        config["koinon"]["security"].update(
            issuer=ISSUER, jwks_uri=ISSUER + "/keys", api_audience="koinon-api"
        )
        key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
        key.update(kid="test-key", use="sig", alg="RS256")
        init = IdentityTokenValidator.__init__

        def local_keys(self, uri, **kwargs):
            kwargs["jwks_fetcher"] = lambda uri, **limits: json.dumps({"keys": [key]}).encode()
            init(self, uri, **kwargs)

        monkeypatch.setattr(IdentityTokenValidator, "__init__", local_keys)
        app = create_application(config)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as web,
        ):
            context = app.state.context
            db = SimpleNamespace(engine=source_database[2], url=source_database[0])
            worker_url = roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]
            if change == "active":
                case, _ = await publish_active_memory(
                    context, db, worker_url, prepare_source=prepare_active_document
                )
                part = case.part
            else:
                case, part = await publish_recorded_answer(
                    context,
                    db,
                    roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"],
                    remembered,
                    remembered_attachment=change == "private-attachment",
                )
            await store_document(context, db, case, part)
            from koinon.tokens.entities import PersonalToken

            credential = None
            if change in ("creator", "origin", "unrelated-origin"):
                credential = uuid4().hex
                with db.engine.begin() as conn:
                    conn.execute(
                        PersonalToken.__table__.insert().values(
                            id=credential,
                            tenant_id=case.ids["tenant"],
                            subject="issuer|owner",
                            name="Test credential",
                            prefix="test",
                            token_hash=digest(credential),
                            scopes=["catalog:read", "shares:write"],
                            asset_ids=["another-document"] if change == "unrelated-origin" else None,
                            expires_at=datetime.now(UTC) + timedelta(hours=1),
                        )
                    )
            selection = await retained_share(
                context,
                db,
                case,
                consent=True,
                other=publish_second_answer(db, case, worker_url) if change == "multiple" else None,
                creator=credential if change == "creator" else None,
                origins=(credential,) if change in ("origin", "unrelated-origin") else (),
            )
            endpoint = f"/api/v1/tenants/{case.ids['tenant']}/evidence/recorded-document/read"
            headers = {"Authorization": "Bearer " + token(sub="recipient")}
            body = {"source_reference_id": "source-a", "context": selection}
            recipient = ISSUER + "|recipient"
            reads = []

            async def native_part(actor, tenant, document, version, extraction, identifier):
                assert (actor, tenant, document, version, extraction, identifier) == (
                    recipient,
                    case.ids["tenant"],
                    part.document_id,
                    part.source_version_id,
                    part.extraction_id,
                    part.source_part_id,
                )
                actual = await read_native(actor, tenant, document, version, extraction, identifier)
                reads.append(identifier)
                if len(reads) == 2:
                    with db.engine.begin() as conn:
                        if change in ("creator", "origin", "unrelated-origin"):
                            conn.execute(
                                update(PersonalToken)
                                .where(PersonalToken.id == credential)
                                .values(revoked_at=datetime.now(UTC))
                            )
                        elif change == "share":
                            conn.execute(
                                update(ConversationShare)
                                .where(ConversationShare.id == selection["share_id"])
                                .values(revoked_at=datetime.now(UTC))
                            )
                        else:
                            member = "owner-" + tenant if change == "owner" else "recipient"
                            values = {"role": "operator"} if change == "reader-role" else {"active": False}
                            conn.execute(update(Membership).where(Membership.id == member).values(**values))
                return actual

            reader = context.get_bean(EvidenceController).recorded.get()
            read_native = reader.history.part
            monkeypatch.setattr(reader.history, "part", native_part)
            initial = await web.post(endpoint, headers=headers, json=body)
            assert initial.status_code == 403, initial.text
            assert not reads
            with db.engine.begin() as conn:
                conn.execute(
                    Membership.__table__.insert().values(
                        id="recipient",
                        subject=recipient,
                        tenant_id=case.ids["tenant"],
                        role="admin",
                        active=True,
                    )
                )
            if remembered:
                denied = await retained_share(context, db, case, consent=False)
                response = await web.post(endpoint, headers=headers, json={**body, "context": denied})
                assert response.status_code == 403
                assert not reads
            columns = set()

            def observe_columns(connection, cursor, statement, params, ctx, many):
                if cursor.description:
                    columns.update(item[0] for item in cursor.description)

            engine = context.get_bean(DataSourceRegistry).primary.engine.sync_engine
            event.listen(engine, "after_cursor_execute", observe_columns)
            try:
                result = await web.post(endpoint, headers=headers, json=body)
            finally:
                event.remove(engine, "after_cursor_execute", observe_columns)
            assert not columns & {
                "payload",
                "text",
                "manifest_json",
                "snapshot_json",
                "recorded_binding_originals",
            }
            if change in ("private-attachment", "unrelated-origin"):
                assert result.status_code == 403
                assert not reads
                return
            assert result.status_code == 200, result.text
            assert result.json() == part.model_dump(mode="json")
            stale = await web.post(endpoint, headers=headers, json=body)
            assert stale.status_code == 403
            assert part.text not in stale.text
            assert reads == [part.source_part_id, part.source_part_id]
