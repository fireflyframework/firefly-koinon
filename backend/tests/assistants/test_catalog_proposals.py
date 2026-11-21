# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
import os
from unittest.mock import AsyncMock

import pytest
from pyfly.kernel import ConflictException
from test_memory_authority_postgres import pg_assistants as pg_assistants
from test_service import configured

from koinon.assistants.queue import AssistantQueue
from koinon.catalog.errors import AccessDenied

pytestmark = pytest.mark.parametrize("pg_assistants", [{"migrated_primary": True}], indirect=True)


@pytest.fixture(autouse=True)
def proposal_database(monkeypatch):
    uri = os.environ.get("KOINON_CONTENT_SOURCES_TEST_PG_URL")
    if not uri:
        pytest.fail("Proposal integration tests require an explicitly owned PostgreSQL fixture")
    monkeypatch.setenv("KOINON_MEMORY_AUTHORITY_TEST_PG_URL", uri)


@pytest.fixture
async def assistants(pg_assistants):
    service, context, _ = pg_assistants
    return service, context


async def claim_document_run(service, context):
    parent = None
    for kind in ("workspace", "project", "collection", "source", "document"):
        parent = await service.catalog.create(
            "issuer|admin", "north", kind=kind, name=kind, parent_id=parent.id if parent else None
        )
    _, agent = await configured(service)
    thread = await service.create_thread("issuer|admin", "north", {"scope": {"asset_ids": [parent.id]}})
    await service.submit(
        "issuer|admin",
        "north",
        thread["id"],
        {"agent_id": agent["id"], "message": "Propose a clearer title", "client_request_id": "proposal"},
    )
    queue = context.get_bean(AssistantQueue)
    run = await queue.claim("proposal-worker")
    return run, parent


async def proposal_fixture(service, context):
    from koinon.assistants.proposals import CatalogProposals

    run, parent = await claim_document_run(service, context)
    proposals = context.get_bean(CatalogProposals)
    proposal = await proposals.propose(run.id, "proposal-worker", parent.id, {"name": "Reviewed title"})
    return proposals, proposal, run, parent


async def test_proposal_is_durable_read_only_until_explicit_owner_confirmation_and_replay_is_idempotent(
    assistants,
):
    from koinon.assistants.proposal_dtos import ProposalConfirmation

    service, context = assistants
    proposals, proposal, run, entry = await proposal_fixture(service, context)
    assert proposal.status == "pending" and proposal.before.name == "document"
    assert (await service.catalog.get("issuer|admin", "north", entry.id)).name == "document"
    for subject, tenant in (("issuer|other", "north"), ("issuer|outsider", "south")):
        with pytest.raises(AccessDenied):
            await proposals.get(subject, tenant, run.id, proposal.id)
    with pytest.raises(ConflictException):
        await proposals.confirm(
            "issuer|admin",
            "north",
            run.id,
            proposal.id,
            ProposalConfirmation(confirm=True, expected_revision=1),
        )
    await context.get_bean(AssistantQueue).finish(run.id, "proposal-worker")
    applied = await proposals.confirm(
        "issuer|admin", "north", run.id, proposal.id, ProposalConfirmation(confirm=True, expected_revision=1)
    )
    assert applied.status == "applied" and applied.revision == 2
    updated = await service.catalog.get("issuer|admin", "north", entry.id)
    assert updated.name == "Reviewed title"
    replay = await proposals.confirm(
        "issuer|admin", "north", run.id, proposal.id, ProposalConfirmation(confirm=True, expected_revision=1)
    )
    assert replay == applied
    assert (await service.catalog.get("issuer|admin", "north", entry.id)).updated_at == updated.updated_at


