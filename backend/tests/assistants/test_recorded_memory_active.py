# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""The retained active candidate selector requires a verified recorded request."""

import pytest

from koinon.assistants.memory.repositories import ChatMemoryRepository
from koinon.catalog.errors import AccessDenied
from tests.evidence.test_recorded_documents import retained_postgres as retained_postgres
from tests.integrations.content_sources.test_source_migration_postgres import (
    source_database as source_database,
)


@pytest.mark.asyncio
async def test_active_candidate_identity_projection_requires_matching_invocation():
    from inspect import unwrap

    repository = ChatMemoryRepository()
    with pytest.raises(AccessDenied):
        await unwrap(ChatMemoryRepository.recorded_active_inputs)(
            repository, "owner", "tenant", "thread", ("old",)
        )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgres_active_selection_is_exact_for_a_completed_prior_turn(retained_postgres):
    from types import SimpleNamespace

    from pyfly.data.relational.sqlalchemy.transaction_manager import SqlAlchemyTransactionManager
    from pyfly.data.transaction import TransactionManagerRegistry
    from pyfly.data.transaction.registry import bind_registry
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from koinon.assistants.entities import ChatRun, ToolResult
    from koinon.evidence.recorded_documents import recorded_invocation
    from koinon.evidence.recorded_dtos import RecordedDocumentReadInput

    db, fixtures = retained_postgres
    case = fixtures.seed(db)
    prior = fixtures.seed(db, conversation=case)
    owner, tenant, thread = "issuer|owner", case.ids["tenant"], case.ids["thread"]
    material = SimpleNamespace(
        owner=owner,
        tenant_id=tenant,
        proofs=(
            SimpleNamespace(
                memory_branch="active",
                header=SimpleNamespace(thread_id=thread),
                memory=SimpleNamespace(
                    manifest=SimpleNamespace(has_turns=True),
                    dependencies=(SimpleNamespace(run_id=prior.ids["run"]),),
                ),
            ),
        ),
    )
    request = RecordedDocumentReadInput(
        source_reference_id="source-a",
        context={
            "kind": "run",
            "run_id": case.ids["run"],
            "message_id": case.ids["message"],
        },
    )
    engine = create_async_engine(db.url.set(drivername="postgresql+asyncpg"))
    registry = TransactionManagerRegistry()
    registry.register(
        SqlAlchemyTransactionManager(
            sessionmaker=async_sessionmaker(engine, expire_on_commit=False),
            name="primary",
        )
    )
    repository = ChatMemoryRepository()
    try:
        with bind_registry(registry), recorded_invocation(owner, tenant, request) as invocation:
            invocation.memory_request = material
            key = (prior.ids["run"],)
            with pytest.raises(AccessDenied):
                await repository.recorded_active_inputs(owner, tenant, thread, key)
            with db.engine.begin() as session:
                session.execute(
                    ChatRun.__table__.update().where(ChatRun.id == key[0]).values(status="completed")
                )
            context, candidates, current, generations = await repository.recorded_active_inputs(
                owner, tenant, thread, key
            )
            assert context.id == thread and set(candidates) == set(key)
            assert not hasattr(candidates[key[0]], "user_text")
            assert generations[key[0]] == prior.ids["generation"]
            known = {r.id for r in current[key[0]].results}
            assert known == {prior.ids["generation"], prior.ids["pin"]}
            with db.engine.begin() as session:
                session.execute(
                    ToolResult.__table__.insert().values(
                        run_id=key[0],
                        id="added-" + key[0],
                        kind="debug",
                        payload={"secret": "Never export this value"},
                    )
                )
            _, _, changed, _ = await repository.recorded_active_inputs(owner, tenant, thread, key)
            assert {r.id for r in changed[key[0]].results} == known | {"added-" + key[0]}
            assert "Never export this value" not in repr(changed)
            with db.engine.begin() as session:
                session.execute(
                    ToolResult.__table__.update()
                    .where(ToolResult.id == "added-" + key[0])
                    .values(payload={"asset_ids": [{"private": "Invalid body in identifier position"}]})
                )
            with pytest.raises(AccessDenied):
                await repository.recorded_active_inputs(owner, tenant, thread, key)
            with pytest.raises(AccessDenied):
                await repository.recorded_active_inputs(owner, tenant, thread, (case.ids["run"],))
    finally:
        await engine.dispose()


