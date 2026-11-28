# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""The proof-enabled API can resolve its actual reader using the restricted API database role."""

from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace

import psycopg
import pytest
from psycopg.types.json import Jsonb

from koinon.answers.contexts import context_hash
from koinon.answers.memory_origin_publication import attachment_observations, attachment_verifications
from koinon.answers.receipts import AnswerRelease, digest
from koinon.answers.release_proof_dtos import MemoryIntegrityCapture
from koinon.app import create_application
from koinon.assistants.entities import ToolResult
from koinon.catalog.entities import CatalogEntry, Membership
from koinon.catalog.errors import AccessDenied
from koinon.catalog.service import CatalogService
from koinon.evidence.controllers import EvidenceController
from koinon.evidence.recorded_dtos import RecordedDocumentReadInput
from koinon.knowledge.attachments.entities import ChatAttachment, ChatAttachmentLink
from koinon.knowledge.attachments.mappers import snapshot
from koinon.knowledge.attachments.ports import AttachmentRef
from koinon.knowledge.document_history.dtos import DocumentPartContent
from tests.answers.test_release_proof_postgres import publish, seed, seed_memory
from tests.integrations.content_sources.test_source_migration_postgres import (
    process_role_urls,
)
from tests.integrations.content_sources.test_source_migration_postgres import (
    source_database as source_database,
)
from tests.operations.test_role_composition import config as api_config


def link_private_attachment(database, prior):
    ref = AttachmentRef(
        "private-file",
        prior.ids["tenant"],
        prior.ids["thread"],
        "issuer|owner",
        "b" * 64,
        1,
        "Compte rendu privé.pdf",
        "application/pdf",
        "document",
        73,
        datetime.now(UTC) + timedelta(days=1),
    )
    with database.engine.begin() as conn:
        conn.execute(
            ChatAttachment.__table__.insert().values(
                **asdict(ref), request_key="private-file", request_hash=ref.sha256, status="ready"
            )
        )
        conn.execute(
            ChatAttachmentLink.__table__.insert().values(
                run_id=prior.ids["run"],
                message_id=prior.ids["user"],
                attachment_id=ref.id,
                tenant_id=ref.tenant_id,
                subject=ref.subject,
                thread_id=ref.thread_id,
                ordinal=0,
                sha256=ref.sha256,
                revision=ref.revision,
                snapshot=snapshot(ref),
            )
        )
    return ref


