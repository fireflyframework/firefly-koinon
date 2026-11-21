# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Proposal authority uses actual PostgreSQL transactions and revocation services."""

import asyncio
import importlib.util
import json
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import psycopg
import pytest
from pyfly.security.context import SecurityContext
from pyfly.security.context_holder import SecurityContextHolder
from sqlalchemy import event, func, select, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.sql.elements import Case, Cast, Label
from sqlalchemy.sql.selectable import CompoundSelect

from koinon.assistants.entities import ToolResult
from koinon.assistants.lifecycle import timestamp
from koinon.assistants.proposal_dtos import ProposalConfirmation
from koinon.assistants.proposals import CatalogProposals
from koinon.assistants.queue import AssistantQueue
from koinon.assistants.service import AssistantService
from koinon.assistants.settings import AssistantSettings
from koinon.authorized_applications.entities import AuthorizedApplication
from koinon.authorized_applications.repositories import AuthorizedApplicationRepository
from koinon.authorized_applications.service import AuthorizedApplicationService
from koinon.catalog.entities import AuditEvent
from koinon.catalog.errors import AccessDenied
from koinon.catalog.service import CatalogService
from koinon.integrations.content_sources.read_service import SourceReader, SourceReadOperation
from koinon.mcp_applications.authority import McpOAuthClientAuthority
from koinon.mcp_applications.dtos import McpOAuthClientInput, McpOAuthClientPatch, McpOAuthScope
from koinon.mcp_applications.service import McpOAuthClientRegistry
from koinon.security.authority import primary_authority
from koinon.security.policy_reads import snapshot_values
from koinon.tokens.authorization import TokenRestriction
from koinon.tokens.entities import PersonalToken
from koinon.tokens.repositories import PersonalTokenRepository
from koinon.tokens.service import PersonalTokenService
from tests.integrations.content_sources.retained_reader_fixture import charge_seeded_batch, single_item_batch

pytestmark = pytest.mark.integration
ISSUER = "https://identity.example.test/realms/koinon"
OWNER = f"{ISSUER}|admin"


@pytest.fixture
def proposal_app(tmp_path, monkeypatch, request, record_property):
    path = Path(__file__).parents[1] / "web/http_fixtures.py"
    specification = importlib.util.spec_from_file_location("proposal_http_fixture", path)
    assert specification is not None and specification.loader is not None
    fixture = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(fixture)
    with fixture.postgres_primary(tmp_path, monkeypatch, record_property, role="api") as primary:
        for client in fixture._client(tmp_path, monkeypatch, request, primary=primary):
            client.proposal_database_uri = (
                make_url(primary[0]).set(drivername="postgresql").render_as_string(hide_password=False)
            )
            yield client


@contextmanager
def principal(token_id=None):
    attributes = {"iss": ISSUER, "sub": "admin"}
    if token_id:
        attributes["koinon_token_id"] = token_id
    with SecurityContextHolder.using(SecurityContext(user_id="admin", attributes=attributes)):
        yield


async def pending(context, *, kind="document", setup=None, changes=None, finish=True):
    catalog = context.get_bean(CatalogService)
    entry = None
    hierarchy = (
        ("workspace", "project", "collection")
        if setup
        else ("workspace", "project", "collection", "source", kind)
    )
    for entry_kind in hierarchy:
        entry = await catalog.create(
            OWNER, "north", kind=entry_kind, name=entry_kind, parent_id=entry.id if entry else None
        )
    assistants = context.get_bean(AssistantService)
    proposals = context.get_bean(CatalogProposals)
    if setup is not None:
        entry = await setup(proposals, kind, entry)
    assert entry is not None
    context.get_bean(AssistantSettings).allowed_provider_hosts = ["127.0.0.1"]
    provider = await assistants.save_provider(
        OWNER,
        "north",
        {
            "name": "Controlled",
            "kind": "ollama",
            "base_url": "http://127.0.0.1:11434/v1",
            "model_ids": ["unused"],
        },
    )
    agent = await assistants.save_agent(
        OWNER,
        "north",
        {
            "name": "Controlled",
            "provider_id": provider["id"],
            "model_id": "unused",
        },
    )
    thread = await assistants.create_thread(
        OWNER, "north", {"scope": {"workspace_id": entry.workspace_id, "asset_ids": [entry.id]}}
    )
    await assistants.submit(
        OWNER,
        "north",
        thread["id"],
        {
            "agent_id": agent["id"],
            "message": "Review the title",
            "client_request_id": "proposal-race",
            **(
                {"reader_source_connections": [{"provider": "google_drive", "connection_id": "connection"}]}
                if setup is not None
                else {}
            ),
        },
    )
    queue = context.get_bean(AssistantQueue)
    run = await queue.claim("proposal-race")
    proposal = await proposals.propose(
        run.id, "proposal-race", entry.id, changes or {"name": "Reviewed title"}
    )
    if finish:
        await queue.finish(run.id, "proposal-race")
    return proposals, proposal, run.id, entry


