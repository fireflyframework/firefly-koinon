# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
from pyfly.container import Provider, service
from pyfly.kernel import ServiceUnavailableException

from koinon.assistants.run_selection import confirm_selection
from koinon.catalog.errors import AccessDenied
from koinon.evidence.dtos import EvidenceManifest
from koinon.evidence.recorded_identity import EvidenceHistoryIdentity
from koinon.evidence.reviews import EvidenceReviews
from koinon.exports.dtos import MessageSelection
from koinon.integrations.content_sources.read_context import reader_source_scope, reader_source_snapshot
from koinon.integrations.content_sources.read_service import SourceReader


@service(name="evidence.manifests")
class ConversationEvidence:
    def __init__(
        self,
        reviews: EvidenceReviews,
        identities: EvidenceHistoryIdentity,
        source_reader: Provider[SourceReader | None] | None = None,
    ):
        self.reviews = reviews
        self.identities = identities
        self.source_reader = source_reader

    async def conversation(self, subject, tenant_id, body: MessageSelection) -> EvidenceManifest:
        revision = await self.identities.revision(subject, tenant_id, body.thread_id, body.message_ids)
        selection = await self.identities.selection(subject, tenant_id, body.thread_id, body.message_ids)
        reader = self.source_reader.get() if self.source_reader else None
        if reader is None and selection.connections:
            raise AccessDenied("This evidence is unavailable", code="EVIDENCE_UNAVAILABLE")
        if reader is not None:
            await confirm_selection(reader, subject, tenant_id, selection)
        with (
            reader_source_scope(subject, tenant_id, selection.connections),
            reader_source_snapshot(subject, tenant_id, selection.snapshot()),
        ):
            result = await self._conversation(subject, tenant_id, body, revision)
        if await self.identities.selection(subject, tenant_id, body.thread_id, body.message_ids) != selection:
            raise AccessDenied("This evidence changed; reopen it", code="EVIDENCE_UNAVAILABLE")
        if reader is not None:
            await confirm_selection(reader, subject, tenant_id, selection)
        return result

    async def _conversation(self, subject, tenant_id, body, revision):
        port = self.reviews.snapshots.get()
        if port is None:
            raise ServiceUnavailableException(
                "Conversation sources are not configured", code="CONVERSATION_SNAPSHOT_UNAVAILABLE"
            )
        snapshot = await port.snapshot(subject, tenant_id, body.thread_id, body.message_ids)
        if (
            snapshot.owner_subject != subject
            or snapshot.tenant_id != tenant_id
            or snapshot.thread_id != body.thread_id
            or set(body.message_ids) != {item.id for item in snapshot.messages}
        ):
            raise AccessDenied("This evidence is unavailable", code="EVIDENCE_UNAVAILABLE")
        await self.reviews.access.check(
            subject,
            tenant_id,
            snapshot.sources,
            permission="evidence:read",
            originating_token_ids=snapshot.originating_token_ids,
        )
        resolver = self.reviews.sources.get()
        sources = (
            await resolver.resolve(subject, tenant_id, snapshot.sources) if resolver else snapshot.sources
        )
        omissions = []
        if not snapshot.source_manifest_complete:
            omissions.append("Historical source provenance is incomplete.")
        if any(message.private_derived for message in snapshot.messages):
            omissions.append("Private attachment files and their metadata are excluded.")
        if await self.identities.revision(subject, tenant_id, body.thread_id, body.message_ids) != revision:
            raise AccessDenied("This evidence changed; reopen it", code="EVIDENCE_UNAVAILABLE")
        return EvidenceManifest(
            revision=revision,
            sources=sources,
            complete=snapshot.source_manifest_complete,
            omissions=tuple(omissions),
        )
