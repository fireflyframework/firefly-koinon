# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Read one exact retained document after complete identity-only context admission."""

import asyncio
import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from typing import Protocol

from pyfly.kernel import GoneException
from sqlalchemy.exc import DBAPIError

from koinon.answers.release_proof_dtos import ReleaseProofIdentity, ReleaseProofRequest, ReleaseProofSource
from koinon.assistants.memory.egress import MemoryEgress
from koinon.assistants.memory.egress_dtos import MemoryEgressBinding
from koinon.assistants.memory.recorded import RecordedMemoryRequest
from koinon.assistants.run_selection import RunSourceSelection, confirm_selection, operation_for_run
from koinon.assistants.snapshots import ConversationSnapshots
from koinon.catalog.errors import AccessDenied
from koinon.evidence.access import EvidenceAccess
from koinon.evidence.dtos import SourceReference
from koinon.evidence.recorded_dtos import RecordedDocumentReadInput
from koinon.evidence.recorded_identity import (
    EvidenceHistoryIdentity,
    RecordedContextIdentity,
    RecordedShareIdentity,
    recorded_contributors,
    recorded_unavailable,
)
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.read_context import reader_source_scope, reader_source_snapshot
from koinon.integrations.content_sources.read_service import SourceReader
from koinon.knowledge.document_history.dtos import DocumentPartContent
from koinon.knowledge.document_history.service import DocumentHistoryService
from koinon.knowledge.source_integrity_storage import HistoricalPartStorage
from koinon.security.authority import primary_authority
from koinon.sharing.service import ConversationShares

_active: ContextVar[object | None] = ContextVar("recorded_document_invocation", default=None)


@dataclass
class _Invocation:
    actor: str
    tenant: str
    body: RecordedDocumentReadInput
    body_json: str
    task: object
    nonce: object
    active: bool = True
    consumed: bool = False
    memory_request: RecordedMemoryRequest | None = None
    memory_authority: object | None = None
    historical_part_storage: HistoricalPartStorage | None = None

    def check(self):
        current = asyncio.current_task()
        if (
            not self.active
            or self.consumed
            or current is None
            or self.task is not current
            or current.cancelling()
            or _active.get() is not self
            or self.body.model_dump_json() != self.body_json
        ):
            raise recorded_unavailable()

    def consume(self):
        self.check()
        self.consumed = True


@contextmanager
def recorded_invocation(actor, tenant, body):
    """Keep retained admission private to exactly one task, request and lifetime."""
    value = _Invocation(actor, tenant, body, body.model_dump_json(), asyncio.current_task(), object())
    token = _active.set(value)
    try:
        yield value
    finally:
        value.active = False
        _active.reset(token)


def current_recorded_invocation():
    value = _active.get()
    if not isinstance(value, _Invocation):
        raise recorded_unavailable()
    value.check()
    return value


@dataclass(frozen=True)
class RecordedReadIdentity:
    """Private immutable admission; no protected output or transferable authority token."""

    actor: str
    tenant: str
    context: RecordedContextIdentity
    share: RecordedShareIdentity | None
    proofs: tuple[ReleaseProofIdentity, ...]
    source: ReleaseProofSource
    selection: RunSourceSelection
    task: object
    nonce: object
    fingerprint: str

    @staticmethod
    def digest(context, share, proofs, source, selection):
        encoded = json.dumps(
            [
                asdict(context),
                asdict(share) if share else None,
                [value.model_dump(mode="json") for value in proofs],
                source.model_dump(mode="json"),
                selection.model_dump(mode="json"),
            ],
            default=lambda value: value.model_dump(mode="json"),
            sort_keys=True,
        ).encode("utf-8")
        if len(encoded) > 4 * 1024 * 1024:
            raise recorded_unavailable()
        return sha256(encoded).hexdigest()

    def check(self, invocation):
        invocation.check()
        if (
            (self.actor, self.tenant) != (invocation.actor, invocation.tenant)
            or self.task is not asyncio.current_task()
            or self.nonce is not invocation.nonce
            or self.fingerprint
            != self.digest(self.context, self.share, self.proofs, self.source, self.selection)
        ):
            raise recorded_unavailable()


class RecordedDocumentProofs(Protocol):
    async def compare_context(
        self, requests: tuple[ReleaseProofRequest, ...]
    ) -> tuple[ReleaseProofIdentity, ...]: ...


