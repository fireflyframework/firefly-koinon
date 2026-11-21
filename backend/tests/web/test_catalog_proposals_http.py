# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
import pytest
from test_chat_sse import seed

from tests.web.http_fixtures import ISSUER, bearer


async def pending_proposal(context):
    from koinon.assistants.proposals import CatalogProposals
    from koinon.assistants.queue import AssistantQueue
    from koinon.assistants.repositories import ChatRunRepository
    from koinon.catalog.service import CatalogService

    catalog = context.get_bean(CatalogService)
    entry = None
    for kind in ("workspace", "project", "collection", "source", "document"):
        entry = await catalog.create(
            f"{ISSUER}|admin", "north", kind=kind, name=kind, parent_id=entry.id if entry else None
        )
    run_id = await seed(context)
    repository = context.get_bean(ChatRunRepository)
    run = await repository.find_by_id(run_id)
    run.status, run.scope = "queued", {"asset_ids": [entry.id]}
    await repository.save(run)
    queue = context.get_bean(AssistantQueue)
    claimed = await queue.claim("proposal-http")
    proposals = context.get_bean(CatalogProposals)
    proposal = await proposals.propose(claimed.id, "proposal-http", entry.id, {"name": "Reviewed label"})
    await queue.finish(claimed.id, "proposal-http")
    return proposals, proposal, run_id, entry.id


@pytest.mark.parametrize("client", [{"database": "postgresql"}], indirect=True)
def test_native_proposal_diff_requires_explicit_current_owner_confirmation(client):
    async def populate():
        from koinon.assistants.proposals import CatalogProposals
        from koinon.assistants.queue import AssistantQueue
        from koinon.assistants.repositories import ChatRunRepository
        from koinon.catalog.service import CatalogService

        context = client.native_app.state.context
        catalog = context.get_bean(CatalogService)
        entry = None
        for kind in ("workspace", "project", "collection", "source", "document"):
            entry = await catalog.create(
                f"{ISSUER}|admin", "north", kind=kind, name=kind, parent_id=entry.id if entry else None
            )
        run_id = await seed(context)
        repository = context.get_bean(ChatRunRepository)
        run = await repository.find_by_id(run_id)
        run.status, run.scope = "queued", {"asset_ids": [entry.id]}
        await repository.save(run)
        queue = context.get_bean(AssistantQueue)
        claimed = await queue.claim("proposal-http")
        proposal = await context.get_bean(CatalogProposals).propose(
            claimed.id, "proposal-http", entry.id, {"name": "Reviewed label"}
        )
        await queue.finish(claimed.id, "proposal-http")
        return run_id, proposal.id

    run_id, proposal_id = client.portal.call(populate)
    url = f"/api/v1/tenants/north/chat/runs/{run_id}/proposals/{proposal_id}"
    diff = client.get(url, headers=bearer())
    assert diff.status_code == 200, diff.text
    assert diff.json()["changes"] == {"name": "Reviewed label"}
    assert diff.json()["status"] == "pending" and "no-store" in diff.headers["cache-control"]
    for confirm in (False, 1, "true"):
        response = client.post(
            url + "/confirm", json={"confirm": confirm, "expected_revision": 1}, headers=bearer()
        )
        assert response.status_code == 422, response.text
    assert client.get(url, headers=bearer("viewer")).status_code == 403
    result = client.post(url + "/confirm", json={"confirm": True, "expected_revision": 1}, headers=bearer())
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "applied"
    assert (
        client.post(url + "/confirm", json={"confirm": True, "expected_revision": 1}, headers=bearer()).json()
        == result.json()
    )

    async def revoke_origin():
        from datetime import timedelta

        from koinon.assistants.lifecycle import timestamp
        from koinon.assistants.repositories import ChatRunRepository
        from koinon.tokens.entities import PersonalToken
        from koinon.tokens.repositories import PersonalTokenRepository

        context = client.native_app.state.context
        await context.get_bean(PersonalTokenRepository).save(
            PersonalToken(
                id="proposal-origin",
                subject=f"{ISSUER}|admin",
                tenant_id="north",
                name="Origin",
                token_hash="a" * 64,
                prefix="redacted",
                scopes=["catalog:read", "catalog:write", "chat:use"],
                expires_at=timestamp() + timedelta(hours=1),
                revoked_at=timestamp(),
            )
        )
        repository = context.get_bean(ChatRunRepository)
        run = await repository.find_by_id(run_id)
        run.access_token_id = "proposal-origin"
        await repository.save(run)

    client.portal.call(revoke_origin)
    assert client.get(url, headers=bearer()).status_code == 403
    assert (
        client.post(
            url + "/confirm", json={"confirm": True, "expected_revision": 1}, headers=bearer()
        ).status_code
        == 403
    )


@pytest.mark.parametrize("client", [{"database": "postgresql"}], indirect=True)
def test_committed_proposal_withholds_output_after_target_changes(client, monkeypatch):
    from koinon.assistants.proposal_dtos import ProposalConfirmation
    from koinon.catalog.service import CatalogService
    from koinon.integrations.content_sources.errors import SourceError
    from koinon.integrations.content_sources.read_service import SourceReader

    async def exercise():
        context = client.native_app.state.context
        proposals, proposal, run_id, asset_id = await pending_proposal(context)
        catalog = context.get_bean(CatalogService)
        original = SourceReader.runs
        calls = 0

        async def change_after_commit(self, actor, tenant, identifiers, **options):
            nonlocal calls
            calls += 1
            if calls == 2:
                await catalog.update(actor, tenant, asset_id, {"name": "Concurrent edit after commit"})
            return await original(self, actor, tenant, identifiers, **options)

        monkeypatch.setattr(SourceReader, "runs", change_after_commit)
        denied = None
        try:
            await proposals.confirm(
                f"{ISSUER}|admin",
                "north",
                run_id,
                proposal.id,
                ProposalConfirmation(confirm=True, expected_revision=1),
            )
        except SourceError as error:
            denied = error
        assert denied is not None and denied.code == "authority_changed"
        monkeypatch.setattr(SourceReader, "runs", original)
        retained = await proposals.get(f"{ISSUER}|admin", "north", run_id, proposal.id)
        assert retained.status == "applied" and retained.revision == 2
        assert (
            await catalog.get(f"{ISSUER}|admin", "north", asset_id)
        ).name == "Concurrent edit after commit"
        replay = await proposals.confirm(
            f"{ISSUER}|admin",
            "north",
            run_id,
            proposal.id,
            ProposalConfirmation(confirm=True, expected_revision=1),
        )
        assert replay == retained
        assert (
            await catalog.get(f"{ISSUER}|admin", "north", asset_id)
        ).name == "Concurrent edit after commit"

    client.portal.call(exercise)


