# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Recorded reads accept retained context, never caller-supplied evidence authority."""

import pytest
from pydantic import ValidationError

from koinon.answers.release_proof_dtos import (
    ReleaseProofHeader,
    ReleaseProofIdentity,
    ReleaseProofRequest,
    ReleaseProofSource,
)
from koinon.catalog.errors import AccessDenied


def proof(identifier="release", *, source=True, part="part"):
    header = ReleaseProofHeader(
        release_result_id=identifier,
        tenant_id="tenant",
        thread_id="thread",
        owner_subject="owner",
        run_id="run-" + identifier,
        message_id="message-" + identifier,
        user_message_id="user",
        generation_id=None,
        generation_start_sequence=None,
        generation_created_at=None,
        reset_sequence=0,
        publication_sequence=1,
        policy_version="knowledge-only-v2",
        outcome="grounded",
        canonical_seal_sha256="a" * 64,
        release_native_sha256="b" * 64,
        message_native_sha256="c" * 64,
        selection_native_sha256="d" * 64,
        active_selector_sha256="e" * 64,
        pin_count=1,
        source_count=1,
        provenance_complete=True,
    )
    reference = (
        ReleaseProofSource(
            source_reference_id="source",
            kind="document",
            asset_id="document",
            source_id="catalog-source",
            source_version_id="version",
            extraction_id="extraction",
            source_part_id=part,
            source_part_sha256="f" * 64,
            used_revision="source-part-sha256:" + "f" * 64,
            page_basis="recorded_loader",
            supporting_result_ids=("pin-" + identifier,),
        )
        if source
        else None
    )
    return ReleaseProofIdentity(header=header, state_sha256="1" * 64, source=reference)


def request(value):
    return ReleaseProofRequest(
        **value.header.model_dump(
            include={
                "release_result_id",
                "tenant_id",
                "thread_id",
                "owner_subject",
                "run_id",
                "message_id",
            }
        ),
        source_reference_id="source",
    )


def test_requested_document_requires_every_independently_selected_proof():
    from koinon.evidence.recorded_identity import recorded_contributors

    a, b = proof(), proof("unrelated", source=False)
    expected = (request(a), request(b))
    source, contributors = recorded_contributors(expected, (a, b))
    assert source.source_part_id == "part" and contributors == (a,)
    with pytest.raises(AccessDenied):
        recorded_contributors(expected, (a,))
    with pytest.raises(AccessDenied):
        recorded_contributors(expected, (a, a))


def test_all_contributors_must_agree_on_exact_document_tuple():
    from koinon.evidence.recorded_identity import recorded_contributors

    a, b = proof(), proof("second")
    source, contributors = recorded_contributors((request(a), request(b)), (a, b))
    assert source.source_part_id == "part" and len(contributors) == 2
    changed = proof("second", part="replacement")
    with pytest.raises(AccessDenied):
        recorded_contributors((request(a), request(b)), (a, changed))


def test_proof_from_another_owner_or_without_requested_source_cannot_admit_read():
    from koinon.evidence.recorded_identity import recorded_contributors

    a = proof()
    changed = a.model_copy(update={"header": a.header.model_copy(update={"owner_subject": "other"})})
    with pytest.raises(AccessDenied):
        recorded_contributors((request(a),), (changed,))
    with pytest.raises(AccessDenied):
        recorded_contributors((request(a),), (a.model_copy(update={"source": None}),))


@pytest.mark.parametrize(
    "context",
    [
        {"kind": "run", "run_id": "run", "message_id": "message", "reader_source_connections": []},
        {
            "kind": "conversation",
            "thread_id": "thread",
            "message_ids": ["same", "same"],
            "expected_manifest_revision": "a" * 64,
        },
        {"kind": "share", "share_id": "share", "message_ids": ["message"], "expected_revision": "a" * 64},
    ],
)
def test_recorded_context_rejects_ambiguous_or_forged_authority(context):
    from koinon.evidence.recorded_dtos import RecordedDocumentReadInput

    with pytest.raises(ValidationError):
        RecordedDocumentReadInput(source_reference_id="source", context=context)


def test_share_requires_deliberate_nullable_selection_and_owner_forbids_document_pins():
    from koinon.evidence.recorded_dtos import RecordedDocumentReadInput

    request = RecordedDocumentReadInput(
        source_reference_id="source",
        context={
            "kind": "share",
            "share_id": "share",
            "message_ids": ["message"],
            "expected_revision": "a" * 64,
            "reader_source_connections": None,
        },
    )
    assert request.model_dump()["context"]["reader_source_connections"] is None
    with pytest.raises(ValidationError):
        RecordedDocumentReadInput(
            source_reference_id="source",
            context={
                "kind": "run",
                "run_id": "run",
                "message_id": "message",
            },
            document_id="forged",
        )