class RecordedDocumentReader:
    def __init__(
        self,
        identities: EvidenceHistoryIdentity,
        proofs: RecordedDocumentProofs,
        access: EvidenceAccess,
        shares: ConversationShares,
        memory: MemoryEgress,
        source_reader: SourceReader,
        history: DocumentHistoryService,
    ):
        self.identities, self.proofs, self.access = identities, proofs, access
        self.shares, self.memory = shares, memory
        self.source_reader, self.history = source_reader, history

    async def _context(self, actor, tenant, body):
        context, share = body.context, None
        owner, run_id = actor, None
        if context.kind == "share":
            share = await self.shares.recorded_context(
                tenant,
                context.share_id,
                context.message_ids,
                body.source_reference_id,
                context.expected_revision,
            )
            owner, thread, messages = share.owner, share.thread_id, tuple(context.message_ids)
        elif context.kind == "run":
            run_id = context.run_id
            thread = await self.identities.run_thread(actor, tenant, run_id, context.message_id)
            messages = (context.message_id,)
        else:
            thread, messages = context.thread_id, tuple(context.message_ids)
        identity = await self.identities.recorded(
            owner,
            tenant,
            thread,
            messages,
            body.source_reference_id,
            run_id=run_id,
        )
        if context.kind == "conversation" and identity.fingerprint != context.expected_manifest_revision:
            raise recorded_unavailable()
        return identity, share

    async def _verified_share(self, tenant, body, share, proofs):
        if share is None:
            return None
        context = body.context
        selected = tuple(dict.fromkeys((p.header.run_id, p.header.generation_id) for p in proofs))
        verified = await self.shares.recorded_context(
            tenant,
            context.share_id,
            context.message_ids,
            body.source_reference_id,
            context.expected_revision,
            selected_generations=selected,
        )
        stamp = getattr(verified, "binding_originals_sha256", None)
        if not isinstance(stamp, str) or not re.fullmatch(r"[0-9a-f]{64}", stamp):
            raise recorded_unavailable()
        if replace(verified, binding_originals_sha256=None) != share:
            raise recorded_unavailable()
        return verified

    @staticmethod
    def _selection(identity, contributors):
        selections = dict(identity.selections)
        values = tuple(
            RunSourceSelection.model_validate_json(selections[proof.header.run_id]) for proof in contributors
        )
        if not values or any(value != values[0] for value in values):
            raise recorded_unavailable()
        return values[0]

    @staticmethod
    def _reference(source):
        value = source.model_dump(exclude={"source_reference_id", "supporting_result_ids"})
        return SourceReference(id=source.source_reference_id, title="Recorded document", **value)

    async def _share_output(self, share, source, requests):
        if json.loads(share.source_identity_json) != source.model_dump(exclude={"supporting_result_ids"}):
            raise recorded_unavailable()
        messages = {message["id"]: message for message in json.loads(share.messages_json)}
        for current in await self.identities.output_identities(requests):
            selected = messages.get(current.message_id)
            if selected is None:
                raise recorded_unavailable()
            ConversationSnapshots.check_output_identity(
                selected["role"],
                selected["text_sha256"],
                selected["result_ids"],
                selected["source_ids"],
                role=current.role,
                text_sha256=current.text_sha256,
                result_ids=current.result_ids or (),
                source_ids=current.source_ids or (),
            )

    async def _access(self, actor, tenant, identity, share, source):
        await self.access.check(
            actor,
            tenant,
            (self._reference(source),),
            permission="shares:read" if share else "evidence:read",
            owner_subject=identity.owner,
            originating_token_ids=share.originating_token_ids if share else (),
            creator_token_id=share.creator_token_id if share else None,
            creator_permission="shares:write" if share else None,
            identities_only=True,
        )

    async def _recheck(self, invocation, admitted, authority, *, local):
        admitted.check(invocation)
        identity, share, proofs = admitted.context, admitted.share, admitted.proofs
        source, selection = admitted.source, admitted.selection
        current, current_share = await self._context(invocation.actor, invocation.tenant, invocation.body)
        if current != identity:
            raise recorded_unavailable()
        async with primary_authority(fresh=True):
            compared = tuple(
                sorted(
                    await self.proofs.compare_context(current.requests),
                    key=lambda value: value.header.release_result_id,
                )
            )
        recorded_contributors(current.requests, compared)
        current_share = await self._verified_share(
            invocation.tenant, invocation.body, current_share, compared
        )
        if compared != proofs or current_share != share:
            raise recorded_unavailable()
        await self._access(invocation.actor, invocation.tenant, current, current_share, source)
        if current_share:
            await self._share_output(current_share, source, current.requests)
        else:
            await confirm_selection(
                self.source_reader,
                invocation.actor,
                invocation.tenant,
                selection,
                local=local,
            )
        await self.memory.recheck_recorded(authority)
        admitted.check(invocation)

    @staticmethod
    def _part(source, result):
        if (
            result.document_id != source.asset_id
            or result.catalog_source_id != source.source_id
            or result.source_version_id != source.source_version_id
            or result.extraction_id != source.extraction_id
            or result.source_part_id != source.source_part_id
            or result.sha256 != source.source_part_sha256
            or result.recorded_page != source.recorded_page
            or result.page_basis != source.page_basis
            or len(result.text.encode("utf-8")) > 1024 * 1024
            or sha256(result.text.encode("utf-8")).hexdigest() != source.source_part_sha256
        ):
            raise recorded_unavailable()

    async def read(self, actor, tenant_id, body: RecordedDocumentReadInput) -> DocumentPartContent:
        # Revalidate values even for internal callers using an unchecked model_copy or model_construct.
        body_value = RecordedDocumentReadInput.model_validate_json(body.model_dump_json())
        if len(body_value.model_dump_json().encode("utf-8")) > 128 * 1024:
            raise recorded_unavailable()
        authority = None
        context_admitted = False
        try:
            with recorded_invocation(actor, tenant_id, body) as invocation:
                identity, share = await self._context(actor, tenant_id, body_value)
                async with primary_authority(fresh=True):
                    proofs = tuple(
                        sorted(
                            await self.proofs.compare_context(identity.requests),
                            key=lambda value: value.header.release_result_id,
                        )
                    )
                source, contributors = recorded_contributors(identity.requests, proofs)
                share = await self._verified_share(tenant_id, body_value, share, proofs)
                selection = self._selection(identity, contributors)
                await self._access(actor, tenant_id, identity, share, source)
                if share:
                    await self._share_output(share, source, identity.requests)
                bindings = (
                    tuple(
                        MemoryEgressBinding.model_validate(value)
                        for value in json.loads(share.memory_bindings_json)
                    )
                    if share
                    else None
                )
                if bindings is not None:
                    selected = {(p.header.run_id, p.header.generation_id) for p in proofs}
                    bindings = tuple(b for b in bindings if (b.run_id, b.generation_id) in selected)
                memory_request = RecordedMemoryRequest(
                    identity.owner,
                    tenant_id,
                    proofs,
                    reader_subject=actor,
                    requested_source=source,
                    transfer=share is not None,
                    consent=share.memory_transfer_consented if share else False,
                    creator_token_id=share.creator_token_id if share else None,
                    release=("share", share.share_id) if share else None,
                    expected_bindings=bindings,
                    originating_token_ids=share.originating_token_ids if share else (),
                )
                invocation.memory_request = memory_request
                storage = invocation.historical_part_storage = HistoricalPartStorage(invocation)
                authority = await self.memory.authorize_recorded(
                    identity.owner,
                    tenant_id,
                    proofs,
                    reader_subject=actor,
                    requested_source=source,
                    transfer=memory_request.transfer,
                    consent=memory_request.consent,
                    creator_token_id=memory_request.creator_token_id,
                    release=memory_request.release,
                    expected_bindings=bindings,
                    **(
                        {"originating_token_ids": memory_request.originating_token_ids}
                        if memory_request.originating_token_ids
                        else {}
                    ),
                )
                context_admitted = True
                if body_value.context.kind == "share":
                    operation = await self.source_reader.begin(
                        actor,
                        tenant_id,
                        body_value.context.reader_source_connections,
                    )
                else:
                    operation, _ = await operation_for_run(
                        self.source_reader,
                        actor,
                        tenant_id,
                        selection.model_dump(),
                    )
                await self.source_reader.entries(
                    actor,
                    tenant_id,
                    (source.asset_id,),
                    version_id=source.source_version_id,
                    extraction_id=source.extraction_id,
                    part_id=source.source_part_id,
                    operation=operation,
                )
                admitted = RecordedReadIdentity(
                    actor,
                    tenant_id,
                    identity,
                    share,
                    proofs,
                    source,
                    selection,
                    asyncio.current_task(),
                    invocation.nonce,
                    RecordedReadIdentity.digest(identity, share, proofs, source, selection),
                )
                await self._recheck(
                    invocation,
                    admitted,
                    authority,
                    local=False,
                )
                # Native reads inherit this exact original intent, including saved-selection revision.
                with (
                    storage.requested_read(),
                    reader_source_scope(actor, tenant_id, operation.selection.connections),
                    reader_source_snapshot(actor, tenant_id, operation.selection),
                ):
                    result = await self.history.part(
                        actor,
                        tenant_id,
                        source.asset_id,
                        source.source_version_id,
                        source.extraction_id,
                        source.source_part_id,
                    )
                self._part(source, result)
                await operation.release()
                await storage.verify_storage()
                async with operation.read_fence():
                    await self._recheck(
                        invocation,
                        admitted,
                        authority,
                        local=True,
                    )
                    async with storage.native_fence():
                        self._part(source, result)
                        storage.check_deadline()
                        invocation.consume()
                        return result
        except SourceError as error:
            if context_admitted:
                raise
            raise recorded_unavailable() from error
        except (AccessDenied, ValueError, KeyError, TypeError, GoneException, DBAPIError) as error:
            raise recorded_unavailable() from error
        finally:
            if authority is not None:
                self.memory.discard_recorded(authority)