def test_proposal_patch_drift_during_entry_comparison_is_not_resealed(proposal_app, monkeypatch):
    from koinon.assistants import proposal_sources
    from koinon.assistants.entities import ChatEvent
    from koinon.catalog.entities import CatalogEntry
    from koinon.integrations.content_sources.errors import SourceError

    class ProbeStopped(Exception):
        pass

    async def exercise():
        context = proposal_app.native_app.state.context
        with principal():
            proposals, proposal, run_id, entry = await pending(context)

            async def snapshot():
                async with primary_authority(read_only=True, fresh=True):
                    session = proposals.assistants.runs._require_session()
                    target = (
                        await session.execute(
                            select(CatalogEntry.name, CatalogEntry.mutation_revision).where(
                                CatalogEntry.id == entry.id
                            )
                        )
                    ).one()
                    payload = await session.scalar(
                        select(ToolResult.payload).where(ToolResult.id == proposal.id)
                    )
                    events = await session.scalar(
                        select(func.count()).select_from(ChatEvent).where(ChatEvent.run_id == run_id)
                    )
                    audits = await session.scalar(select(func.count()).select_from(AuditEvent))
                    return tuple(target), payload, events, audits

            before = await snapshot()
            original_consume = proposal_sources.consume_mutation
            original_compare = proposal_sources._confirm_entries
            state = {"comparing_mutation": False, "changed": False, "accepted": False, "blocked": False}

            async def compare(admission, **options):
                result = await original_compare(admission, **options)
                if state["comparing_mutation"]:
                    assert admission.expected_patch is not None
                    admission.expected_patch["name"] = "Unapproved replacement"
                    state["changed"] = True
                return result

            async def consume(catalog, **options):
                state["comparing_mutation"] = True
                try:
                    state["accepted"] = await original_consume(catalog, **options)
                except SourceError as denied:
                    assert denied.code == "authority_changed"
                    state["blocked"] = True
                finally:
                    state["comparing_mutation"] = False
                # Stop at the capability boundary so the probe can never reach a catalog write.
                raise ProbeStopped()

            monkeypatch.setattr(proposal_sources, "_confirm_entries", compare)
            monkeypatch.setattr(proposal_sources, "consume_mutation", consume)
            with pytest.raises(ProbeStopped):
                await proposals.confirm(
                    OWNER,
                    "north",
                    run_id,
                    proposal.id,
                    ProposalConfirmation(confirm=True, expected_revision=1),
                )
            assert await snapshot() == before
            assert state["changed"] and state["blocked"] and not state["accepted"], state

    proposal_app.portal.call(exercise)