@pytest.mark.parametrize("client", [{"database": "postgresql", "role": "api"}], indirect=True)
@pytest.mark.parametrize("file_state", ["ready", "deleted", "expired"])
def test_private_historical_proposal_rechecks_the_same_real_pinned_attachment(client, file_state):
    from datetime import timedelta

    from pyfly.data.relational.datasource_registry import DataSourceRegistry
    from pyfly.kernel import GoneException
    from pyfly.security.context import SecurityContext
    from pyfly.security.context_holder import SecurityContextHolder

    from koinon.assistants.history.service import ChatHistoryService
    from koinon.assistants.lifecycle import timestamp
    from koinon.assistants.memory.service import PersonalConversationMemory
    from koinon.assistants.proposals import CatalogProposals
    from koinon.assistants.queue import AssistantQueue
    from koinon.assistants.service import AssistantService
    from koinon.assistants.settings import AssistantSettings
    from koinon.catalog.errors import AccessDenied
    from koinon.integrations.content_sources.errors import SourceError
    from koinon.knowledge.attachments.authority import AttachmentAuthority
    from koinon.knowledge.attachments.data import AttachmentData
    from koinon.knowledge.attachments.entities import ChatAttachment
    from koinon.knowledge.attachments.mappers import reference
    from koinon.knowledge.attachments.repositories import AttachmentLinkRepository, AttachmentRepository
    from koinon.knowledge.attachments.service import AttachmentService
    from koinon.knowledge.attachments.settings import AttachmentSettings
    from koinon.security.authority import primary_authority
    from koinon.tokens.entities import PersonalToken
    from koinon.tokens.repositories import PersonalTokenRepository

    async def exercise():
        context = client.native_app.state.context
        subject = f"{ISSUER}|admin"
        service = context.get_bean(AssistantService)
        history = context.get_bean(ChatHistoryService)
        queue = context.get_bean(AssistantQueue)
        memory = context.get_bean(PersonalConversationMemory)
        context.get_bean(AssistantSettings).allowed_provider_hosts = ["127.0.0.1"]
        provider = await service.save_provider(
            subject,
            "north",
            {
                "name": "Private history",
                "kind": "ollama",
                "base_url": "http://127.0.0.1:11434/v1",
                "model_ids": ["unused"],
            },
        )
        agent = await service.save_agent(
            subject,
            "north",
            {
                "name": "Private history",
                "provider_id": provider["id"],
                "model_id": "unused",
            },
        )
        folder = await history.create_folder(
            subject, "north", {"name": "Private history", "memory_enabled": True}
        )
        thread = await history.create_thread(
            subject, "north", {"folder_id": folder["id"], "title": "Private"}
        )
        assert (await service.threads.find_by_id(thread["id"])).scope == {}
        data = AttachmentData(context.get_bean(DataSourceRegistry))
        records = AttachmentRepository()
        attachments = AttachmentService(
            AttachmentAuthority(service.threads, service.scope_policy, None),
            data,
            records,
            None,
            AttachmentLinkRepository(),
            None,
            AttachmentSettings(),
            service.runs,
            service.message_repository,
            None,
        )
        service.attachments = attachments
        async with data.scope(subject, "north", thread["id"], purpose="pin") as session:
            row = ChatAttachment(
                id="same-private-history-file",
                tenant_id="north",
                subject=subject,
                thread_id=thread["id"],
                request_key="same-private-history-file",
                request_hash="a" * 64,
                filename="private.txt",
                media_type="text/plain",
                kind="document",
                size_bytes=12,
                sha256="b" * 64,
                status="ready",
                revision=1,
                expires_at=timestamp() + timedelta(hours=1),
            )
            session.add(row)
            await session.flush()
            ref = reference(row)
        await service.submit(
            subject,
            "north",
            thread["id"],
            {
                "agent_id": agent["id"],
                "message": "Remember my private file question.",
                "client_request_id": "private-history-old",
                "attachment_ids": [ref.id],
            },
        )
        old = await queue.claim("private-history-worker")
        await queue.finish(old.id, "private-history-worker")
        await service.submit(
            subject,
            "north",
            thread["id"],
            {
                "agent_id": agent["id"],
                "message": "Continue with the same private file.",
                "client_request_id": "private-history-current",
                "attachment_ids": [ref.id],
            },
        )
        run = await queue.claim("private-history-worker")
        generation = await queue.begin_generation(
            run.id, "private-history-worker", model_id="unused", model_class="controlled", api="chat"
        )
        refs = await attachments.for_run(subject, "north", thread["id"], run.id)
        assert refs == (ref,) == await attachments.for_run(subject, "north", thread["id"], old.id)
        await memory.build(run, generation_id=generation, attachment_refs=refs)
        manifest = await memory.repository.for_generation(generation)
        assert manifest.manifest_json["private_context"] is True
        assert manifest.manifest_json["turns"][0]["run_id"] == old.id
        assert (await memory.authorize(subject, "north", run.id)).context_available is True
        entry = None
        for kind in ("workspace", "project", "collection", "source", "document"):
            entry = await service.catalog.create(
                subject, "north", kind=kind, name=kind, parent_id=entry.id if entry else None
            )
        proposals = context.get_bean(CatalogProposals)
        proposal = await proposals.propose(
            run.id, "private-history-worker", entry.id, {"name": "Private review"}
        )
        await queue.finish(run.id, "private-history-worker")
        await context.get_bean(PersonalTokenRepository).save(
            PersonalToken(
                id="private-history-caller",
                subject=subject,
                tenant_id="north",
                name="Private replay",
                token_hash="c" * 64,
                prefix="private-replay",
                scopes=["catalog:read", "catalog:write", "chat:use"],
                expires_at=timestamp() + timedelta(hours=1),
            )
        )
        caller = SecurityContext(
            user_id="admin",
            attributes={
                "iss": ISSUER,
                "sub": "admin",
                "koinon_token_id": "private-history-caller",
            },
        )
        with SecurityContextHolder.using(caller):
            receipt = await memory.authorize(subject, "north", run.id)
            assert receipt.validation_mode == "historical_replay" and receipt.context_available is True
            assert receipt.turns[0].run_id == old.id
            assert (await proposals.get(subject, "north", run.id, proposal.id)).status == "pending"
            if file_state == "ready":
                return
            async with data.scope(subject, "north", thread["id"]) as session:
                retained = (await records.selected("north", subject, thread["id"], [ref.id]))[0]
                if file_state == "deleted":
                    retained.status = "deleted"
                else:
                    retained.expires_at = timestamp() - timedelta(seconds=1)
                await session.flush()
            with pytest.raises(GoneException) as direct:
                await attachments.for_run(subject, "north", thread["id"], run.id)
            expected = "ATTACHMENT_REMOVED" if file_state == "deleted" else "ATTACHMENT_EXPIRED"
            assert direct.value.code == expected
            with pytest.raises((GoneException, AccessDenied, SourceError)) as denied:
                await proposals.get(subject, "north", run.id, proposal.id)
            assert denied.value.code in {expected, "MEMORY_UNAVAILABLE", "authority_changed"}
        async with primary_authority(fresh=True):
            stored = await service.results.find_by_id(proposal.id)
            assert stored.payload["data"]["status"] == "pending"
        assert (await service.catalog.get(subject, "north", entry.id)).name == "document"

    client.portal.call(exercise)