async def test_stale_resource_revoked_authority_and_superseded_attempt_deny_apply(assistants):
    from koinon.assistants.proposal_dtos import ProposalConfirmation

    service, context = assistants
    proposals, proposal, run, entry = await proposal_fixture(service, context)
    await context.get_bean(AssistantQueue).finish(run.id, "proposal-worker")
    await service.catalog.update("issuer|admin", "north", entry.id, {"description": "Concurrent edit"})
    with pytest.raises(ConflictException) as failure:
        await proposals.confirm(
            "issuer|admin",
            "north",
            run.id,
            proposal.id,
            ProposalConfirmation(confirm=True, expected_revision=1),
        )
    assert failure.value.code == "PROPOSAL_RESOURCE_CHANGED"
    assert (await service.catalog.get("issuer|admin", "north", entry.id)).name == "document"
    membership = await service.catalog.membership_repository.find_by_id("admin")
    membership.active = False
    await service.catalog.membership_repository.save(membership)
    with pytest.raises(AccessDenied):
        await proposals.confirm(
            "issuer|admin",
            "north",
            run.id,
            proposal.id,
            ProposalConfirmation(confirm=True, expected_revision=1),
        )


async def test_failed_catalog_audit_rolls_back_catalog_and_proposal_together(assistants, monkeypatch):
    from koinon.assistants.proposal_dtos import ProposalConfirmation
    from koinon.catalog.service import CatalogService

    service, context = assistants
    proposals, proposal, run, entry = await proposal_fixture(service, context)
    await context.get_bean(AssistantQueue).finish(run.id, "proposal-worker")
    monkeypatch.setattr(
        CatalogService, "_audit", AsyncMock(side_effect=RuntimeError("controlled storage failure"))
    )
    with pytest.raises(RuntimeError):
        await proposals.confirm(
            "issuer|admin",
            "north",
            run.id,
            proposal.id,
            ProposalConfirmation(confirm=True, expected_revision=1),
        )
    assert (await service.catalog.get("issuer|admin", "north", entry.id)).name == "document"
    assert (await proposals.get("issuer|admin", "north", run.id, proposal.id)).status == "pending"


async def test_proposals_cannot_escape_run_scope_and_cancel_never_mutates_resource(assistants):
    service, context = assistants
    proposals, proposal, run, entry = await proposal_fixture(service, context)
    other = await service.catalog.create(
        "issuer|admin", "north", kind="document", name="Other", parent_id=entry.parent_id
    )
    with pytest.raises(AccessDenied):
        await proposals.propose(run.id, "proposal-worker", other.id, {"name": "Escaped"})
    cancelled = await proposals.cancel("issuer|admin", "north", run.id, proposal.id, expected_revision=1)
    assert cancelled.status == "cancelled" and cancelled.revision == 2
    assert (
        await proposals.cancel("issuer|admin", "north", run.id, proposal.id, expected_revision=1) == cancelled
    )
    assert (await service.catalog.get("issuer|admin", "north", entry.id)).name == "document"
    run.attempts += 1
    await service.runs.save(run)
    with pytest.raises(ConflictException) as failure:
        await proposals.get("issuer|admin", "north", run.id, proposal.id)
    assert failure.value.code == "PROPOSAL_SUPERSEDED"


async def test_original_token_authority_is_required_and_confirm_requires_exact_boolean(assistants):
    from pydantic import ValidationError
    from pyfly.kernel import ServiceUnavailableException

    from koinon.assistants.proposal_dtos import ProposalConfirmation

    service, context = assistants
    proposals, proposal, run, entry = await proposal_fixture(service, context)
    run.access_token_id = "original-token"
    await service.runs.save(run)
    with pytest.raises(ServiceUnavailableException):
        await proposals.get("issuer|admin", "north", run.id, proposal.id)
    for confirm in (False, 1, "true"):
        with pytest.raises(ValidationError):
            ProposalConfirmation.model_validate({"confirm": confirm, "expected_revision": 1})