@pytest.mark.parametrize("command", ["propose", "get", "confirm", "cancel"])
def test_protected_selects_follow_completed_local_policies(proposal_app, monkeypatch, command):
    from pyfly.data.relational.datasource_registry import DataSourceRegistry

    from koinon.assistants import proposal_sources
    from koinon.assistants.entities import ChatMessage, ChatThread
    from koinon.assistants.memory.entities import ChatMemoryManifest
    from koinon.assistants.memory.service import PersonalConversationMemory
    from koinon.catalog.entities import CatalogEntry
    from koinon.knowledge.attachments.authority import AttachmentAuthority
    from koinon.knowledge.attachments.data import AttachmentData
    from koinon.knowledge.attachments.repositories import AttachmentLinkRepository, AttachmentRepository
    from koinon.knowledge.attachments.service import AttachmentService
    from koinon.knowledge.attachments.settings import AttachmentSettings
    from koinon.knowledge.service import KnowledgeFacade, KnowledgeSettings

    violations, hydrated, memory_checked, attachments_checked = [], set(), set(), set()
    protected = tuple(
        model.__table__.c[name]
        for model, name in (
            (ToolResult, "payload"),
            (ChatMessage, "text"),
            (ChatMessage, "artifacts"),
            (ChatMemoryManifest, "manifest_json"),
            (ChatThread, "title"),
            (CatalogEntry, "name"),
            (CatalogEntry, "description"),
        )
    )

    def protected_columns(column):
        if isinstance(column, Label):
            return protected_columns(column.element)
        if isinstance(column, Cast):
            return protected_columns(column.clause)
        if isinstance(column, Case):
            return set().union(
                *(protected_columns(result) for _, result in column.whens), protected_columns(column.else_)
            )
        if getattr(column, "table", None) is not None:
            return {(source.table.name, source.name) for source in protected if column.shares_lineage(source)}
        # A JSON field extraction or database-side digest returns an identity,
        # whereas casts/CASE wrappers can still return the complete protected body.
        return set()

    def protected_selection(statement):
        if isinstance(statement, CompoundSelect):
            return set().union(*(protected_selection(part) for part in statement.selects))
        return set().union(
            *(protected_columns(column) for column in getattr(statement, "selected_columns", ()))
        )

    def observe_sql(connection, statement, multiparams, params, execution_options):
        admission = proposal_sources._current.get()
        if admission is None:
            return
        selected = protected_selection(statement)
        if selected:
            hydrated.add(admission)
            if admission not in memory_checked or admission not in attachments_checked:
                violations.append((admission.command, sorted(selected)))

    async def exercise():
        with principal():
            context = proposal_app.native_app.state.context
            proposals, proposal, run_id, entry = await pending(context, finish=command != "propose")
            service = proposals.assistants
            attachments = AttachmentService(
                AttachmentAuthority(
                    service.threads,
                    service.scope_policy,
                    KnowledgeFacade(service.catalog, None, None, KnowledgeSettings()),
                ),
                AttachmentData(context.get_bean(DataSourceRegistry)),
                AttachmentRepository(),
                None,
                AttachmentLinkRepository(),
                None,
                AttachmentSettings(),
                service.runs,
                service.message_repository,
                None,
            )
            service.attachments = attachments
            original_attachment = attachments.for_run
            original_memory = PersonalConversationMemory._authorize_proposal_identity

            async def check_attachments(*args, **kwargs):
                result = await original_attachment(*args, **kwargs)
                admission = proposal_sources._current.get()
                if admission is not None:
                    attachments_checked.add(admission)
                return result

            async def check_memory(self, *args, **kwargs):
                result = await original_memory(self, *args, **kwargs)
                admission = proposal_sources._current.get()
                if admission is not None:
                    memory_checked.add(admission)
                return result

            monkeypatch.setattr(attachments, "for_run", check_attachments)
            monkeypatch.setattr(PersonalConversationMemory, "_authorize_proposal_identity", check_memory)
            event.listen(Engine, "before_execute", observe_sql)
            try:
                if command == "propose":
                    await proposals.propose(run_id, "proposal-race", entry.id, {"description": "Reviewed"})
                elif command == "get":
                    await proposals.get(OWNER, "north", run_id, proposal.id)
                elif command == "confirm":
                    await proposals.confirm(
                        OWNER,
                        "north",
                        run_id,
                        proposal.id,
                        ProposalConfirmation(expected_revision=1, confirm=True),
                    )
                else:
                    await proposals.cancel(OWNER, "north", run_id, proposal.id, expected_revision=1)
            finally:
                event.remove(Engine, "before_execute", observe_sql)

    proposal_app.portal.call(exercise)
    assert len(hydrated) == 2, "Both command and fresh-output units must hydrate protected rows"
    assert not violations, f"Protected SQL ran before completed real policies: {violations}"