async def publish_active_memory(context, db, worker_url, *, prepare_source=None):
    import json
    from dataclasses import asdict
    from types import SimpleNamespace

    import psycopg
    from psycopg.types.json import Jsonb
    from sqlalchemy import select

    from koinon.answers.memory_origin_publication import (
        MemoryOriginEnvironment,
        attachment_observations,
        attachment_verifications,
        origin_verification,
    )
    from koinon.answers.release_proof_dtos import MemoryIntegrityCapture
    from koinon.assistants.entities import ChatRun, ToolResult
    from koinon.assistants.memory.dtos import MemoryManifest
    from koinon.assistants.memory.entities import ChatMemoryManifest
    from koinon.assistants.memory.integrity import _verified_origin
    from koinon.assistants.memory.mappers import digest
    from koinon.assistants.memory.service import PersonalConversationMemory
    from koinon.catalog.entities import Membership
    from tests.answers.test_release_proof_postgres import publish, seed, seed_memory

    owner = "issuer|owner"
    case = seed(db, catalog=True)
    previous = seed(db, conversation=case)
    with db.engine.begin() as connection:
        connection.execute(
            Membership.__table__.insert().values(
                id="owner-" + case.ids["tenant"],
                subject=owner,
                tenant_id=case.ids["tenant"],
                role="admin",
                active=True,
            )
        )
        connection.execute(
            ChatRun.__table__.update().where(ChatRun.id == previous.ids["run"]).values(status="completed")
        )
        connection.execute(
            ToolResult.__table__.update()
            .where(ToolResult.id == previous.ids["pin"])
            .values(
                payload={
                    "asset_ids": [case.payload["asset_ids"][0]],
                    "generation_id": previous.ids["generation"],
                },
            )
        )
        connection.execute(
            ToolResult.__table__.update()
            .where(ToolResult.id == case.ids["generation"])
            .values(
                payload={"generation": {"start_sequence": 1, "status": "started"}},
            )
        )
    if prepare_source is not None:
        await prepare_source(context, db, case, previous)
    seed_memory(db, case, remembers=previous)
    with db.engine.begin() as connection:
        manifest = connection.scalar(
            select(ChatMemoryManifest.manifest_json).where(ChatMemoryManifest.run_id == case.ids["run"])
        )
        prior_rows = connection.execute(
            select(ToolResult.id, ToolResult.kind, ToolResult.payload)
            .where(ToolResult.run_id == previous.ids["run"])
            .order_by(ToolResult.id)
        ).all()
        pins = [{"id": p.id, "sha256": digest({"kind": p.kind, "payload": p.payload})} for p in prior_rows]
        for dep in (*manifest["dependencies"], *manifest["turns"]):
            dep["result_pins"] = pins
    memory = context.get_bean(PersonalConversationMemory)
    env = MemoryOriginEnvironment.from_memory(memory)
    value = MemoryManifest.model_validate_json(json.dumps(manifest))
    stamps = await memory.authority_repository.observe_many(
        (value,),
        memory.catalog.effective_membership_rows(),
        None,
        env.deployment,
    )
    manifest["authority_sha256"] = stamps[value.generation_id].origin_sha256
    checksum = digest(manifest)
    with db.engine.begin() as connection:
        connection.execute(
            ChatMemoryManifest.__table__.update()
            .where(ChatMemoryManifest.run_id == case.ids["run"])
            .values(
                manifest_json=manifest,
                manifest_sha256=checksum,
            )
        )
    release_id = case.ids["release"]
    with psycopg.connect(
        worker_url.set(drivername="postgresql").render_as_string(hide_password=False)
    ) as worker:
        worker.execute("SELECT koinon_prepare_memory_publication(%s,'worker',1)", (case.ids["run"],))
        publish(db, case, connection=worker)
        raw = worker.execute(
            "SELECT koinon_prepare_release_memory(%s,NULL,NULL,NULL,'worker',1)", (release_id,)
        ).fetchone()[0]
        capture = MemoryIntegrityCapture.model_validate(raw)

        def attachment_state(bodies):
            observation = worker.execute(
                "SELECT koinon_prepare_memory_originals(%s,NULL,NULL,NULL,'worker',1,%s)",
                (release_id, bodies),
            ).fetchone()[0]
            return attachment_observations(observation)

        def origin_state(bodies):
            return worker.execute(
                "SELECT koinon_prepare_memory_origin(%s,NULL,NULL,NULL,'worker',1,%s,%s,%s,%s)",
                (release_id, env.deployment, env.managed, env.issuer, bodies),
            ).fetchone()[0]

        groups = attachment_verifications(capture, attachment_state(True), attachment_state(False))
        value = MemoryManifest.model_validate_json(json.dumps(manifest))
        origin = _verified_origin(
            SimpleNamespace(manifest=value, manifest_sha256=checksum),
            origin_verification(origin_state(True), origin_state(False)),
        )
        assert origin is not None
        worker.execute(
            "SELECT koinon_publish_memory_originals(%s,%s,NULL,NULL,NULL,'worker',1)",
            (
                Jsonb(raw),
                Jsonb(
                    {
                        "origin": origin.model_dump(mode="json"),
                        "environment": asdict(env),
                        "attachments": [g.before.model_dump(mode="json") for g in groups],
                    }
                ),
            ),
        )
    return case, previous