@pytest.mark.parametrize("client", [{"database": "postgresql"}], indirect=True)
@pytest.mark.parametrize("tamper", ["patch", "entry_state", "run_identity"])
def test_nested_proposal_binding_rejects_mutated_expectations_before_write(client, monkeypatch, tamper):
    import copy
    from dataclasses import FrozenInstanceError, replace

    from sqlalchemy import func, select

    from koinon.assistants import proposal_sources
    from koinon.assistants.entities import ChatEvent, ToolResult
    from koinon.assistants.proposal_dtos import ProposalConfirmation
    from koinon.catalog.entities import AuditEvent, CatalogEntry
    from koinon.integrations.content_sources.errors import SourceError
    from koinon.security.authority import primary_authority

    class ProbeStopped(Exception):
        pass

    async def exercise():
        proposals, proposal, run_id, asset_id = await pending_proposal(client.native_app.state.context)
        service = proposals.assistants

        async def snapshot():
            async with primary_authority(fresh=True):
                session = service.runs._require_session()
                entry = (
                    await session.execute(
                        select(CatalogEntry.name, CatalogEntry.mutation_revision).where(
                            CatalogEntry.id == asset_id
                        )
                    )
                ).one()
                payload = await session.scalar(select(ToolResult.payload).where(ToolResult.id == proposal.id))
                events = await session.scalar(
                    select(func.count()).select_from(ChatEvent).where(ChatEvent.run_id == run_id)
                )
                audits = await session.scalar(select(func.count()).select_from(AuditEvent))
                return tuple(entry), copy.deepcopy(payload), events, audits

        before = await snapshot()
        outcomes = {"blocked": False, "accepted": False, "comparison_reached": False}
        original = proposal_sources.consume_mutation

        async def guarded(catalog, **options):
            admission = proposal_sources._current.get()
            assert admission is not None
            patch, entries, identity_run = (
                admission.expected_patch,
                admission.entry_state,
                admission.identity.run,
            )
            old_name = patch["name"]
            changed = False

            async def comparison(*args, **kwargs):
                outcomes["comparison_reached"] = True
                raise ProbeStopped()

            try:
                try:
                    if tamper == "patch":
                        patch["name"] = "Unapproved replacement"
                    elif tamper == "entry_state":
                        admission.entry_state = tuple(
                            tuple(row[:-1]) + (row[-1] + 1,) if row.id == asset_id else row for row in entries
                        )
                    else:
                        admission.identity.run = replace(identity_run, id="foreign-run")
                    changed = True
                except (FrozenInstanceError, TypeError):
                    outcomes["blocked"] = True
                    raise ProbeStopped() from None
                try:
                    if tamper == "run_identity":
                        admission.check()
                        outcomes["accepted"] = True
                    elif tamper == "entry_state":
                        with monkeypatch.context() as probe:
                            probe.setattr(proposal_sources, "_confirm_entries", comparison)
                            outcomes["accepted"] = await original(catalog, **options)
                    else:
                        outcomes["accepted"] = await original(
                            catalog,
                            **{
                                **options,
                                "changes": {**options["changes"], "name": "Unapproved replacement"},
                            },
                        )
                except SourceError as denied:
                    assert denied.code == "authority_changed"
                    outcomes["blocked"] = True
            finally:
                if changed:
                    if tamper == "patch":
                        patch["name"] = old_name
                    elif tamper == "entry_state":
                        admission.entry_state = entries
                    else:
                        admission.identity.run = identity_run
            raise ProbeStopped()

        monkeypatch.setattr(proposal_sources, "consume_mutation", guarded)
        with pytest.raises(ProbeStopped):
            await proposals.confirm(
                f"{ISSUER}|admin",
                "north",
                run_id,
                proposal.id,
                ProposalConfirmation(confirm=True, expected_revision=1),
            )
        assert await snapshot() == before
        assert outcomes["blocked"] and not outcomes["accepted"] and not outcomes["comparison_reached"], (
            outcomes
        )

    client.portal.call(exercise)