async def credential(context, entry, kind):
    scopes: list[McpOAuthScope] = ["catalog:read", "catalog:write", "chat:use"]
    registration = None
    client_id, snapshot = "controlled-client", None
    if kind.startswith("oauth"):
        registration = (
            await context.get_bean(McpOAuthClientRegistry).create(
                OWNER,
                "north",
                McpOAuthClientInput(
                    name="Controlled client",
                    client_type="confidential",
                    redirect_uris=["https://client.example.test/callback"],
                    scopes=scopes,
                ),
            )
        ).client
        client_id = registration.client_id
        authority = context.get_bean(McpOAuthClientAuthority)
        snapshot = authority.snapshot(await authority.resolve(client_id))
    app = None
    if kind != "personal":
        app = await context.get_bean(AuthorizedApplicationRepository).save(
            AuthorizedApplication(
                id="proposal-application",
                subject=OWNER,
                client_id=client_id,
                name="Controlled connection",
                resource="https://koinon.example.test/mcp",
                tenant_id="north",
                tenant_name="North",
                workspace_id=entry.workspace_id,
                workspace_name="Workspace",
                scopes=scopes,
                client_registration=snapshot,
                connected_at=timestamp(),
                expires_at=timestamp() + timedelta(hours=2),
            )
        )
    token = await context.get_bean(PersonalTokenRepository).save(
        PersonalToken(
            id="proposal-credential",
            subject=OWNER,
            tenant_id="north",
            name="Controlled credential",
            token_hash="e" * 64,
            prefix="redacted",
            scopes=scopes,
            purpose="application" if app else "personal",
            authorized_application_id=app.id if app else None,
            workspace_ids=[entry.workspace_id] if app else None,
            expires_at=timestamp() + timedelta(hours=1),
        )
    )

    async def revoke():
        with principal():
            if kind == "personal":
                await context.get_bean(PersonalTokenService).revoke(OWNER, token.id)
            elif kind == "application":
                assert app is not None
                await context.get_bean(AuthorizedApplicationService).revoke(OWNER, app.id)
            elif kind == "oauth_rotate":
                assert registration is not None
                await context.get_bean(McpOAuthClientRegistry).rotate_secret(
                    OWNER, "north", registration.id, 1
                )
            else:
                assert registration is not None
                patch = (
                    McpOAuthClientPatch(expected_revision=1, enabled=False)
                    if kind == "oauth_disable"
                    else McpOAuthClientPatch(expected_revision=1, name="Updated client")
                )
                await context.get_bean(McpOAuthClientRegistry).update(OWNER, "north", registration.id, patch)

    return token.id, revoke


async def blocked_on_database_lock(uri, pid):
    async with asyncio.timeout(10):
        async with await psycopg.AsyncConnection.connect(uri, autocommit=True) as observer:
            while True:
                cursor = await observer.execute(
                    "SELECT wait_event_type, pg_blocking_pids(pid) FROM pg_stat_activity WHERE pid=%s", (pid,)
                )
                row = await cursor.fetchone()
                if row is not None and row[0] == "Lock" and row[1]:
                    return row[1]


@pytest.mark.parametrize("kind", ["personal", "application", "oauth_update", "oauth_disable", "oauth_rotate"])
@pytest.mark.parametrize("order", ["revocation_first", "proposal_first"])
@pytest.mark.parametrize("credential_use", ["caller", "origin"])
def test_real_revocation_and_proposal_commit_orders(proposal_app, monkeypatch, kind, order, credential_use):
    async def exercise():
        context = proposal_app.native_app.state.context
        proposals, proposal, run_id, entry = await pending(context)
        token_id, revoke = await credential(context, entry, kind)
        if credential_use == "origin":
            await proposals.assistants.results.save(
                ToolResult(
                    id="contributing-origin",
                    run_id=run_id,
                    kind="observation",
                    payload={"asset_ids": [entry.id], "origin_token_id": token_id},
                )
            )
        restriction = context.get_bean(TokenRestriction)
        # Populate immutable policy caches before admission; the write must own a new unit/session.
        with principal(token_id):
            async with primary_authority(fresh=True):
                preflight = await restriction.grant(OWNER)
                assert preflight.id == token_id
                observations = snapshot_values(restriction, "tokens")
                assert observations is not None and observations[token_id] is preflight
        original_admission = SourceReader._proposal_admission
        original_fence = SourceReadOperation.local_fence
        revocation_task = None
        blockers, prewarmed = [], []
        start, identified = asyncio.Event(), asyncio.Event()
        pid = None

        async def revoker():
            nonlocal pid
            await start.wait()
            async with primary_authority(read_only=False):
                session = proposals.assistants.runs._require_session()
                await session.execute(text("SET LOCAL lock_timeout = '10s'"))
                pid = await session.scalar(select(func.pg_backend_pid()))
                identified.set()
                await revoke()

        async def revoke_before_fence(self, *args):
            result = await original_admission(self, *args)
            await revoke()
            return result

        @asynccontextmanager
        async def fenced(self):
            assert revocation_task is not None
            async with original_fence(self):
                with principal(token_id):
                    prewarmed.append(await restriction.grant(OWNER))
                    assert snapshot_values(restriction, "tokens") is None
                start.set()
                await asyncio.wait_for(identified.wait(), 10)
                blockers.extend(await blocked_on_database_lock(proposal_app.proposal_database_uri, pid))
                assert not revocation_task.done()
                yield
            await asyncio.wait_for(revocation_task, 10)

        if order == "revocation_first":
            monkeypatch.setattr(SourceReader, "_proposal_admission", revoke_before_fence)
        else:
            revocation_task = asyncio.create_task(revoker())
            monkeypatch.setattr(SourceReadOperation, "local_fence", fenced)
        denied = None
        try:
            with principal(token_id if credential_use == "caller" else None):
                try:
                    await asyncio.wait_for(
                        proposals.confirm(
                            OWNER,
                            "north",
                            run_id,
                            proposal.id,
                            ProposalConfirmation(confirm=True, expected_revision=1),
                        ),
                        20,
                    )
                except AccessDenied as error:
                    if error.code != "TOKEN_UNAVAILABLE":
                        raise
                    denied = error
        finally:
            if revocation_task is not None and not revocation_task.done():
                revocation_task.cancel()
                await asyncio.gather(revocation_task, return_exceptions=True)
        monkeypatch.setattr(SourceReader, "_proposal_admission", original_admission)
        monkeypatch.setattr(SourceReadOperation, "local_fence", original_fence)
        assert denied is not None and denied.code == "TOKEN_UNAVAILABLE"
        row = await proposals.assistants.results.find_by_id(proposal.id)
        assert row.payload["data"]["status"] == ("pending" if order == "revocation_first" else "applied")
        current = await context.get_bean(CatalogService).get(OWNER, "north", entry.id)
        assert current.name == ("document" if order == "revocation_first" else "Reviewed title")
        if order == "proposal_first":
            assert revocation_task is not None
            assert blockers and len(prewarmed) == 1 and revocation_task.done()
        async with primary_authority(fresh=True):
            audit = tuple(
                await proposals.assistants.runs._require_session().scalars(
                    select(AuditEvent.action).where(
                        AuditEvent.action.in_(
                            (
                                "token.revoked",
                                "application.revoked",
                                "mcp.client.updated",
                                "mcp.client.secret_rotated",
                            )
                        )
                    )
                )
            )
        assert len(audit) == 1

    proposal_app.portal.call(exercise)