async def test_native_tool_can_only_propose_and_private_runs_cannot_expose_it(assistants):
    from koinon.assistants.execution import AssistantExecutor

    service, context = assistants
    proposals, proposal, run, entry = await proposal_fixture(service, context)
    executor = context.get_bean(AssistantExecutor)
    tools = await executor.tools(run.id, "proposal-worker", ["propose_catalog_update"])
    assert [tool.name for tool in tools] == ["propose_catalog_update"]
    value = await tools[0].execute(asset_id=entry.id, description="Clearer description")
    assert value["proposal"]["status"] == "pending" and value["requires_user_confirmation"] is True
    assert (await service.catalog.get("issuer|admin", "north", entry.id)).description == ""
    from test_attachment_execution import ref

    assert (
        await executor.tools(
            run.id,
            "proposal-worker",
            ["propose_catalog_update"],
            attachment_refs=(ref(),),
            private_search_enabled=False,
        )
        == []
    )


async def test_explicit_retry_cannot_revive_an_older_proposal_with_reused_attempt_number(assistants):
    service, context = assistants
    proposals, proposal, run, entry = await proposal_fixture(service, context)
    await service.cancel("issuer|admin", "north", run.id)
    await service.retry("issuer|admin", "north", run.id)
    claimed = await context.get_bean(AssistantQueue).claim("replacement-worker")
    assert claimed.id == run.id and claimed.attempts == 1
    with pytest.raises(ConflictException) as error:
        await proposals.get("issuer|admin", "north", run.id, proposal.id)
    assert error.value.code == "PROPOSAL_SUPERSEDED"


@pytest.mark.parametrize("change", ["expired", "replaced", "reset"])
async def test_worker_authority_change_after_event_rolls_back_proposal(assistants, monkeypatch, change):
    from datetime import timedelta

    from sqlalchemy import select, update

    from koinon.assistants.entities import ChatEvent, ChatRun, ToolResult
    from koinon.assistants.lifecycle import timestamp
    from koinon.integrations.content_sources.errors import SourceError
    from koinon.security.authority import primary_authority

    service, context = assistants
    proposals, proposal, run, entry = await proposal_fixture(service, context)
    before = await service.message_repository.find_by_id(run.message_id)
    artifacts = list(before.artifacts)
    original = service.record_event

    async def interrupt(current, kind, payload):
        await original(current, kind, payload)
        session = service.runs._require_session()
        if change == "reset":
            session.add(
                ChatEvent(
                    id="intervening-reset",
                    run_id=current.id,
                    sequence=current.sequence + 1,
                    type="message_reset",
                    data={},
                )
            )
            await session.flush()
        else:
            values = (
                {"lease_until": timestamp() - timedelta(seconds=1)}
                if change == "expired"
                else {"worker_id": "replacement-worker"}
            )
            await session.execute(update(ChatRun).where(ChatRun.id == current.id).values(**values))

    monkeypatch.setattr(service, "record_event", interrupt)
    with pytest.raises((ConflictException, SourceError)):
        await proposals.propose(run.id, "proposal-worker", entry.id, {"description": "Interrupted"})
    async with primary_authority(fresh=True):
        session = service.runs._require_session()
        retained = tuple(await session.scalars(select(ToolResult).where(ToolResult.run_id == run.id)))
        assert [row.id for row in retained if row.kind == "proposal"] == [proposal.id]
        assert (await service.message_repository.find_by_id(run.message_id)).artifacts == artifacts
        assert await session.get(ChatEvent, "intervening-reset") is None
        current = await service.runs.find_by_id(run.id)
        assert current.worker_id == "proposal-worker" and current.lease_until == run.lease_until