@pytest.mark.parametrize("client", [{"database": "postgresql"}], indirect=True)
@pytest.mark.parametrize("change", ["revocation", "expiry", "missing"])
def test_proposal_final_authority_refreshes_prewarmed_credential_rows(client, monkeypatch, change):
    from datetime import timedelta

    from pyfly.security.context import SecurityContext
    from pyfly.security.context_holder import SecurityContextHolder
    from sqlalchemy import delete, update

    from koinon.assistants.lifecycle import timestamp
    from koinon.assistants.proposal_dtos import ProposalConfirmation
    from koinon.catalog.errors import AccessDenied
    from koinon.catalog.service import CatalogService
    from koinon.tokens.authorization import TokenRestriction
    from koinon.tokens.entities import PersonalToken
    from koinon.tokens.repositories import PersonalTokenRepository

    async def exercise():
        context = client.native_app.state.context
        proposals, proposal, run_id, asset_id = await pending_proposal(context)
        token_repository = context.get_bean(PersonalTokenRepository)
        await token_repository.save(
            PersonalToken(
                id="proposal-caller",
                subject=f"{ISSUER}|admin",
                tenant_id="north",
                name="Caller",
                token_hash="b" * 64,
                prefix="redacted",
                scopes=["catalog:read", "catalog:write", "chat:use"],
                expires_at=timestamp() + timedelta(hours=1),
            )
        )
        original = CatalogService._audit
        prewarmed = []

        async def change_credential(self, subject, tenant, action, resource, details):
            await original(self, subject, tenant, action, resource, details)
            if action == "catalog.updated":
                restriction = context.get_bean(TokenRestriction)
                prewarmed.append(await restriction.tokens.find_by_id("proposal-caller"))
                values = (
                    {"revoked_at": timestamp()}
                    if change == "revocation"
                    else {"expires_at": timestamp() - timedelta(seconds=1)}
                )
                statement = (
                    delete(PersonalToken).where(PersonalToken.id == "proposal-caller")
                    if change == "missing"
                    else update(PersonalToken).where(PersonalToken.id == "proposal-caller").values(**values)
                )
                await restriction.tokens._require_session().execute(
                    statement.execution_options(synchronize_session=False)
                )
                assert prewarmed[0].revoked_at is None
                assert prewarmed[0].expires_at > timestamp()

        monkeypatch.setattr(CatalogService, "_audit", change_credential)
        denied = None
        with SecurityContextHolder.using(
            SecurityContext(
                user_id="admin",
                attributes={"iss": ISSUER, "sub": "admin", "koinon_token_id": "proposal-caller"},
            )
        ):
            try:
                await proposals.confirm(
                    f"{ISSUER}|admin",
                    "north",
                    run_id,
                    proposal.id,
                    ProposalConfirmation(confirm=True, expected_revision=1),
                )
            except AccessDenied as error:
                denied = error
        assert denied is not None and denied.code == "TOKEN_UNAVAILABLE"
        assert len(prewarmed) == 1
        monkeypatch.setattr(CatalogService, "_audit", original)
        assert (await proposals.get(f"{ISSUER}|admin", "north", run_id, proposal.id)).status == "pending"
        assert (
            await context.get_bean(CatalogService).get(f"{ISSUER}|admin", "north", asset_id)
        ).name == "document"
        token = await token_repository.find_by_id("proposal-caller")
        assert token.revoked_at is None and token.expires_at > timestamp()

    client.portal.call(exercise)


@pytest.mark.parametrize("client", [{"database": "postgresql"}], indirect=True)
def test_nested_proposal_mutation_is_exact_single_use_and_task_bound(client, monkeypatch):
    import asyncio
    import copy

    from koinon.assistants import proposal_sources
    from koinon.assistants.proposal_dtos import ProposalConfirmation
    from koinon.catalog.service import CatalogService
    from koinon.integrations.content_sources.errors import SourceError

    async def exercise():
        context = client.native_app.state.context
        proposals, proposal, run_id, asset_id = await pending_proposal(context)
        original = proposal_sources.consume_mutation
        checked, retained = [], []

        async def denied(catalog, options):
            try:
                await original(catalog, **options)
            except SourceError as error:
                assert error.code == "authority_changed"
                return
            raise AssertionError("Invalid mutation admission was accepted")

        async def guarded(catalog, **options):
            admission = proposal_sources._current.get()
            assert admission is not None
            retained.append(admission)
            for key, value in (
                ("actor", f"{ISSUER}|viewer"),
                ("tenant", "south"),
                ("action", "delete"),
                ("target", "foreign"),
                ("changes", {"name": "Different patch"}),
            ):
                await denied(catalog, {**options, key: value})
                checked.append(key)
            await asyncio.create_task(denied(catalog, options))
            copied = proposal_sources._current.set(copy.copy(admission))
            try:
                await denied(catalog, options)
            finally:
                proposal_sources._current.reset(copied)
            purpose = admission.command
            admission.command = "cancel"
            try:
                await denied(catalog, options)
            finally:
                admission.command = purpose
            assert await original(catalog, **options)
            await denied(catalog, options)
            return True

        monkeypatch.setattr(proposal_sources, "consume_mutation", guarded)
        applied = await proposals.confirm(
            f"{ISSUER}|admin",
            "north",
            run_id,
            proposal.id,
            ProposalConfirmation(confirm=True, expected_revision=1),
        )
        assert applied.status == "applied" and len(checked) == 5 and len(retained) == 1
        assert retained[0].active is False and retained[0].memory_proof is None
        replay = await proposals.confirm(
            f"{ISSUER}|admin",
            "north",
            run_id,
            proposal.id,
            ProposalConfirmation(confirm=True, expected_revision=1),
        )
        assert replay == applied and len(retained) == 1
        assert (
            await context.get_bean(CatalogService).get(f"{ISSUER}|admin", "north", asset_id)
        ).name == "Reviewed label"

    client.portal.call(exercise)