@pytest.mark.asyncio
async def test_recorded_invocation_rejects_task_reuse_expiry_and_mutation():
    import asyncio

    from koinon.evidence.recorded_documents import recorded_invocation
    from koinon.evidence.recorded_dtos import RecordedDocumentReadInput

    body = RecordedDocumentReadInput(
        source_reference_id="source",
        context={
            "kind": "conversation",
            "thread_id": "thread",
            "message_ids": ["message"],
            "expected_manifest_revision": "a" * 64,
        },
    )
    with recorded_invocation("owner", "tenant", body) as invocation:
        invocation.check()

        async def other_task():
            with pytest.raises(AccessDenied):
                invocation.check()

        await asyncio.create_task(other_task())
        body.context.message_ids.append("replacement")
        with pytest.raises(AccessDenied):
            invocation.check()
        body.context.message_ids.pop()
        invocation.consume()
        with pytest.raises(AccessDenied):
            invocation.consume()
    with pytest.raises(AccessDenied):
        invocation.check()


@pytest.fixture
def recorded_reader(monkeypatch):
    from contextlib import asynccontextmanager
    from hashlib import sha256
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    import koinon.evidence.recorded_documents as module
    from koinon.assistants.run_selection import RunSourceSelection
    from koinon.evidence.recorded_dtos import RecordedDocumentReadInput
    from koinon.evidence.recorded_identity import RecordedContextIdentity
    from koinon.knowledge.document_history.dtos import DocumentPartContent

    @asynccontextmanager
    async def local_unit(**_options):
        yield

    monkeypatch.setattr(module, "primary_authority", local_unit)
    monkeypatch.setattr("koinon.assistants.run_selection.primary_authority", local_unit)
    value = proof()
    content = "Exact retained content"
    digest = sha256(content.encode()).hexdigest()
    source = value.source.model_copy(
        update={
            "source_part_sha256": digest,
            "used_revision": "source-part-sha256:" + digest,
        }
    )
    value = value.model_copy(update={"source": source})
    selection = RunSourceSelection(mode="local_only", connections=())
    identity = RecordedContextIdentity(
        "owner",
        "tenant",
        "thread",
        (value.header.message_id,),
        "a" * 64,
        (request(value),),
        ((value.header.run_id, selection.model_dump_json()),),
    )
    identities = SimpleNamespace(recorded=AsyncMock(return_value=identity))
    proofs = SimpleNamespace(compare_context=AsyncMock(return_value=(value,)))
    access = SimpleNamespace(check=AsyncMock())
    memory = SimpleNamespace(
        authorize_recorded=AsyncMock(return_value=object()),
        recheck_recorded=AsyncMock(),
        discard_recorded=Mock(),
    )
    reader = SimpleNamespace(
        selections=SimpleNamespace(
            records=SimpleNamespace(validate_owned=AsyncMock()),
        ),
        entries=AsyncMock(),
    )
    operation = SimpleNamespace(selection=selection.snapshot(), release=AsyncMock(), read_fence=local_unit)

    async def original_intent(_reader, actor, tenant, raw):
        assert (actor, tenant, raw) == ("owner", "tenant", selection.model_dump())
        return operation, selection

    monkeypatch.setattr(module, "operation_for_run", original_intent)
    part = DocumentPartContent(
        document_id="document",
        catalog_source_id="catalog-source",
        native_source_id="native",
        source_version_id="version",
        extraction_id="extraction",
        source_part_id="part",
        kind="chunk",
        sha256=digest,
        text=content,
        page_basis="recorded_loader",
        raw_sha256="a" * 64,
        normalized_sha256="b" * 64,
        input_sha256="c" * 64,
    )
    history = SimpleNamespace(part=AsyncMock(return_value=part))
    service = module.RecordedDocumentReader(identities, proofs, access, None, memory, reader, history)
    body = RecordedDocumentReadInput(
        source_reference_id="source",
        context={
            "kind": "conversation",
            "thread_id": "thread",
            "message_ids": [value.header.message_id],
            "expected_manifest_revision": identity.fingerprint,
        },
    )
    return SimpleNamespace(
        service=service,
        body=body,
        identity=identity,
        identities=identities,
        proofs=proofs,
        proof=value,
        history=history,
        memory=memory,
        part=part,
    )