async def test_proposal_identity_bounds_use_database_fingerprints(assistants, record_property):
    from time import monotonic

    from sqlalchemy import event

    from koinon.assistants.entities import ToolResult
    from koinon.assistants.lifecycle import timestamp
    from koinon.assistants.memory.entities import ChatMemoryManifest
    from koinon.assistants.proposal_sources import _identity
    from koinon.integrations.content_sources.errors import SourceError
    from koinon.security.authority import primary_authority

    service, context = assistants
    _, _, run, _ = await proposal_fixture(service, context)
    async with primary_authority(read_only=False):
        session = service.runs._require_session()
        count = len((await _identity(service, run.id)).results)
        session.add_all(
            ToolResult(
                id=f"bounded-{index:04}",
                run_id=run.id,
                kind="observation",
                payload={"private": "x" * 1024},
            )
            for index in range(2000 - count)
        )
        await session.flush()
        session.add_all(
            ChatMemoryManifest(
                id=f"memory-{index:03}",
                generation_id=f"bounded-{index:04}",
                run_id=run.id,
                tenant_id="north",
                subject="issuer|admin",
                thread_id=run.thread_id,
                start_sequence=0,
                scope_sha256="a" * 64,
                manifest_json={"private": "y" * 1024},
                manifest_sha256="b" * 64,
                created_at=timestamp(),
            )
            for index in range(100)
        )
        await session.flush()
        statements = []

        def counted(connection, cursor, statement, parameters, execution_context, many):
            statements.append(statement)

        engine = session.get_bind()
        event.listen(engine, "before_cursor_execute", counted)
        started = monotonic()
        try:
            identity = await _identity(service, run.id)
        finally:
            elapsed = monotonic() - started
            event.remove(engine, "before_cursor_execute", counted)
        record_property("identity_queries_at_2000_results_100_manifests", len(statements))
        record_property("identity_seconds_at_bound", elapsed)
        assert len(identity.results) == 2000 and len(identity.memory) == 100
        assert all(isinstance(row[2], bytes) and len(row[2]) == 32 for row in identity.results)
        assert len(statements) == 9 and elapsed < 10
        session.add(ToolResult(id="result-overflow", run_id=run.id, kind="observation", payload={}))
        await session.flush()
        with pytest.raises(SourceError, match="size_exceeded"):
            await _identity(service, run.id)

        await session.delete(await session.get(ToolResult, "result-overflow"))
        session.add(
            ChatMemoryManifest(
                id="manifest-overflow",
                generation_id="bounded-0100",
                run_id=run.id,
                tenant_id="north",
                subject="issuer|admin",
                thread_id=run.thread_id,
                start_sequence=0,
                scope_sha256="a" * 64,
                manifest_json={},
                manifest_sha256="b" * 64,
                created_at=timestamp(),
            )
        )
        await session.flush()
        with pytest.raises(SourceError, match="size_exceeded"):
            await _identity(service, run.id)


async def test_local_candidate_and_ancestor_bounds_fail_closed(assistants, record_property):
    from sqlalchemy import event

    from koinon.assistants.proposal_sources import _local_entries
    from koinon.catalog.entities import CatalogEntry
    from koinon.integrations.content_sources.errors import SourceError
    from koinon.security.authority import primary_authority

    service, context = assistants
    _, _, _, entry = await proposal_fixture(service, context)
    async with primary_authority(read_only=False):
        session = service.runs._require_session()
        identifiers = tuple(f"candidate-{index:04}" for index in range(1000))
        session.add_all(
            CatalogEntry(
                id=identifier,
                tenant_id="north",
                name=identifier,
                kind="document",
                parent_id=entry.parent_id,
                workspace_id=entry.workspace_id,
                project_id=entry.project_id,
                created_by="issuer|admin",
            )
            for identifier in identifiers
        )
        await session.flush()
        statements = []

        def counted(connection, cursor, statement, parameters, execution_context, many):
            statements.append(statement)

        engine = session.get_bind()
        event.listen(engine, "before_cursor_execute", counted)
        try:
            state = await _local_entries(service, "north", identifiers)
        finally:
            event.remove(engine, "before_cursor_execute", counted)
        assert len(state) == 1004 and len(statements) == 1
        record_property("local_candidate_identity_queries_at_1000", len(statements))
        with pytest.raises(SourceError, match="size_exceeded"):
            await _local_entries(service, "north", (*identifiers, entry.id))
        source = await service.catalog.get("issuer|admin", "north", entry.parent_id)
        parent = source.parent_id
        for depth in range(14):
            identifier = f"ancestor-{depth:02}"
            session.add(
                CatalogEntry(
                    id=identifier,
                    tenant_id="north",
                    name=identifier,
                    kind="folder",
                    parent_id=parent,
                    workspace_id=entry.workspace_id,
                    project_id=entry.project_id,
                    created_by="issuer|admin",
                )
            )
            await session.flush()
            parent = identifier
        assert len(await _local_entries(service, "north", ("ancestor-12",))) == 16
        with pytest.raises(SourceError, match="access_denied"):
            await _local_entries(service, "north", ("ancestor-13",))