@pytest.mark.parametrize("client", [{"database": "postgresql"}], indirect=True)
def test_proposal_memory_proof_keeps_one_unit_and_expires_after_each_command(client, monkeypatch):
    import asyncio
    import copy

    from pyfly.data.transaction import Propagation, TransactionTemplate, current_unit_of_work

    from koinon.assistants import proposal_sources
    from koinon.assistants.memory.authority_repository import ChatMemoryAuthorityRepository
    from koinon.integrations.content_sources.errors import SourceError
    from koinon.integrations.content_sources.read_service import SourceReader

    async def exercise():
        source_calls, units, proofs = [], [], []
        original_source = SourceReader.runs
        original_consume = proposal_sources.consume_memory_admission
        original_observe = ChatMemoryAuthorityRepository.observe_bound
        original_complete = proposal_sources.complete_local_authority
        original_owned = proposal_sources.owned_proposal_run
        completions = []

        async def source(self, *args, **kwargs):
            for domain in ("primary", "canon", "structured"):
                unit = current_unit_of_work(domain)
                assert unit is None or unit.completed
            source_calls.append(args[2])
            return await original_source(self, *args, **kwargs)

        async def rejected(awaitable):
            try:
                await awaitable
            except SourceError as error:
                assert error.code == "authority_changed"
                return
            raise AssertionError("Invalid source admission was accepted")

        def reject_proof(proof):
            try:
                proposal_sources.check_memory_proof(proof)
            except SourceError as error:
                assert error.code == "authority_changed"
                return
            raise AssertionError("Invalid fixed-unit memory proof was accepted")

        async def consume(actor, tenant, identifiers, **options):
            admission = proposal_sources._current.get()
            await rejected(original_owned(admission.assistants, actor, tenant, identifiers[0]))
            await rejected(original_consume(actor, tenant, identifiers, **{**options, "reader": object()}))
            await rejected(
                original_consume(actor, tenant, identifiers, **{**options, "captures": (object(),)})
            )
            await asyncio.create_task(rejected(original_consume(actor, tenant, identifiers, **options)))
            proof = await original_consume(actor, tenant, identifiers, **options)
            assert proof is not None
            proofs.append(proof)
            await rejected(original_consume(actor, tenant, identifiers, **options))
            reject_proof(copy.copy(proof))
            async with TransactionTemplate(
                "primary", propagation=Propagation.REQUIRES_NEW, read_only=True, read_from_primary=True
            ).transaction():
                reject_proof(proof)
            proposal_sources.check_memory_proof(proof)
            return proof

        def complete(proof):
            admission = proof.admission
            current = admission.current_authority
            admission.current_authority = copy.copy(current)
            try:
                with pytest.raises(SourceError, match="authority_changed"):
                    original_complete(proof)
            finally:
                admission.current_authority = current
            original_complete(proof)
            completions.append(admission.local_authority)
            with pytest.raises(SourceError, match="authority_changed"):
                original_complete(proof)

        async def owned(assistants, actor, tenant, run_id, **options):
            admission = proposal_sources._current.get()
            await rejected(original_owned(assistants, "foreign|owner", tenant, run_id, **options))
            await rejected(original_owned(assistants, actor, tenant, "different-run", **options))
            await asyncio.create_task(rejected(original_owned(assistants, actor, tenant, run_id, **options)))
            async with TransactionTemplate(
                "primary", propagation=Propagation.REQUIRES_NEW, read_only=True, read_from_primary=True
            ).transaction():
                await rejected(original_owned(assistants, actor, tenant, run_id, **options))
            completed = admission.local_authority
            admission.local_authority = copy.copy(completed)
            try:
                await rejected(original_owned(assistants, actor, tenant, run_id, **options))
                with pytest.raises(SourceError, match="authority_changed"):
                    proposal_sources.identity_policy(actor, tenant)
            finally:
                admission.local_authority = completed
            await rejected(original_consume(actor, tenant, (run_id,), reader=admission.reader))
            return await original_owned(assistants, actor, tenant, run_id, **options)

        async def observe(self, *args, **kwargs):
            admission = proposal_sources._current.get()
            if admission is not None:
                assert current_unit_of_work("primary") is admission.unit
                assert self._require_session() is admission.bound_session
                units.append(admission.unit)
                if admission.memory_recheck is None:
                    row = admission.identity.run
                    await rejected(original_owned(admission.assistants, row.subject, row.tenant_id, row.id))
            return await original_observe(self, *args, **kwargs)

        monkeypatch.setattr(SourceReader, "runs", source)
        monkeypatch.setattr(proposal_sources, "consume_memory_admission", consume)
        monkeypatch.setattr(proposal_sources, "complete_local_authority", complete)
        monkeypatch.setattr(proposal_sources, "owned_proposal_run", owned)
        monkeypatch.setattr(ChatMemoryAuthorityRepository, "observe_bound", observe)
        proposals, proposal, run_id, _ = await pending_proposal(client.native_app.state.context)
        found = await proposals.get(f"{ISSUER}|admin", "north", run_id, proposal.id)
        assert found == proposal
        cancelled = await proposals.cancel(
            f"{ISSUER}|admin", "north", run_id, proposal.id, expected_revision=1
        )
        assert cancelled.status == "cancelled"
        assert len(source_calls) == 6 and len(proofs) == 6
        assert len(completions) == 6
        assert len({id(proof.session) for proof in proofs}) == 6
        assert len(units) >= 12
        for proof in proofs:
            reject_proof(proof)
            assert proof.admission.active is False
            row = proof.admission.identity.run
            await rejected(original_owned(proof.admission.assistants, row.subject, row.tenant_id, row.id))

    client.portal.call(exercise)


@pytest.mark.parametrize("client", [{"database": "postgresql"}], indirect=True)
def test_proposal_rejects_unrelated_write_inside_audit_and_rolls_back(client, monkeypatch):
    from koinon.assistants.entities import ToolResult
    from koinon.assistants.proposal_dtos import ProposalConfirmation
    from koinon.catalog.service import CatalogService
    from koinon.integrations.content_sources.errors import SourceError

    async def exercise():
        context = client.native_app.state.context
        proposals, proposal, run_id, asset_id = await pending_proposal(context)
        original = CatalogService._audit

        async def unrelated(self, subject, tenant, action, resource, details):
            await original(self, subject, tenant, action, resource, details)
            if action == "catalog.updated":
                await proposals.assistants.results.save(
                    ToolResult(
                        id="unexpected-result", run_id=run_id, kind="observation", payload={"asset_ids": []}
                    )
                )

        monkeypatch.setattr(CatalogService, "_audit", unrelated)
        denied = None
        try:
            await proposals.confirm(
                f"{ISSUER}|admin",
                "north",
                run_id,
                proposal.id,
                ProposalConfirmation(confirm=True, expected_revision=1),
            )
        except SourceError as error:
            denied = error
        assert denied is not None and denied.code == "authority_changed"
        monkeypatch.setattr(CatalogService, "_audit", original)
        assert await proposals.assistants.results.find_by_id("unexpected-result") is None
        assert (await proposals.get(f"{ISSUER}|admin", "north", run_id, proposal.id)).status == "pending"
        assert (
            await context.get_bean(CatalogService).get(f"{ISSUER}|admin", "north", asset_id)
        ).name == "document"

    client.portal.call(exercise)