@pytest.mark.integration
@pytest.mark.asyncio
async def test_deployed_active_memory_authorizes_exact_original_and_rejects_added_prior_result(
    source_database, tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from koinon.app import create_application
    from koinon.assistants.entities import ToolResult
    from koinon.assistants.memory.recorded import RecordedMemoryRequest
    from koinon.evidence.controllers import EvidenceController
    from koinon.evidence.recorded_documents import recorded_invocation
    from koinon.evidence.recorded_dtos import RecordedDocumentReadInput
    from koinon.security.authority import primary_authority
    from tests.assistants.test_recorded_memory_composition import product_api_values
    from tests.integrations.content_sources.test_source_migration_postgres import process_role_urls

    monkeypatch.setenv("FLYQUERY_OBJECT_STORE_BASE", str(tmp_path / "structured"))
    with process_role_urls(source_database[0], tmp_path, monkeypatch) as roles:
        context = create_application(product_api_values(roles)).state.context
        try:
            await context.start()
            db = SimpleNamespace(engine=source_database[2], url=source_database[0])
            case, prior = await publish_active_memory(
                context, db, roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]
            )
            reader = context.get_bean(EvidenceController).recorded.get()
            actor, tenant = "issuer|owner", case.ids["tenant"]
            body = RecordedDocumentReadInput(
                source_reference_id="source-a",
                context={
                    "kind": "run",
                    "run_id": case.ids["run"],
                    "message_id": case.ids["message"],
                },
            )
            with recorded_invocation(actor, tenant, body) as invocation:
                identity, _ = await reader._context(actor, tenant, body)
                async with primary_authority(fresh=True):
                    proofs = await reader.proofs.compare_context(identity.requests)
                assert (
                    len(proofs) == 1
                    and proofs[0].memory_branch == "active"
                    and proofs[0].memory_origin is not None
                )
                invocation.memory_request = RecordedMemoryRequest(
                    actor, tenant, proofs, actor, proofs[0].source, False, False, None, None, None
                )
                grant = await reader.memory.authorize_recorded(
                    actor, tenant, proofs, reader_subject=actor, requested_source=proofs[0].source
                )
                await reader.memory.recheck_recorded(grant)
                with db.engine.begin() as connection:
                    connection.execute(
                        ToolResult.__table__.insert().values(
                            id="extra-" + prior.ids["run"], run_id=prior.ids["run"], kind="debug", payload={}
                        )
                    )
                with pytest.raises(AccessDenied):
                    await reader.memory.recheck_recorded(grant)
                reader.memory.discard_recorded(grant)
        finally:
            await context.stop()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_recorded_ancestry_requires_an_actual_root_within_32_links(retained_postgres):
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from koinon.assistants.memory.recorded_observation import recorded_ancestry
    from koinon.catalog.entities import CatalogEntry

    db, fixtures = retained_postgres
    case = fixtures.seed(db)
    tenant = case.ids["tenant"]
    root = "root-" + tenant
    extra = "extra-" + tenant
    sequence = [root] + [f"node-{i}-{tenant}" for i in range(32)]
    with db.engine.begin() as connection:
        for i, key in enumerate(sequence + [extra]):
            parent = None if i == 0 or key == extra else sequence[i - 1]
            connection.execute(
                CatalogEntry.__table__.insert().values(
                    id=key,
                    tenant_id=tenant,
                    kind="folder",
                    name="Private",
                    parent_id=parent,
                    created_by="owner",
                )
            )
    engine = create_async_engine(db.url.set(drivername="postgresql+asyncpg"))
    try:
        async with AsyncSession(engine) as session:
            assert set(await recorded_ancestry(session, tenant, (sequence[-1],))) == set(sequence)
            with pytest.raises(AccessDenied):
                await recorded_ancestry(session, tenant, ("absent",))
            with db.engine.begin() as connection:
                connection.execute(
                    CatalogEntry.__table__.update().where(CatalogEntry.id == root).values(parent_id=extra)
                )
            with pytest.raises(AccessDenied):
                await recorded_ancestry(session, tenant, (sequence[-1],))
            with db.engine.begin() as connection:
                connection.execute(
                    CatalogEntry.__table__.update()
                    .where(CatalogEntry.id == root)
                    .values(parent_id=sequence[-1])
                )
            with pytest.raises(AccessDenied):
                await recorded_ancestry(session, tenant, (root,))
    finally:
        await engine.dispose()