@pytest.mark.parametrize("command", ["propose", "get", "confirm", "cancel"])
async def test_remembered_origin_revocation_denies_every_proposal_command(assistants, command):
    from contextlib import contextmanager

    from sqlalchemy import event
    from sqlalchemy.sql.elements import Case, Cast, Label
    from test_personal_memory import memory_pair, token_row

    from koinon.assistants.entities import ChatMessage, ToolResult
    from koinon.assistants.lifecycle import timestamp
    from koinon.assistants.memory.entities import ChatMemoryManifest
    from koinon.assistants.proposal_dtos import ProposalConfirmation
    from koinon.assistants.proposals import CatalogProposals
    from koinon.security.authority import primary_authority
    from koinon.tokens.authorization import TokenRestriction
    from koinon.tokens.entities import PersonalToken
    from koinon.tokens.repositories import PersonalTokenRepository

    @contextmanager
    def protected_reads(engine):
        reads = []
        protected = (
            ToolResult.__table__.c.payload,
            ChatMessage.__table__.c.text,
            ChatMessage.__table__.c.artifacts,
            ChatMemoryManifest.__table__.c.manifest_json,
        )

        def raw_body(column):
            if any(getattr(column, "shares_lineage", lambda other: False)(value) for value in protected):
                return True
            if isinstance(column, Label):
                return raw_body(column.element)
            if isinstance(column, Cast):
                return raw_body(column.clause)
            if isinstance(column, Case):
                return any(raw_body(value) for _, value in column.whens) or raw_body(column.else_)
            return False

        def observe(connection, statement, multiparams, params, options):
            branches = getattr(statement, "selects", (statement,))
            for branch in branches:
                reads.extend(
                    str(column) for column in getattr(branch, "selected_columns", ()) if raw_body(column)
                )

        event.listen(engine, "before_execute", observe)
        try:
            yield reads
        finally:
            event.remove(engine, "before_execute", observe)

    service, context = assistants
    tokens = PersonalTokenRepository()
    await tokens.save(PersonalToken(**token_row("remembered-origin", ["catalog:read", "chat:use"])))
    service.catalog.restriction = TokenRestriction(tokens, service.catalog.catalog_repository)
    _, _, queue, memory, _, _, old, _, run, generation = await memory_pair(
        assistants, origin_token_id="remembered-origin"
    )
    manifest = await memory.repository.for_generation(generation)
    assert manifest.manifest_json["turns"][0]["run_id"] == old.id
    parent = None
    for kind in ("workspace", "project", "collection", "source", "document"):
        parent = await service.catalog.create(
            "issuer|admin", "north", kind=kind, name=kind, parent_id=parent.id if parent else None
        )
    proposals = context.get_bean(CatalogProposals)
    proposal = await proposals.propose(run.id, "pair-worker", parent.id, {"name": "Reviewed title"})
    assert (await proposals.get("issuer|admin", "north", run.id, proposal.id)).status == "pending"
    if command != "propose":
        await queue.finish(run.id, "pair-worker")
    token = await tokens.find_by_id("remembered-origin")
    token.revoked_at = timestamp()
    await tokens.save(token)
    async with primary_authority(fresh=True):
        engine = service.runs._require_session().get_bind()
    with protected_reads(engine) as payload_reads, pytest.raises(AccessDenied):
        if command == "propose":
            await proposals.propose(run.id, "pair-worker", parent.id, {"description": "Remembered facts"})
        elif command == "get":
            await proposals.get("issuer|admin", "north", run.id, proposal.id)
        elif command == "confirm":
            await proposals.confirm(
                "issuer|admin",
                "north",
                run.id,
                proposal.id,
                ProposalConfirmation(confirm=True, expected_revision=1),
            )
        else:
            await proposals.cancel("issuer|admin", "north", run.id, proposal.id, expected_revision=1)
    assert payload_reads == [], "Remembered-origin denial must precede protected proposal hydration"
    async with primary_authority(fresh=True):
        rows = await service.results.find_all(run_id=run.id, kind="proposal")
        assert [row.id for row in rows] == [proposal.id]
        assert rows[0].payload["data"]["status"] == "pending"
    assert (await service.catalog.get("issuer|admin", "north", parent.id)).name == "document"