@pytest.mark.parametrize("client", [{"database": "postgresql"}], indirect=True)
def test_cancelled_confirmation_rolls_back_and_invalidates_its_admission(client, monkeypatch):
    import asyncio

    from koinon.assistants import proposal_sources
    from koinon.assistants.proposal_dtos import ProposalConfirmation
    from koinon.catalog.service import CatalogService
    from koinon.integrations.content_sources.errors import SourceError

    async def exercise():
        context = client.native_app.state.context
        proposals, proposal, run_id, asset_id = await pending_proposal(context)
        catalog = context.get_bean(CatalogService)
        original = CatalogService._audit
        entered = asyncio.Event()
        retained = []

        async def pause_after_audit(self, subject, tenant, action, resource, details):
            await original(self, subject, tenant, action, resource, details)
            if action == "catalog.updated":
                admission = proposal_sources._current.get()
                retained.append((admission, admission.memory_proof))
                entered.set()
                await asyncio.Future()

        monkeypatch.setattr(CatalogService, "_audit", pause_after_audit)
        command = asyncio.create_task(
            proposals.confirm(
                f"{ISSUER}|admin",
                "north",
                run_id,
                proposal.id,
                ProposalConfirmation(confirm=True, expected_revision=1),
            )
        )
        try:
            async with asyncio.timeout(10):
                await entered.wait()
            command.cancel()
            with pytest.raises(asyncio.CancelledError):
                await command
        finally:
            if not command.done():
                command.cancel()
                await asyncio.gather(command, return_exceptions=True)
        assert len(retained) == 1
        admission, proof = retained[0]
        assert admission.active is False and admission.memory_proof is None
        with pytest.raises(SourceError, match="authority_changed"):
            proposal_sources.check_memory_proof(proof)
        monkeypatch.setattr(CatalogService, "_audit", original)
        assert (await proposals.get(f"{ISSUER}|admin", "north", run_id, proposal.id)).status == "pending"
        assert (await catalog.get(f"{ISSUER}|admin", "north", asset_id)).name == "document"
        applied = await proposals.confirm(
            f"{ISSUER}|admin",
            "north",
            run_id,
            proposal.id,
            ProposalConfirmation(confirm=True, expected_revision=1),
        )
        assert applied.status == "applied" and applied.revision == 2

    client.portal.call(exercise)


@pytest.mark.parametrize("client", [{"database": "postgresql"}], indirect=True)
@pytest.mark.parametrize("change", ["scope", "artifact", "reset", "entry_aba", "source_selection"])
def test_changed_admission_identity_denies_before_loading_proposal(client, monkeypatch, change):
    from pyfly.kernel import ConflictException, DataIntegrityException

    from koinon.assistants.entities import ChatEvent
    from koinon.assistants.proposal_dtos import ProposalConfirmation
    from koinon.assistants.proposals import CatalogProposals
    from koinon.catalog.service import CatalogService
    from koinon.integrations.content_sources.errors import SourceError
    from koinon.integrations.content_sources.read_service import SourceReader
    from koinon.security.authority import primary_authority

    async def exercise():
        context = client.native_app.state.context
        proposals, proposal, run_id, asset_id = await pending_proposal(context)
        catalog = context.get_bean(CatalogService)
        original_source, original_load = SourceReader.runs, CatalogProposals.load
        source_calls, proposal_loads = 0, []

        async def change_after_source(self, actor, tenant, identifiers, **options):
            nonlocal source_calls
            operation = await original_source(self, actor, tenant, identifiers, **options)
            source_calls += 1
            if source_calls == 1:
                if change == "entry_aba":
                    await catalog.update(actor, tenant, asset_id, {"name": "Intervening edit"})
                    await catalog.update(actor, tenant, asset_id, {"name": "document"})
                else:
                    async with primary_authority(read_only=False):
                        run = await proposals.assistants.runs.find_by_id(run_id)
                        if change == "scope":
                            run.scope = {"asset_ids": []}
                        elif change == "source_selection":
                            run.reader_source_selection = {
                                "version": 1,
                                "mode": "saved",
                                "revision": 0,
                                "connections": [],
                            }
                            await proposals.assistants.runs.save(run)
                        elif change == "artifact":
                            message = await proposals.assistants.message_repository.find_by_id(run.message_id)
                            message.artifacts = []
                            await proposals.assistants.message_repository.save(message)
                        else:
                            session = proposals.assistants.runs._require_session()
                            session.add(
                                ChatEvent(
                                    id="admission-reset",
                                    run_id=run.id,
                                    sequence=run.sequence + 1,
                                    type="message_reset",
                                    data={},
                                )
                            )
            return operation

        async def observed_load(self, *args, **kwargs):
            proposal_loads.append(args)
            return await original_load(self, *args, **kwargs)

        monkeypatch.setattr(SourceReader, "runs", change_after_source)
        monkeypatch.setattr(CatalogProposals, "load", observed_load)
        expected = DataIntegrityException if change == "source_selection" else SourceError
        with pytest.raises((SourceError, DataIntegrityException, ConflictException)) as denied:
            await proposals.confirm(
                f"{ISSUER}|admin",
                "north",
                run_id,
                proposal.id,
                ProposalConfirmation(confirm=True, expected_revision=1),
            )
        assert source_calls == 1 and proposal_loads == []
        assert isinstance(denied.value, expected)
        if change == "source_selection":
            assert "retained reader selection is immutable" in str(denied.value.__cause__)
        else:
            assert str(denied.value) == "authority_changed"
        async with primary_authority(fresh=True):
            row = await proposals.assistants.results.find_by_id(proposal.id)
            assert row.payload["data"]["status"] == "pending"
        assert (await catalog.get(f"{ISSUER}|admin", "north", asset_id)).name == "document"

    client.portal.call(exercise)