async def publish_recorded_answer(context, database, worker_url, remembered, *, remembered_attachment=False):
    case = seed(database)
    owner, tenant = "issuer|owner", case.ids["tenant"]
    text = "Recorded paragraph checked under the current owner's permission."
    checksum = sha256(text.encode()).hexdigest()
    with database.engine.begin() as connection:
        connection.execute(
            Membership.__table__.insert().values(
                id="owner-" + tenant,
                subject=owner,
                tenant_id=tenant,
                role="admin",
                active=True,
            )
        )
    catalog = context.get_bean(CatalogService)
    parent = None
    for kind in ("workspace", "project", "collection", "source", "document"):
        entry = await catalog.create(
            owner, tenant, kind=kind, name=kind, parent_id=parent.id if parent else None
        )
        if kind == "source":
            source_id = entry.id
        parent = entry
    ref = dict(
        case.payload["source_manifest"]["sources"][0],
        asset_id=entry.id,
        source_id=source_id,
        source_part_sha256=checksum,
        used_revision="source-part-sha256:" + checksum,
    )
    case.payload["asset_ids"] = [entry.id]
    case.payload["source_manifest"]["sources"] = [ref]
    release = case.release["release"]
    release["source_refs"] = [ref]
    release["result_pins"][0]["sha256"] = digest({"kind": "search", "payload": case.payload})
    release = AnswerRelease.model_validate(release).model_dump(mode="json")
    case.release["release"] = release
    case.release["seal_sha256"] = digest(release)
    case.release["context_sha256"] = context_hash(case.release["seal_sha256"], 0)
    with database.engine.begin() as connection:
        connection.execute(
            ToolResult.__table__.update().where(ToolResult.id == case.ids["pin"]).values(payload=case.payload)
        )
    if remembered:
        remembered_entry = await catalog.create(
            owner, tenant, kind="document", name="Private prior document", parent_id=source_id
        )
        case.ids["remembered_asset"] = remembered_entry.id
        previous = seed(database, conversation=case)
        with database.engine.begin() as connection:
            connection.execute(
                ToolResult.__table__.update()
                .where(ToolResult.id == previous.ids["pin"])
                .values(
                    payload={
                        "asset_ids": [remembered_entry.id],
                        "generation_id": previous.ids["generation"],
                        "private_note": "Private remembered result must stay in SQL",
                    }
                )
            )
        refs = (link_private_attachment(database, previous),) if remembered_attachment else ()
        seed_memory(database, case, remembers=previous, attachments=refs)
    with psycopg.connect(
        worker_url.set(drivername="postgresql").render_as_string(hide_password=False)
    ) as worker:
        worker.execute("SELECT koinon_prepare_memory_publication(%s,'worker',1)", (case.ids["run"],))
        publish(database, case, connection=worker)
        original = worker.execute(
            "SELECT koinon_prepare_release_memory(%s,NULL,NULL,NULL,'worker',1)",
            (case.ids["release"],),
        ).fetchone()[0]
        if remembered:
            capture = MemoryIntegrityCapture.model_validate(original)

            def groups(bodies):
                value = worker.execute(
                    "SELECT koinon_prepare_memory_originals(%s,NULL,NULL,NULL,'worker',1,%s)",
                    (case.ids["release"], bodies),
                ).fetchone()[0]
                return attachment_observations(value)

            translated = attachment_verifications(capture, groups(True), groups(False))
            assert len(translated) == 1
            worker.execute(
                "SELECT koinon_publish_memory_originals(%s,%s,NULL,NULL,NULL,'worker',1)",
                (
                    Jsonb(original),
                    Jsonb(
                        {
                            "origin": None,
                            "attachments": [item.before.model_dump(mode="json") for item in translated],
                        }
                    ),
                ),
            )
        else:
            assert original["state"] == "manifest_absent"
            worker.execute(
                "SELECT koinon_publish_release_memory(%s,NULL,NULL,NULL,'worker',1)",
                (Jsonb(original),),
            )
    return case, DocumentPartContent(
        document_id=entry.id,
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


def product_api_values(roles):
    def address(key):
        return roles[key].set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)

    values = api_config()
    values["pyfly"] = {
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
    values["koinon"]["answers"] = {
        "release_proofs": {
            "enabled": True,
            "api_role": roles["KOINON_DATABASE_URL"].username,
            "publisher_role": roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"].username,
        }
    }
    return values


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("remembered", "attachment_change"),
    [(False, None), (True, None), (True, "filename"), (True, "revision"), (True, "expiry")],
    ids=["no-memory", "historical", "attachment-filename", "attachment-revision", "attachment-expiry"],
)
async def test_recorded_read_in_proof_enabled_api_uses_scoped_postgres_roles(
    source_database, tmp_path, monkeypatch, remembered, attachment_change
):
    monkeypatch.setenv("FLYQUERY_OBJECT_STORE_BASE", str(tmp_path / "structured"))
    with process_role_urls(source_database[0], tmp_path, monkeypatch) as roles:

        context = create_application(product_api_values(roles)).state.context
        try:
            await context.start()
            reader = context.get_bean(EvidenceController).recorded.get()
            request = RecordedDocumentReadInput(
                source_reference_id="missing-source",
                context={"kind": "run", "run_id": "missing-run", "message_id": "missing-message"},
            )
            with pytest.raises(AccessDenied) as denied:
                await reader.read("issuer|owner", "missing-tenant", request)
            assert denied.value.code == "EVIDENCE_UNAVAILABLE"
            database = SimpleNamespace(engine=source_database[2], url=source_database[0])
            case, part = await publish_recorded_answer(
                context,
                database,
                roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"],
                remembered,
                remembered_attachment=attachment_change is not None,
            )
            reads = []

            async def native_part(actor, tenant, document, version, extraction, identifier):
                assert (actor, tenant, document, version, extraction, identifier) == (
                    "issuer|owner",
                    case.ids["tenant"],
                    part.document_id,
                    part.source_version_id,
                    part.extraction_id,
                    part.source_part_id,
                )
                reads.append(identifier)
                if len(reads) == 2:
                    with database.engine.begin() as connection:
                        if attachment_change is not None:
                            change = {
                                "filename": {"filename": "Renamed.pdf"},
                                "revision": {"revision": 2},
                                "expiry": {"expires_at": datetime.now(UTC) - timedelta(seconds=1)},
                            }
                            connection.execute(
                                ChatAttachment.__table__.update()
                                .where(ChatAttachment.id == "private-file")
                                .values(**change[attachment_change])
                            )
                        elif remembered:
                            connection.execute(
                                CatalogEntry.__table__.delete().where(
                                    CatalogEntry.id == case.ids["remembered_asset"]
                                )
                            )
                        else:
                            connection.execute(
                                Membership.__table__.update()
                                .where(Membership.tenant_id == case.ids["tenant"])
                                .values(active=False)
                            )
                return part

            monkeypatch.setattr(reader.history, "part", native_part)
            request = RecordedDocumentReadInput(
                source_reference_id="source-a",
                context={
                    "kind": "run",
                    "run_id": case.ids["run"],
                    "message_id": case.ids["message"],
                },
            )
            if attachment_change:
                with pytest.raises(AccessDenied):
                    await reader.read("issuer|other", case.ids["tenant"], request)
                assert not reads
            assert await reader.read("issuer|owner", case.ids["tenant"], request) == part
            with pytest.raises(AccessDenied):
                await reader.read("issuer|owner", case.ids["tenant"], request)
            with pytest.raises(AccessDenied):
                await reader.read("issuer|owner", case.ids["tenant"], request)
            assert reads == [part.source_part_id, part.source_part_id]
        finally:
            await context.stop()