@pytest.mark.asyncio
async def test_recorded_reader_returns_exact_verified_part(recorded_reader):
    case = recorded_reader
    result = await case.service.read("owner", "tenant", case.body)
    assert result.text == "Exact retained content"
    assert result.source_part_id == "part"


@pytest.mark.asyncio
async def test_missing_proof_and_changed_final_identity_never_release_content(recorded_reader):
    from dataclasses import replace

    case = recorded_reader
    case.proofs.compare_context.return_value = ()
    with pytest.raises(AccessDenied):
        await case.service.read("owner", "tenant", case.body)
    case.history.part.assert_not_awaited()
    case.proofs.compare_context.return_value = (case.proof,)
    case.identities.recorded.side_effect = [
        case.identity,
        case.identity,
        replace(case.identity, fingerprint="b" * 64),
    ]
    with pytest.raises(AccessDenied):
        await case.service.read("owner", "tenant", case.body)
    assert case.history.part.await_count == 1


@pytest.mark.asyncio
async def test_incorrect_native_part_hash_and_utf8_overflow_are_denied(recorded_reader):
    from hashlib import sha256

    case = recorded_reader
    case.history.part.return_value = case.part.model_copy(update={"text": "changed"})
    with pytest.raises(AccessDenied):
        await case.service.read("owner", "tenant", case.body)
    oversized = "é" * 600_000
    digest = sha256(oversized.encode()).hexdigest()
    source = case.proof.source.model_copy(
        update={
            "source_part_sha256": digest,
            "used_revision": "source-part-sha256:" + digest,
        }
    )
    case.proofs.compare_context.return_value = (case.proof.model_copy(update={"source": source}),)
    case.history.part.return_value = case.part.model_copy(update={"text": oversized, "sha256": digest})
    with pytest.raises(AccessDenied):
        await case.service.read("owner", "tenant", case.body)


@pytest.mark.asyncio
async def test_recorded_endpoint_is_unavailable_while_rollout_is_disabled():
    from types import SimpleNamespace
    from unittest.mock import Mock

    from koinon.answers.configuration import register_release_proofs
    from koinon.evidence.controllers import EvidenceController

    context = SimpleNamespace(register_bean=Mock())
    register_release_proofs(context, {"koinon": {"answers": {"release_proofs": {"enabled": False}}}})
    context.register_bean.assert_not_called()
    with pytest.raises(AccessDenied):
        await EvidenceController(None).recorded_document("tenant", None, None)


@pytest.mark.asyncio
async def test_identity_only_access_preserves_ancestor_and_token_denial():
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from koinon.evidence.access import EvidenceAccess
    from koinon.evidence.dtos import SourceReference

    entries = {
        "document": SimpleNamespace(
            id="document", workspace_id="workspace", parent_id="workspace", status="ready"
        ),
        "workspace": SimpleNamespace(
            id="workspace", workspace_id="workspace", parent_id=None, status="ready"
        ),
    }

    async def identity(tenant, identifier):
        return entries.get(identifier) if tenant == "tenant" else None

    catalog = SimpleNamespace(
        get_identity=AsyncMock(return_value=entries["document"]),
        get=AsyncMock(side_effect=AssertionError("protected catalog row hydrated")),
        catalog_repository=SimpleNamespace(
            identity=identity, find_all=AsyncMock(side_effect=AssertionError("hydrated"))
        ),
        membership_repository=SimpleNamespace(
            find_all=AsyncMock(
                return_value=[
                    SimpleNamespace(tenant_id="tenant", workspace_id="workspace", role="viewer"),
                ]
            )
        ),
        managed_memberships=None,
        authorize=AsyncMock(),
    )
    token = SimpleNamespace(
        subject="owner",
        tenant_id="tenant",
        revoked_at=None,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        scopes=["catalog:read", "shares:write"],
        workspace_ids=["workspace"],
        asset_ids=["document"],
    )
    access = EvidenceAccess(catalog, SimpleNamespace(find_by_id=AsyncMock(return_value=token)))
    source = SourceReference(id="source", asset_id="document", title="Retained document", kind="document")

    async def check():
        await access.check(
            "recipient",
            "tenant",
            (source,),
            permission="shares:read",
            owner_subject="owner",
            creator_token_id="token",
            creator_permission="shares:write",
            identities_only=True,
        )

    await check()
    entries["workspace"].status = "archived"
    with pytest.raises(AccessDenied):
        await check()
    entries["workspace"].status = "ready"
    token.subject = "another-owner"
    with pytest.raises(AccessDenied):
        await check()