@pytest.mark.parametrize("client", [{"database": "postgresql", "role": "api"}], indirect=True)
@pytest.mark.parametrize("command", ["propose", "get", "confirm", "cancel"])
@pytest.mark.parametrize("change", ["deleted", "expired"])
def test_retained_private_attachment_denial_blocks_every_proposal_command(client, command, change):
    from contextlib import contextmanager
    from datetime import timedelta

    from pyfly.data.relational.datasource_registry import DataSourceRegistry
    from pyfly.kernel import GoneException
    from sqlalchemy import event
    from sqlalchemy.sql.elements import Case, Cast, Label

    from koinon.assistants.entities import ChatMessage, ToolResult
    from koinon.assistants.lifecycle import timestamp
    from koinon.assistants.memory.entities import ChatMemoryManifest
    from koinon.assistants.proposal_dtos import ProposalConfirmation
    from koinon.assistants.queue import AssistantQueue
    from koinon.knowledge.attachments.authority import AttachmentAuthority
    from koinon.knowledge.attachments.data import AttachmentData
    from koinon.knowledge.attachments.entities import ChatAttachment, ChatAttachmentLink
    from koinon.knowledge.attachments.mappers import reference, snapshot
    from koinon.knowledge.attachments.repositories import AttachmentLinkRepository, AttachmentRepository
    from koinon.knowledge.attachments.service import AttachmentService
    from koinon.knowledge.attachments.settings import AttachmentSettings
    from koinon.security.authority import primary_authority

    @contextmanager
    def capture_payload_reads(engine):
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
            for branch in getattr(statement, "selects", (statement,)):
                reads.extend(
                    str(column) for column in getattr(branch, "selected_columns", ()) if raw_body(column)
                )

        event.listen(engine, "before_execute", observe)
        try:
            yield reads
        finally:
            event.remove(engine, "before_execute", observe)

    async def exercise():
        context = client.native_app.state.context
        proposals, proposal, run_id, asset_id = await pending_proposal(context)
        service = proposals.assistants
        subject = f"{ISSUER}|admin"
        run = await service.runs.find_by_id(run_id)
        data = AttachmentData(context.get_bean(DataSourceRegistry))
        records, links = AttachmentRepository(), AttachmentLinkRepository()
        assert (await service.threads.find_by_id(run.thread_id)).scope == {}
        # The catalog-only fixture needs no storage/model adapter: these are real
        # owner, scope, retained-reference and RLS checks against the migrated DB.
        attachments = AttachmentService(
            AttachmentAuthority(service.threads, service.scope_policy, None),
            data,
            records,
            None,
            links,
            None,
            AttachmentSettings(),
            service.runs,
            service.message_repository,
            None,
        )
        async with data.scope(subject, "north", run.thread_id, purpose="pin") as session:
            row = ChatAttachment(
                id="proposal-private-file",
                tenant_id="north",
                subject=subject,
                thread_id=run.thread_id,
                request_key="proposal-private-file",
                request_hash="a" * 64,
                filename="private.txt",
                media_type="text/plain",
                kind="document",
                size_bytes=12,
                sha256="b" * 64,
                status="ready",
                revision=1,
                expires_at=timestamp() + timedelta(hours=1),
            )
            session.add(row)
            await session.flush()
            ref = reference(row)
            session.add(
                ChatAttachmentLink(
                    run_id=run.id,
                    attachment_id=row.id,
                    message_id=run.user_message_id,
                    tenant_id="north",
                    subject=subject,
                    thread_id=run.thread_id,
                    ordinal=0,
                    sha256=ref.sha256,
                    revision=ref.revision,
                    snapshot=snapshot(ref),
                )
            )
        service.attachments = attachments
        assert await attachments.for_run(subject, "north", run.thread_id, run_id) == (ref,)
        assert (await proposals.get(subject, "north", run_id, proposal.id)).status == "pending"
        if command == "propose":
            run.status = "queued"
            await service.runs.save(run)
            assert (await context.get_bean(AssistantQueue).claim("attachment-worker")).id == run_id
        async with data.scope(subject, "north", run.thread_id) as session:
            row = (await records.selected("north", subject, run.thread_id, [ref.id]))[0]
            if change == "deleted":
                row.status = "deleted"
            else:
                row.expires_at = timestamp() - timedelta(seconds=1)
            await session.flush()
        async with primary_authority(fresh=True):
            engine = service.runs._require_session().get_bind()
        with capture_payload_reads(engine) as payload_reads, pytest.raises(GoneException) as denied:
            if command == "propose":
                await proposals.propose(run_id, "attachment-worker", asset_id, {"description": "New"})
            elif command == "get":
                await proposals.get(subject, "north", run_id, proposal.id)
            elif command == "confirm":
                await proposals.confirm(
                    subject,
                    "north",
                    run_id,
                    proposal.id,
                    ProposalConfirmation(confirm=True, expected_revision=1),
                )
            else:
                await proposals.cancel(subject, "north", run_id, proposal.id, expected_revision=1)
        assert denied.value.code == ("ATTACHMENT_REMOVED" if change == "deleted" else "ATTACHMENT_EXPIRED")
        assert payload_reads == [], "Private attachment denial must precede protected proposal hydration"
        async with primary_authority(fresh=True):
            stored = await service.results.find_by_id(proposal.id)
            assert stored.payload["data"]["status"] == "pending"
        assert (await service.catalog.get(subject, "north", asset_id)).name == "document"

    client.portal.call(exercise)