async def retain_import(proposals, kind, parent):
    """Use the production baseline protocol; provider/native receipts are controlled boundaries."""
    from koinon.catalog.entities import CatalogEntry
    from koinon.integrations.content_sources.entities import PersonalSourceConnection
    from koinon.integrations.content_sources.import_entities import SourceImportAttempt
    from koinon.integrations.content_sources.mapping_entities import SourceMapping, SourceObject
    from koinon.integrations.content_sources.publication_baselines import SourcePublicationBaselines
    from koinon.integrations.content_sources.read_authority import source_authority
    from koinon.integrations.content_sources.sync_entities import (
        SourceImportedAsset,
        SourceImportedVersion,
        SourceMappingPolicy,
        SourcePolicyOperation,
        SourceSyncObservation,
        SourceSyncRun,
        SourceSyncState,
        SourceSyncWork,
    )
    from koinon.jobs.entities import Job
    from koinon.knowledge.bulk.entities import BulkBatch, BulkItem, BulkTableReservation
    from koinon.knowledge.bulk.ports import (
        NativeCommit,
        NativeTableCommit,
        SourceIntakeAdmission,
        SourceIntakeItem,
    )
    from koinon.knowledge.bulk.structured_dtos import StructuredTablePlan
    from koinon.knowledge.entities import DomainBinding

    async with primary_authority(read_only=False):
        session = proposals.assistants.runs._require_session()
        targets = []
        entries = [("import-source", "source", parent.id), ("import-asset", kind, "import-source")]
        if kind == "dataset":
            entries.extend(
                (
                    ("native-version", "index_version", "import-asset"),
                    ("import-table", "table", "import-asset"),
                )
            )
        for identifier, entry_kind, parent_id in entries:
            row = CatalogEntry(
                id=identifier,
                tenant_id="north",
                kind=entry_kind,
                name=entry_kind,
                parent_id=parent_id,
                workspace_id=parent.workspace_id,
                project_id=parent.project_id,
                status="pending",
                created_by=OWNER,
            )
            session.add(row)
            await session.flush()
            targets.append(row)
        source, entry = targets[:2]
        connection = PersonalSourceConnection(
            id="connection",
            tenant_id="north",
            owner=OWNER,
            provider="google_drive",
            status="connected",
            revision=1,
            external_subject="provider-admin",
            issuer="https://accounts.google.com",
            config_fingerprint="f" * 64,
            secret_ciphertext=b"controlled-grant",
            scopes=["openid", "drive.readonly"],
        )
        session.add(connection)
        await session.flush()
        session.add(
            SourceMapping(
                id="mapping",
                tenant_id="north",
                owner=OWNER,
                connection_id=connection.id,
                provider=connection.provider,
                issuer=connection.issuer,
                external_subject=connection.external_subject,
                config_fingerprint=connection.config_fingerprint,
                drive_id="drive",
                root_id="root",
                workspace_id=entry.workspace_id,
                project_id=entry.project_id,
                parent_id=source.parent_id,
                request_json={"recursive": True, "removal_policy": "retire"},
                request_sha256="a" * 64,
                status="active",
                revision=1,
                reviewed_at=timestamp(),
            )
        )
        await session.flush()
        session.add(
            SourceObject(
                id="origin",
                tenant_id="north",
                mapping_id="mapping",
                item_id="remote-file",
                generation=1,
                mapping_revision=1,
                remote_version="v1",
                state="pending",
            )
        )
        admission = SourceIntakeAdmission(
            "north",
            OWNER,
            "mapping",
            1,
            1,
            "import-run",
            (entry.workspace_id, entry.project_id, parent.id),
            (SourceIntakeItem("origin", 1, "v1", "import-observation", "import-work", 1, 0, "a" * 64),),
        )
        batch = single_item_batch(
            "batch",
            OWNER,
            client_item_id="remote-file",
            filename="report.txt" if entry.kind == "document" else "report.csv",
            mode=entry.kind,
            size_bytes=7,
            sha256="d" * 64,
            destination=admission.destination,
            admission=admission,
        )
        session.add(BulkBatch(**batch, tenant_id="north", expires_at=timestamp() + timedelta(days=1)))
        await session.flush()
        item = BulkItem(
            id="item",
            batch_id="batch",
            ordinal=0,
            **batch["request_json"]["items"][0],
            source_id=source.id,
            asset_id=entry.id,
            status="awaiting_upload",
            native_workspace_id="native-space",
            reservation_json={
                "native_dataset_id": "11111111-1111-4111-8111-111111111111",
                "native_file_id": "22222222-2222-4222-8222-222222222222",
                "catalog_file_version_id": "native-version",
            }
            if kind == "dataset"
            else None,
        )
        session.add(item)
        await session.flush()
        await charge_seeded_batch(session, "north", batch)
        domain = "canon" if entry.kind == "document" else "structured"
        attempt = SourceImportAttempt(
            id="attempt",
            tenant_id="north",
            mapping_id="mapping",
            mapping_revision=1,
            object_id="origin",
            generation=1,
            intake_item_id="item",
            provider="google_drive",
            external_subject="provider-admin",
            drive_id="drive",
            remote_item_id="remote-file",
            remote_version="v1",
            source_id=source.id,
            asset_id=entry.id,
            sha256="d" * 64,
            size_bytes=7,
        )
        session.add(attempt)
        await session.flush()
        authority, digest = source_authority(connection)
        policy = SourceMappingPolicy(
            id="policy",
            tenant_id="north",
            owner=OWNER,
            mapping_id="mapping",
            revision=1,
            mapping_revision=1,
            authority_sha256=digest,
            policy_json={"authority": authority},
            policy_sha256="b" * 64,
            root_ancestry_json=["root"],
            review_id="review",
            review_digest="c" * 64,
            review_expires_at=timestamp() + timedelta(days=1),
        )
        session.add(policy)
        await session.flush()
        policy.accepted_by, policy.accepted_session_hash = OWNER, "d" * 64
        policy.accepted_operation_id, policy.accepted_at = "11111111-1111-4111-8111-111111111111", timestamp()
        session.add(
            SourcePolicyOperation(
                id="policy-receipt",
                tenant_id="north",
                owner=OWNER,
                operation_id="11111111-1111-4111-8111-111111111111",
                action="apply",
                mapping_id="mapping",
                policy_id="policy",
                expected_policy_revision=1,
                result_policy_revision=1,
                payload_sha256="e" * 64,
                result_json={
                    "schema": "koinon.source-policy-operation.v1",
                    "receipt_id": "policy-receipt",
                    "operation_id": "11111111-1111-4111-8111-111111111111",
                    "action": "apply",
                    "mapping_id": "mapping",
                    "policy_id": "policy",
                    "expected_policy_revision": 1,
                    "result_policy_revision": 1,
                    "review_digest": policy.review_digest,
                    "review_expires_at": policy.review_expires_at.isoformat(),
                    "disposition": "accepted",
                },
            )
        )
        session.add(SourceSyncState(mapping_id="mapping", tenant_id="north", accepted_policy_id="policy"))
        await session.flush()
        job = Job(
            id="import-job",
            tenant_id="north",
            resource_id="mapping",
            kind="content.source.reconcile",
            idempotency_key="import",
            payload_hash="a" * 64,
            payload={},
        )
        session.add(job)
        await session.flush()
        session.add(
            SourceSyncRun(
                id="import-run",
                tenant_id="north",
                mapping_id="mapping",
                policy_id="policy",
                mapping_revision=1,
                connection_revision=1,
                job_id=job.id,
                trigger_kind="manual",
                operation_id="import",
                payload_sha256="b" * 64,
                page_sequence=0,
                scan_generation=1,
            )
        )
        work = SourceSyncWork(
            id="import-work",
            tenant_id="north",
            mapping_id="mapping",
            object_id="origin",
            generation=1,
            remote_version="v1",
            event_sha256="a" * 64,
            attempt_id=attempt.id,
        )
        session.add(work)
        await session.flush()
        session.add(
            SourceSyncObservation(
                id="import-observation",
                tenant_id="north",
                mapping_id="mapping",
                run_id="import-run",
                page_sequence=1,
                item_sequence=0,
                object_id="origin",
                generation=1,
                remote_version="v1",
                event_json={},
                event_sha256="a" * 64,
                work_id=work.id,
            )
        )
        await session.flush()
        source_run = await session.get(SourceSyncRun, "import-run")
        source_run.page_sequence = 1
        await session.flush()
        baselines = SourcePublicationBaselines(session)
        await baselines.pin_created_targets(attempt, admission, item)
        members = ()
        tables: tuple[NativeTableCommit, ...] = ()
        if kind == "dataset":
            reservation = BulkTableReservation(
                item_id=item.id,
                ordinal=0,
                table_id="33333333-3333-4333-8333-333333333333",
                snapshot_id="44444444-4444-4444-8444-444444444444",
                catalog_table_id="import-table",
                name="Rows",
            )
            session.add(reservation)
            await session.flush()
            await baselines.pin_members(attempt, (reservation.catalog_table_id,))
            members = (
                StructuredTablePlan(
                    ordinal=0,
                    table_id=UUID(reservation.table_id),
                    snapshot_id=UUID(reservation.snapshot_id),
                    catalog_table_id=reservation.catalog_table_id,
                    name=reservation.name,
                    member_key="csv:0",
                    parser_fingerprint="koinon.source-member-locators.v1",
                ),
            )
            tables = (
                NativeTableCommit(
                    reservation.catalog_table_id, reservation.table_id, reservation.snapshot_id, 1, 1
                ),
            )
        binding = await baselines.freeze(attempt, admission, item, members=members)
        receipt = NativeCommit(
            domain,
            "native-space",
            "native-source" if kind == "document" else "11111111-1111-4111-8111-111111111111",
            "native-source" if kind == "document" else "11111111-1111-4111-8111-111111111111",
            "d" * 64,
            7,
            source_version_id="native-version" if kind == "document" else None,
            extraction_id="extraction" if kind == "document" else None,
            file_version_id="native-version" if kind == "dataset" else None,
            native_file_id="22222222-2222-4222-8222-222222222222" if kind == "dataset" else None,
            tables=tables,
            source_attempt_id=attempt.id,
            source_publication_sha256=binding.descriptor_sha256,
        )
        await baselines.open(attempt, receipt)
        for target in targets:
            target.status = "ready"
            native_id, details = receipt.native_source_id, {}
            if target.id == entry.id:
                native_id = receipt.native_asset_id
            elif target.kind == "index_version":
                native_id = receipt.native_file_id
            elif target.kind == "table":
                table = next(iter(tables))
                native_id = table.table_id
                details = {"file_id": receipt.native_file_id, "snapshot_id": table.snapshot_id}
            if kind == "document":
                details = {"source_version_id": "native-version", "extraction_id": "extraction"}
            session.add(
                DomainBinding(
                    id=target.id + "-binding",
                    tenant_id="north",
                    catalog_id=target.id,
                    workspace_id=entry.workspace_id,
                    domain=domain,
                    entity_kind=target.kind,
                    native_id=native_id,
                    native_workspace_id="native-space",
                    details_json=details,
                    created_by=OWNER,
                )
            )
        await session.flush()
        digest = await baselines.acknowledge(attempt, receipt)
        attempt.receipt_json, attempt.committed_at = json.loads(json.dumps(asdict(receipt))), timestamp()
        session.add(
            SourceImportedAsset(
                asset_id=entry.id, tenant_id="north", source_id=source.id, initial_attempt_id=attempt.id
            )
        )
        session.add(
            SourceImportedVersion(
                attempt_id=attempt.id,
                tenant_id="north",
                source_id=source.id,
                asset_id=entry.id,
                domain=domain,
                native_workspace_id="native-space",
                native_source_id=receipt.native_source_id,
                native_asset_id=receipt.native_asset_id,
                native_version_id="native-version",
                extraction_id=receipt.extraction_id,
            )
        )
        origin = await session.get(SourceObject, "origin")
        origin.state, origin.published_local_revision = "imported", "cpv1:" + digest
        origin.published_native_version_id, origin.published_sha256 = "native-version", attempt.sha256
        work.status, item.status, job.status = "imported", "succeeded", "succeeded"
        item.job_id, item.receipt_json = job.id, attempt.receipt_json
        item.native_id = receipt.native_asset_id
        await session.flush()
    return entry