@pytest.mark.parametrize("change", ["dependency_text", "future_consent"])
async def test_historical_proposal_final_check_preserves_material_but_not_future_consent(
    assistants, monkeypatch, change
):
    import copy

    from pyfly.security.context import SecurityContext
    from pyfly.security.context_holder import SecurityContextHolder
    from sqlalchemy import func, select, update
    from test_personal_memory import memory_pair, token_row

    from koinon.assistants import proposal_sources
    from koinon.assistants.entities import ChatEvent, ChatMessage, ToolResult
    from koinon.assistants.history.entities import ChatFolder
    from koinon.assistants.proposal_dtos import ProposalConfirmation
    from koinon.assistants.proposals import CatalogProposals
    from koinon.catalog.entities import AuditEvent, CatalogEntry
    from koinon.integrations.content_sources.errors import SourceError
    from koinon.security.authority import primary_authority
    from koinon.tokens.authorization import TokenRestriction
    from koinon.tokens.entities import PersonalToken
    from koinon.tokens.repositories import PersonalTokenRepository

    service, context = assistants
    tokens = PersonalTokenRepository()
    await tokens.save(
        PersonalToken(**token_row("historical-caller", ["catalog:read", "catalog:write", "chat:use"]))
    )
    service.catalog.restriction = TokenRestriction(tokens, service.catalog.catalog_repository)
    _, _, queue, memory, folder, _, old, _, run, generation = await memory_pair(assistants)
    manifest = await memory.repository.for_generation(generation)
    assert manifest.manifest_json["turns"][0]["run_id"] == old.id
    assert manifest.manifest_json["origin_token_id"] != "historical-caller"
    parent = None
    for kind in ("workspace", "project", "collection", "source", "document"):
        parent = await service.catalog.create(
            "issuer|admin", "north", kind=kind, name=kind, parent_id=parent.id if parent else None
        )
    proposals = context.get_bean(CatalogProposals)
    proposal = await proposals.propose(run.id, "pair-worker", parent.id, {"name": "Reviewed title"})
    await queue.finish(run.id, "pair-worker")
    replayed, barriers, final_checks = [], [], []
    original_replay = memory._authorize_replay_dependency
    original_local = memory._authorize_local
    original_audit = service.catalog._audit

    async def replay(value, ref, rows):
        replayed.append(ref.run_id)
        return await original_replay(value, ref, rows)

    async def local(*args, **kwargs):
        admission = proposal_sources._current.get()
        if admission is not None and admission.memory_recheck is not None:
            final_checks.append(tuple(kwargs.get("historical", ())))
        return await original_local(*args, **kwargs)

    monkeypatch.setattr(memory, "_authorize_replay_dependency", replay)
    monkeypatch.setattr(memory, "_authorize_local", local)
    caller = SecurityContext(
        user_id="admin", attributes={"iss": "issuer", "sub": "admin", "koinon_token_id": "historical-caller"}
    )
    with SecurityContextHolder.using(caller):
        assert (await proposals.get("issuer|admin", "north", run.id, proposal.id)).status == "pending"
    assert old.id in replayed

    async def snapshot():
        async with primary_authority(fresh=True):
            session = service.runs._require_session()
            entry = (
                await session.execute(
                    select(CatalogEntry.name, CatalogEntry.mutation_revision).where(
                        CatalogEntry.id == parent.id
                    )
                )
            ).one()
            payload = await session.scalar(select(ToolResult.payload).where(ToolResult.id == proposal.id))
            events = await session.scalar(
                select(func.count()).select_from(ChatEvent).where(ChatEvent.run_id == run.id)
            )
            audits = await session.scalar(select(func.count()).select_from(AuditEvent))
            text = await session.scalar(select(ChatMessage.text).where(ChatMessage.id == old.user_message_id))
            consent = (
                await session.execute(
                    select(ChatFolder.memory_enabled, ChatFolder.revision).where(
                        ChatFolder.id == folder["id"]
                    )
                )
            ).one()
            return {
                "entry": tuple(entry),
                "proposal": copy.deepcopy(payload),
                "events": events,
                "audits": audits,
                "dependency_text": text,
                "consent": tuple(consent),
            }

    before = await snapshot()

    async def change_after_audit(subject, tenant, action, resource, details):
        await original_audit(subject, tenant, action, resource, details)
        if action == "catalog.updated":
            admission = proposal_sources._current.get()
            assert admission.local_authority is not None and admission.memory_recheck is not None
            barriers.append(action)
            session = service.runs._require_session()
            statement = (
                update(ChatMessage)
                .where(ChatMessage.id == old.user_message_id)
                .values(text=before["dependency_text"] + " Changed retained material.")
                if change == "dependency_text"
                else update(ChatFolder)
                .where(ChatFolder.id == folder["id"])
                .values(memory_enabled=False, revision=ChatFolder.revision + 1)
            )
            await session.execute(statement.execution_options(synchronize_session=False))
            await session.flush()

    monkeypatch.setattr(service.catalog, "_audit", change_after_audit)
    result, denied = None, None
    final_checks.clear()
    with SecurityContextHolder.using(caller):
        try:
            result = await proposals.confirm(
                "issuer|admin",
                "north",
                run.id,
                proposal.id,
                ProposalConfirmation(confirm=True, expected_revision=1),
            )
        except (AccessDenied, SourceError) as error:
            denied = error
    after = await snapshot()
    assert barriers == ["catalog.updated"]
    if change == "dependency_text":
        assert denied is not None, {
            "returned": result.status if result else None,
            "final_checks": len(final_checks),
            "entry_before": before["entry"],
            "entry_after": after["entry"],
            "proposal_status": after["proposal"]["data"]["status"],
            "events_added": after["events"] - before["events"],
            "audits_added": after["audits"] - before["audits"],
            "dependency_changed": after["dependency_text"] != before["dependency_text"],
        }
        assert result is None and after == before
    else:
        assert denied is None and result.status == "applied"
        assert after["entry"] == ("Reviewed title", before["entry"][1] + 1)
        assert after["proposal"]["data"]["status"] == "applied"
        assert after["dependency_text"] == before["dependency_text"]
        assert after["consent"] == (False, before["consent"][1] + 1)
        assert after["events"] == before["events"] + 1 and after["audits"] == before["audits"] + 1

async def test_native_worker_reports_review_required_for_a_catalog_proposal(assistants, monkeypatch):
    from test_mandatory_provenance import exercise_native_answer_policy

    await exercise_native_answer_policy(assistants, monkeypatch, "proposal")