@pytest.mark.parametrize("client", [{"database": "postgresql"}], indirect=True)
@pytest.mark.parametrize("command", ["get", "confirm", "cancel"])
@pytest.mark.parametrize(
    "result_limit,asset_limit", [(1024, 1), (2000, 1), (128, 128), (128, 129), (128, 1000)]
)
def test_complete_proposal_commands_keep_source_admissions_bounded_at_history_limit(
    client, command, result_limit, asset_limit, monkeypatch, record_property
):
    from time import monotonic

    from pyfly.data.transaction.context import current_unit_of_work
    from pyfly.kernel import InvalidRequestException
    from sqlalchemy import event, func, select

    from koinon.assistants.audit_dtos import GenerationReceipt
    from koinon.assistants.entities import ToolResult
    from koinon.assistants.lifecycle import timestamp
    from koinon.assistants.memory.dtos import MemoryManifest
    from koinon.assistants.memory.entities import ChatMemoryManifest
    from koinon.assistants.memory.mappers import digest
    from koinon.assistants.proposal_dtos import ProposalConfirmation
    from koinon.catalog.entities import CatalogEntry
    from koinon.catalog.errors import AccessDenied
    from koinon.integrations.content_sources.read_service import SourceReader
    from koinon.organization_chat.dtos import OrganizationMemoryPolicy
    from koinon.security.authority import primary_authority

    async def exercise():
        context = client.native_app.state.context
        proposals, proposal, run_id, asset_id = await pending_proposal(context)
        service = proposals.assistants
        subject = f"{ISSUER}|admin"
        async with primary_authority(read_only=False):
            session = service.runs._require_session()
            run = await service.runs.find_by_id(run_id)
            entry = await service.catalog.catalog_repository.find_by_id(asset_id)
            additional_assets = tuple(f"full-command-asset-{index}" for index in range(asset_limit - 1))
            session.add_all(
                CatalogEntry(
                    id=identifier,
                    tenant_id="north",
                    kind="document",
                    name=identifier,
                    parent_id=entry.parent_id,
                    workspace_id=entry.workspace_id,
                    project_id=entry.project_id,
                    created_by=subject,
                )
                for identifier in additional_assets
            )
            run.scope = {"asset_ids": [asset_id, *additional_assets]}
            count = await session.scalar(
                select(func.count()).select_from(ToolResult).where(ToolResult.run_id == run_id)
            )
            agent = await service.agents.find_by_id(run.agent_id)
            provider = await service.providers.find_by_id(agent.provider_id)
            for index in range(100):
                generation = GenerationReceipt(
                    id=f"old-generation-{index}",
                    start_sequence=0 if index < 99 else 1,
                    agent_id=agent.id,
                    agent_revision=agent.revision,
                    provider_id=provider.id,
                    provider_revision=provider.revision,
                    provider_kind=provider.kind,
                    model_id="controlled",
                    model_class="controlled",
                    api="chat",
                    started_at=timestamp(),
                    finished_at=timestamp(),
                    status="completed",
                )
                session.add(
                    ToolResult(
                        id=generation.id,
                        run_id=run_id,
                        kind="generation",
                        payload={"generation": generation.model_dump(mode="json")},
                    )
                )
            session.add_all(
                ToolResult(
                    id=f"full-command-result-{index}",
                    run_id=run_id,
                    kind="observation",
                    payload={"private": "x" * 1024},
                )
                for index in range(result_limit - count - 100)
            )
            await session.flush()
            # One latest empty manifest and 99 historical manifests exercise the
            # retained-identity bound without inventing 100 active generations.
            for index in range(100):
                value = MemoryManifest(
                    generation_id=f"old-generation-{index}",
                    run_id=run_id,
                    tenant_id="north",
                    subject=subject,
                    thread_id=run.thread_id,
                    mode="current_thread",
                    scope_sha256=digest({}),
                    organization_policy_revision=0,
                    effective_policy=OrganizationMemoryPolicy(),
                    input_sha256=digest([]),
                    created_at=timestamp(),
                ).model_dump(mode="json")
                session.add(
                    ChatMemoryManifest(
                        id=f"full-command-memory-{index}",
                        generation_id=f"old-generation-{index}",
                        run_id=run_id,
                        tenant_id="north",
                        subject=subject,
                        thread_id=run.thread_id,
                        start_sequence=0,
                        scope_sha256=digest({}),
                        manifest_json=value,
                        manifest_sha256=digest(value),
                        created_at=timestamp(),
                    )
                )
            await session.flush()
            engine = session.get_bind()
        source_calls, statements, lock_durations = [], [], []
        locked_at = {}
        original = SourceReader.runs

        async def observed_source(self, *args, **kwargs):
            assert all(current_unit_of_work(domain) is None for domain in ("primary", "canon", "structured"))
            source_calls.append(args)
            return await original(self, *args, **kwargs)

        def counted(connection, cursor, statement, parameters, execution_context, many):
            statements.append(statement)
            if "FOR UPDATE" in statement.upper() or "FOR SHARE" in statement.upper():
                locked_at.setdefault(id(connection), monotonic())

        def transaction_ended(connection):
            started_lock = locked_at.pop(id(connection), None)
            if started_lock is not None:
                lock_durations.append(monotonic() - started_lock)

        monkeypatch.setattr(SourceReader, "runs", observed_source)
        event.listen(engine, "before_cursor_execute", counted)
        event.listen(engine, "commit", transaction_ended)
        event.listen(engine, "rollback", transaction_ended)
        started = monotonic()
        denied = None
        result = None
        try:
            if command == "get":
                result = await proposals.get(subject, "north", run_id, proposal.id)
            elif command == "confirm":
                result = await proposals.confirm(
                    subject,
                    "north",
                    run_id,
                    proposal.id,
                    ProposalConfirmation(confirm=True, expected_revision=1),
                )
            else:
                result = await proposals.cancel(subject, "north", run_id, proposal.id, expected_revision=1)
        except (AccessDenied, InvalidRequestException) as error:
            denied = error
        finally:
            elapsed = monotonic() - started
            event.remove(engine, "before_cursor_execute", counted)
            event.remove(engine, "commit", transaction_ended)
            event.remove(engine, "rollback", transaction_ended)
        record_property(f"{command}_sql_at_{result_limit}_results_{asset_limit}_assets", len(statements))
        record_property(f"{command}_seconds_at_history_bound", elapsed)
        record_property(f"{command}_source_admissions_at_history_bound", len(source_calls))
        record_property(f"{command}_lock_statement_to_transaction_end_seconds", lock_durations)
        if result_limit > 1024 or asset_limit > 128:
            expected = "INVALID_SCOPE" if asset_limit > 128 else "MEMORY_PAGE_TOO_WIDE"
            assert denied is not None and denied.code == expected
            assert result is None and len(source_calls) <= 1
        else:
            assert denied is None
            assert result.status == {"get": "pending", "confirm": "applied", "cancel": "cancelled"}[command]
            assert len(source_calls) == 2

    client.portal.call(exercise)