async def test_identity_only_curated_transfer_cannot_hydrate_unattested_body():
    from types import SimpleNamespace

    from koinon.evidence.access import EvidenceAccess

    class ProtectedResolver:
        async def resolve_bounds(self, *_args):
            raise AssertionError("unrelated curated body hydrated")

    access = EvidenceAccess(None, None, SimpleNamespace(get=lambda: ProtectedResolver()))
    with pytest.raises(AccessDenied):
        await access.check(
            "recipient",
            "tenant",
            (SimpleNamespace(kind="knowledge_version"),),
            permission="shares:read",
            identities_only=True,
        )


@pytest.fixture(scope="module")
def retained_postgres():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).parents[1] / "answers" / "test_release_proof_postgres.py"
    spec = importlib.util.spec_from_file_location("retained_proof_fixtures", path)
    fixtures = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixtures)
    for database in fixtures._proof_database("koinon_0060_release_coverage"):
        yield database, fixtures


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgres_discovers_retained_context_without_proof_children(retained_postgres):
    import json
    from dataclasses import asdict

    import psycopg
    from pyfly.data.relational.sqlalchemy.transaction_manager import SqlAlchemyTransactionManager
    from pyfly.data.transaction import TransactionManagerRegistry
    from pyfly.data.transaction.registry import bind_registry
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from koinon.answers.release_proof_repository import AnswerReleaseProofRepository
    from koinon.evidence.recorded_identity import EvidenceHistoryIdentity, recorded_contributors
    from koinon.security.authority import primary_authority

    database, fixtures = retained_postgres
    case = fixtures.seed(database)
    fixtures.publish(database, case)
    engine = create_async_engine(database.url.set(drivername="postgresql+asyncpg"))
    registry = TransactionManagerRegistry()
    registry.register(
        SqlAlchemyTransactionManager(
            sessionmaker=async_sessionmaker(engine, expire_on_commit=False),
            name="primary",
        )
    )
    identities = EvidenceHistoryIdentity()
    repository = AnswerReleaseProofRepository()
    try:
        with bind_registry(registry):
            selected = await identities.recorded(
                "issuer|owner",
                case.ids["tenant"],
                case.ids["thread"],
                (case.ids["message"],),
                "source-a",
            )
            assert tuple(item.release_result_id for item in selected.requests) == (case.ids["release"],)
            encoded = json.dumps(asdict(selected), default=lambda value: value.model_dump(mode="json"))
            assert "Answer" not in encoded
            assert "Protected title" not in encoded
            async with primary_authority(fresh=True):
                verified = await repository.compare_context(selected.requests)
            assert len(verified) == 1 and verified[0].source.source_part_id == "part-a"
            with psycopg.connect(str(database.url)) as owner:
                owner.execute("ALTER TABLE koinon_answer_release_proof_sources DISABLE TRIGGER USER")
                owner.execute(
                    "DELETE FROM koinon_answer_release_proof_sources WHERE release_result_id=%s "
                    "AND source_reference_id='source-a'",
                    (case.ids["release"],),
                )
                owner.execute("ALTER TABLE koinon_answer_release_proof_sources ENABLE TRIGGER USER")
            after = await identities.recorded(
                "issuer|owner",
                case.ids["tenant"],
                case.ids["thread"],
                (case.ids["message"],),
                "source-a",
            )
            assert after.requests == selected.requests
            async with primary_authority(fresh=True):
                compared = await repository.compare_context(after.requests)
            assert compared == ()
            with pytest.raises(AccessDenied):
                recorded_contributors(after.requests, compared)
    finally:
        await engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgres_share_identity_hashes_protected_content_and_binds_revocation(retained_postgres):
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4

    from pyfly.data.relational.sqlalchemy.transaction_manager import SqlAlchemyTransactionManager
    from pyfly.data.transaction import TransactionManagerRegistry
    from pyfly.data.transaction.registry import bind_registry
    from pyfly.kernel import GoneException
    from sqlalchemy import update
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from koinon.evidence.entities import EvidenceReview
    from koinon.sharing.entities import ConversationShare
    from koinon.sharing.repositories import ConversationShareRepository
    from koinon.sharing.service import ConversationShares

    database, fixtures = retained_postgres
    case = fixtures.seed(database)
    now = datetime.now(UTC)
    identifier = uuid4().hex
    review_id = uuid4().hex
    with database.engine.begin() as owner:
        owner.execute(
            EvidenceReview.__table__.insert().values(
                id=review_id,
                tenant_id=case.ids["tenant"],
                owner_subject="issuer|owner",
                kind="share",
                title="PRIVATE TITLE",
                revision="a" * 64,
                request_json={},
                snapshot_json={
                    "thread_id": case.ids["thread"],
                    "owner_subject": "issuer|owner",
                    "tenant_id": case.ids["tenant"],
                    "messages": [
                        {
                            "id": case.ids["message"],
                            "role": "assistant",
                            "text": "PRIVATE ANSWER",
                            "source_ids": ["source-a"],
                            "result_ids": [case.ids["pin"]],
                        }
                    ],
                    "memory_bindings": [],
                },
                manifest_json=case.payload["source_manifest"]["sources"],
                created_at=now,
                expires_at=now + timedelta(hours=1),
            )
        )
        owner.execute(
            ConversationShare.__table__.insert().values(
                id=identifier,
                review_id=review_id,
                tenant_id=case.ids["tenant"],
                owner_subject="issuer|owner",
                created_at=now,
                expires_at=now + timedelta(hours=1),
            )
        )
    engine = create_async_engine(database.url.set(drivername="postgresql+asyncpg"))
    registry = TransactionManagerRegistry()
    registry.register(
        SqlAlchemyTransactionManager(
            sessionmaker=async_sessionmaker(engine, expire_on_commit=False),
            name="primary",
        )
    )
    service = ConversationShares.__new__(ConversationShares)
    service.shares = ConversationShareRepository()
    try:
        with bind_registry(registry):
            identity = await service.recorded_context(
                case.ids["tenant"], identifier, [case.ids["message"]], "source-a", "a" * 64
            )
            assert "PRIVATE" not in repr(identity) and "Protected title" not in repr(identity)
            assert identity.owner == "issuer|owner" and identity.thread_id == case.ids["thread"]
            with database.engine.begin() as owner:
                owner.execute(
                    update(ConversationShare).where(ConversationShare.id == identifier).values(revoked_at=now)
                )
            with pytest.raises(GoneException):
                await service.recorded_context(
                    case.ids["tenant"], identifier, [case.ids["message"]], "source-a", "a" * 64
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_null_retained_catalog_source_does_not_authorize_current_binding(recorded_reader):
    case = recorded_reader
    retained = case.proof.model_copy(
        update={"source": case.proof.source.model_copy(update={"source_id": None})}
    )
    case.proofs.compare_context.return_value = (retained,)
    with pytest.raises(AccessDenied):
        await case.service.read("owner", "tenant", case.body)

    case.history.part.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancelled_recorded_read_discards_authority(recorded_reader):
    import asyncio

    case = recorded_reader
    case.history.part.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await case.service.read("owner", "tenant", case.body)
    case.memory.discard_recorded.assert_called_once_with(case.memory.authorize_recorded.return_value)


@pytest.mark.asyncio
async def test_final_context_fence_has_a_causal_omission_probe(recorded_reader, monkeypatch):
    from dataclasses import replace

    case = recorded_reader
    changed = replace(case.identity, fingerprint="b" * 64)
    case.identities.recorded.side_effect = [case.identity, case.identity, changed]
    with pytest.raises(AccessDenied):
        await case.service.read("owner", "tenant", case.body)

    original = case.service._recheck

    async def omit_final(invocation, admitted, authority, *, local):
        if not local:
            await original(invocation, admitted, authority, local=local)

    monkeypatch.setattr(case.service, "_recheck", omit_final)
    case.identities.recorded.side_effect = [case.identity, case.identity, changed]
    leaked = await case.service.read("owner", "tenant", case.body)
    assert leaked.text == "Exact retained content"


@pytest.mark.asyncio
async def test_suppressed_native_cancellation_cannot_release_content(recorded_reader):
    import asyncio

    case = recorded_reader

    async def cancelled_native(*_args):
        asyncio.current_task().cancel()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            return case.part

    case.history.part.side_effect = cancelled_native
    with pytest.raises(AccessDenied):
        await asyncio.create_task(case.service.read("owner", "tenant", case.body))
    case.memory.discard_recorded.assert_called_once()


@pytest.mark.asyncio
async def test_real_memory_egress_denies_missing_companion_before_read(recorded_reader):
    from koinon.assistants.memory.egress import MemoryEgress

    case = recorded_reader
    case.service.memory = MemoryEgress(None, None, None)
    with pytest.raises(AccessDenied) as failure:
        await case.service.read("owner", "tenant", case.body)
    assert failure.value.code == "EVIDENCE_UNAVAILABLE"
    case.history.part.assert_not_awaited()


@pytest.mark.parametrize(
    ("enabled", "role", "knowledge", "expected"),
    [
        (True, "api", True, True),
        (False, "api", True, False),
        (True, "worker", True, False),
        (True, "api", False, False),
    ],
)
def test_recorded_reader_registered_for_proof_enabled_knowledge_api(enabled, role, knowledge, expected):
    from pyfly.context import ApplicationContext
    from pyfly.core import Config

    from koinon.answers.configuration import register_release_proofs
    from koinon.evidence.recorded_documents import RecordedDocumentReader

    values = {
        "koinon": {
            "answers": {"release_proofs": {"enabled": enabled}},
            "knowledge": {"enabled": knowledge},
            "process": {"role": role},
        }
    }
    context = ApplicationContext(Config(values))
    register_release_proofs(context, values)
    assert context.container.contains_type(RecordedDocumentReader) is expected


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgres_recorded_policy_projects_only_scoped_result_identities(retained_postgres):
    from dataclasses import asdict

    import psycopg
    from pyfly.data.relational.sqlalchemy.transaction_manager import SqlAlchemyTransactionManager
    from pyfly.data.transaction import TransactionManagerRegistry
    from pyfly.data.transaction.registry import bind_registry
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from koinon.assistants.memory.egress_repository import MemoryEgressRepository

    database, fixtures = retained_postgres
    case = fixtures.seed(database)
    engine = create_async_engine(database.url.set(drivername="postgresql+asyncpg"))
    registry = TransactionManagerRegistry()
    registry.register(
        SqlAlchemyTransactionManager(
            sessionmaker=async_sessionmaker(engine, expire_on_commit=False),
            name="primary",
        )
    )
    repository = MemoryEgressRepository()
    key = {case.ids["run"]: case.ids["generation"]}
    try:
        with bind_registry(registry):
            result = await repository.recorded_current_evidence("issuer|owner", case.ids["tenant"], key)
            assert len(result) == 1 and result[0].run_id == case.ids["run"]
            assert {row.id for row in result[0].results} >= {case.ids["generation"], case.ids["pin"]}
            assert "Protected title" not in repr(asdict(result[0]))
            assert all(set(row.payload) <= {"asset_ids", "origin_token_id"} for row in result[0].results)
            with pytest.raises(AccessDenied):
                await repository.recorded_current_evidence("other", case.ids["tenant"], key)
            # The historical projection reads exact protected pins under their original verifier.
            from koinon.answers.release_proof_dtos import MemoryIntegrityPin

            with psycopg.connect(str(database.url)) as owner:
                native = owner.execute(
                    "SELECT public.koinon_release_native_hash('memory-pin-v1',"
                    "jsonb_build_array(id,id,run_id,kind,payload::text)) FROM koinon_chat_tool_results "
                    "WHERE id=%s",
                    (case.ids["generation"],),
                ).fetchone()[0]
            pin = MemoryIntegrityPin(
                id=case.ids["generation"],
                run_id=case.ids["run"],
                kind="generation",
                sha256="a" * 64,
                native_sha256=native,
            )
            replay = await repository.recorded_replay_results("issuer|owner", case.ids["tenant"], (pin,))
            assert replay[pin.id].kind == pin.kind
            assert set(replay[pin.id].payload) <= {"asset_ids", "origin_token_id"}
            with pytest.raises(AccessDenied):
                await repository.recorded_replay_results(
                    "issuer|owner", case.ids["tenant"], (pin.model_copy(update={"native_sha256": "1" * 64}),)
                )
            with psycopg.connect(str(database.url)) as owner:
                owner.execute(
                    "UPDATE koinon_chat_tool_results SET payload=jsonb_set(payload::jsonb,"
                    "'{source_manifest,sources,0,kind}',to_jsonb('knowledge_version'::text)) WHERE id=%s",
                    (case.ids["pin"],),
                )
            with pytest.raises(AccessDenied):
                await repository.recorded_current_evidence("issuer|owner", case.ids["tenant"], key)
            with psycopg.connect(str(database.url)) as owner:
                owner.execute(
                    "UPDATE koinon_chat_tool_results SET payload=(payload::jsonb-'source_manifest') || "
                    "jsonb_build_object('origin_token_id',123) WHERE id=%s",
                    (case.ids["pin"],),
                )
            with pytest.raises(AccessDenied):
                await repository.recorded_current_evidence("issuer|owner", case.ids["tenant"], key)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("change_at_final", ["witness", "dispose", None])
async def test_recorded_memory_grant_is_limited_to_submitting_read(recorded_reader, change_at_final):
    import asyncio
    from types import SimpleNamespace

    from koinon.answers.release_proof_dtos import MemoryIntegrityCapture
    from koinon.assistants.memory.egress import MemoryEgress
    from koinon.evidence.recorded_documents import current_recorded_invocation

    case = recorded_reader
    verified = case.proof.model_copy(
        update={
            "memory": MemoryIntegrityCapture(
                release_id=case.proof.header.release_result_id,
                answer_state_sha256=case.proof.state_sha256,
                state="generation_free",
                native_state_sha256="b" * 64,
            ),
            "memory_branch": "none",
            "branch_native_sha256": "c" * 64,
        }
    )
    case.proofs.compare_context.return_value = (verified,)
    observations = []

    async def observe(request):
        observations.append(request)
        if change_at_final == "dispose" and len(observations) == 3:
            service.discard_recorded(current_recorded_invocation().memory_authority)
        return ("e" if change_at_final == "witness" and len(observations) == 3 else "d") * 64

    service = MemoryEgress(
        None, None, None, recorded_policy=SimpleNamespace(get=lambda: SimpleNamespace(observe=observe))
    )
    case.service.memory = service
    seen = []

    async def read_part(*args):
        handle = current_recorded_invocation().memory_authority
        seen.append(handle)
        with pytest.raises(AccessDenied):
            await asyncio.create_task(service.recheck_recorded(handle))
        return case.part

    case.history.part.side_effect = read_part
    if change_at_final:
        with pytest.raises(AccessDenied):
            await case.service.read("owner", "tenant", case.body)
    else:
        assert await case.service.read("owner", "tenant", case.body) == case.part
    assert len(observations) == 3
    with pytest.raises(AccessDenied):
        await service.recheck_recorded(seen[0])


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgres_recorded_current_stamp_tracks_actual_membership(retained_postgres):
    from pyfly.data.relational.sqlalchemy.transaction_manager import SqlAlchemyTransactionManager
    from pyfly.data.transaction import TransactionManagerRegistry
    from pyfly.data.transaction.registry import bind_registry
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from koinon.assistants.memory.authority_repository import ChatMemoryAuthorityRepository
    from koinon.assistants.memory.egress_repository import MemoryEgressRepository
    from koinon.catalog.entities import Membership

    database, fixtures = retained_postgres
    case = fixtures.seed(database, catalog=True)
    owner, tenant = "issuer|owner", case.ids["tenant"]
    run_id = case.ids["run"]
    engine = create_async_engine(database.url.set(drivername="postgresql+asyncpg"))
    registry = TransactionManagerRegistry()
    registry.register(
        SqlAlchemyTransactionManager(
            sessionmaker=async_sessionmaker(engine, expire_on_commit=False),
            name="primary",
        )
    )
    policy = ChatMemoryAuthorityRepository()
    members = select(Membership).where(Membership.active.is_(True)).subquery()
    try:
        with bind_registry(registry):
            evidence = await MemoryEgressRepository().recorded_current_evidence(
                owner, tenant, {run_id: case.ids["generation"]}
            )
            before = await policy.recorded_current_stamp(members, None, "c" * 64, evidence)
            assert len(before) == 64
            with database.engine.begin() as session:
                session.execute(
                    Membership.__table__.insert().values(
                        id="member-" + tenant,
                        subject=owner,
                        tenant_id=tenant,
                        role="viewer",
                        active=True,
                    )
                )
            after = await policy.recorded_current_stamp(members, None, "c" * 64, evidence)
            assert before != after
    finally:
        await engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgres_current_witness_excludes_unrelated_protected_bodies(retained_postgres):
    from sqlalchemy import literal
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from koinon.assistants.memory.authority_repository import row
    from koinon.assistants.memory.recorded_observation import recorded_current_digest

    database, _ = retained_postgres
    engine = create_async_engine(database.url.set(drivername="postgresql+asyncpg"))
    try:
        async with async_sessionmaker(engine)() as session:

            async def observe(role, folder):
                return await recorded_current_digest(
                    session,
                    [
                        row("membership", [literal(role)]),
                        row("folder", [literal(folder)]),
                    ],
                )

            first = await observe("viewer", "Original private title")
            assert await observe("viewer", "New private title") == first
            assert await observe("editor", "New private title") != first
    finally:
        await engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgres_recorded_owner_policy_requires_live_membership(retained_postgres):

    from flycanon.config import CanonSettings
    from flyquery.config import FlyquerySettings
    from pyfly.container.scanner import scan_package
    from pyfly.context import ApplicationContext
    from pyfly.core import Config

    from koinon.answers.release_proof_dtos import MemoryIntegrityCapture
    from koinon.assistants.memory.egress import MemoryEgress
    from koinon.assistants.memory.recorded import RecordedMemoryRequest
    from koinon.assistants.memory.recorded_current import RecordedOwnerCurrentPolicy
    from koinon.catalog.entities import Membership

    database, fixtures = retained_postgres
    case = fixtures.seed(database, catalog=True)
    owner, tenant = "issuer|owner", case.ids["tenant"]
    membership = "grant-" + tenant
    with database.engine.begin() as session:
        session.execute(
            Membership.__table__.insert().values(
                id=membership,
                subject=owner,
                tenant_id=tenant,
                role="admin",
                active=True,
            )
        )
    values = {
        "pyfly": {
            "banner": {"mode": "off"},
            "agentic": {"enabled": True},
            "eda": {"provider": "memory"},
            "data": {
                "relational": {
                    "enabled": True,
                    "ddl-auto": "none",
                    "url": database.url.set(drivername="postgresql+asyncpg").render_as_string(
                        hide_password=False
                    ),
                }
            },
        }
    }
    context = ApplicationContext(Config(values))
    context.container.register_instance(CanonSettings, CanonSettings(answer_mode="rag"))
    context.container.register_instance(FlyquerySettings, FlyquerySettings())
    for package in (
        "koinon.catalog",
        "koinon.organization_knowledge",
        "koinon.organization_branding",
        "koinon.assistants",
    ):
        scan_package(package, context.container)
    try:
        await context.start()
        memory = context.get_bean(MemoryEgress)
        policy = RecordedOwnerCurrentPolicy(memory.memory, memory.repository)
        previous = proof()
        h = previous.header.model_copy(
            update={
                "run_id": case.ids["run"],
                "thread_id": case.ids["thread"],
                "tenant_id": tenant,
                "owner_subject": owner,
                "release_result_id": case.ids["release"],
                "generation_id": case.ids["generation"],
            }
        )
        absence = MemoryIntegrityCapture(
            release_id=h.release_result_id,
            answer_state_sha256=previous.state_sha256,
            state="manifest_absent",
            native_state_sha256="b" * 64,
        )
        value = previous.model_copy(
            update={
                "header": h,
                "memory": absence,
                "memory_branch": "none",
                "branch_native_sha256": "c" * 64,
            }
        )
        request_value = RecordedMemoryRequest(
            owner, tenant, (value,), owner, value.source, False, False, None, None, None
        )
        request_value.check_companions()
        witness = await policy.observe(request_value)
        assert len(witness) == 64
        with database.engine.begin() as session:
            session.execute(
                Membership.__table__.update().where(Membership.id == membership).values(active=False)
            )
        with pytest.raises(AccessDenied):
            await policy.observe(request_value)
    finally:
        await context.stop()


@pytest.mark.asyncio
async def test_share_originals_bound_to_selected_generations_and_retained_context(recorded_reader):
    from dataclasses import dataclass, replace
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    @dataclass(frozen=True)
    class RetainedShare:
        fingerprint: str
        binding_originals_sha256: str | None = None

    reader = recorded_reader.service
    initial = RetainedShare("retained")
    body = SimpleNamespace(
        source_reference_id="wanted",
        context=SimpleNamespace(share_id="share", message_ids=["message"], expected_revision="a" * 64),
    )
    first = proof()
    second = proof("other", source=False)
    proofs = (first, second)
    stamp = "a" * 64
    comparison = AsyncMock(return_value=replace(initial, binding_originals_sha256=stamp))
    reader.shares = SimpleNamespace(recorded_context=comparison)
    assert await reader._verified_share("tenant", body, initial, proofs) == comparison.return_value
    assert comparison.await_args.kwargs["selected_generations"] == tuple(
        (p.header.run_id, p.header.generation_id) for p in proofs
    )
    for invalid in (initial, replace(initial, fingerprint="changed", binding_originals_sha256=stamp)):
        comparison.return_value = invalid
        with pytest.raises(AccessDenied):
            await reader._verified_share("tenant", body, initial, proofs)