@pytest.mark.parametrize("kind", ["document", "dataset"])
def test_imported_metadata_proposal_commands_keep_source_authority(proposal_app, monkeypatch, kind):
    from pyfly.data.transaction import current_unit_of_work

    from koinon.integrations.content_sources.errors import SourceError
    from koinon.integrations.content_sources.read_native import SourceReadNative
    from koinon.integrations.content_sources.reader_access import RemoteReadObservation

    async def exercise():
        context = proposal_app.native_app.state.context
        reader = context.get_bean(SourceReader)
        calls, native_checks = [], []
        denied = False

        async def remote_check(actor, tenant, connection, targets):
            assert all(current_unit_of_work(name) is None for name in ("primary", "canon", "structured"))
            assert (actor, tenant, connection) == (OWNER, "north", "connection")
            assert len(targets) == 1 and targets[0].item_id == "remote-file"
            calls.append(targets)
            if denied:
                raise SourceError("access_denied")
            return tuple(RemoteReadObservation(target, timestamp(), 1) for target in targets)

        async def extraction(self, actor, tenant, pin, expected):
            assert (actor, tenant, pin.native_source_id, pin.version_id, expected) == (
                OWNER,
                "north",
                "native-source",
                "native-version",
                "extraction",
            )
            native_checks.append(pin)

        monkeypatch.setattr(
            reader.authority,
            "remote",
            SimpleNamespace(
                check=remote_check,
                connections=SimpleNamespace(
                    registrations={"google_drive": SimpleNamespace(fingerprint="f" * 64)}
                ),
            ),
        )
        monkeypatch.setattr(SourceReadNative, "document_extraction", extraction)
        proposals, proposal, run_id, entry = await pending(
            context,
            kind=kind,
            setup=retain_import,
            changes={"name": "Reviewed title", "description": "Reviewed description"},
        )
        calls.clear()
        assert (await proposals.get(OWNER, "north", run_id, proposal.id)).status == "pending"
        assert len(calls) == 2
        calls.clear()
        applied = await proposals.confirm(
            OWNER,
            "north",
            run_id,
            proposal.id,
            ProposalConfirmation(confirm=True, expected_revision=1),
        )
        assert applied.status == "applied" and len(calls) == 2
        current = await context.get_bean(CatalogService).get(OWNER, "north", entry.id)
        assert (current.name, current.description) == ("Reviewed title", "Reviewed description")
        replay = await proposals.confirm(
            OWNER,
            "north",
            run_id,
            proposal.id,
            ProposalConfirmation(confirm=True, expected_revision=1),
        )
        assert replay == applied
        denied = True
        for command in (
            lambda: proposals.get(OWNER, "north", run_id, proposal.id),
            lambda: proposals.confirm(
                OWNER, "north", run_id, proposal.id, ProposalConfirmation(confirm=True, expected_revision=1)
            ),
            lambda: proposals.cancel(OWNER, "north", run_id, proposal.id, expected_revision=2),
        ):
            with pytest.raises(SourceError, match="access_denied"):
                await command()
        assert bool(native_checks) == (kind == "document")

    proposal_app.portal.call(exercise)
