# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Current provider and local mapping authority for background publication."""

from typing import Protocol

from koinon.integrations.content_sources.dtos import Account, SourceScope
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.lifecycle import _no_remote_unit
from koinon.integrations.content_sources.mapping_ancestry import FolderAncestry
from koinon.integrations.content_sources.mapping_v2_dtos import (
    parse_mapping_policy,
    require_mapping_processing,
)
from koinon.integrations.content_sources.metadata_publication import MetadataReadGrants
from koinon.integrations.content_sources.processing_presentation import SourceProcessing
from koinon.integrations.content_sources.provider_ports import ContentSourceFactory
from koinon.integrations.content_sources.read_authority import source_authority
from koinon.integrations.content_sources.reader_access import _OperationToken
from koinon.integrations.content_sources.repositories import SourceConnectionRepository
from koinon.integrations.content_sources.sync_controls import SyncAuthorityCapture
from koinon.integrations.content_sources.worker_ports import WorkerMappingReads
from koinon.security.authority import primary_authority


class PublicationMappingReads(WorkerMappingReads, Protocol):
    """A reviewed processing profile and live delegated read authority for its mapping."""

    processing: SourceProcessing


class MappingPublicationAuthority:
    def __init__(
        self,
        connections: MetadataReadGrants,
        browser: ContentSourceFactory,
        processing: SourceProcessing,
        records: SourceConnectionRepository,
    ):
        self.connections, self.browser, self.processing = connections, browser, processing
        self.records = records

    async def remote_capture(
        self, actor, tenant, mapping, policy, *, processing_required=True
    ) -> SyncAuthorityCapture:
        _no_remote_unit()
        selected = parse_mapping_policy(policy.policy_json["request"])
        processing = (
            require_mapping_processing(
                selected, self.processing, policy.policy_json.get("processing_revision")
            )
            if processing_required
            else None
        )
        account = Account(mapping.provider, mapping.external_subject, mapping.external_tenant)
        grant = await self.connections.read_grant(actor, tenant, mapping.connection_id, account)
        scope = SourceScope(account, mapping.drive_id)
        async with self.browser.source(scope, _OperationToken(account, grant.token)) as adapter:
            proof = await FolderAncestry(adapter, scope).capture((mapping.root_id,))
        await self.connections.confirm_read_grant(actor, tenant, mapping.connection_id, grant)
        if tuple(policy.root_ancestry_json) != (
            mapping.root_id,
            *proof.ancestors(mapping.root_id),
        ) or proof.root_kind(mapping.root_id) != policy.policy_json.get("root_kind", "folder"):
            raise SourceError("authority_changed")
        async with primary_authority(fresh=True):
            current = await self.records.owned(tenant, actor, mapping.connection_id)
            if current is None or current.revision != grant.revision:
                raise SourceError("authority_changed")
            payload, digest = source_authority(current)
            if digest != policy.authority_sha256 or payload != policy.policy_json.get("authority"):
                raise SourceError("authority_changed")
        if processing is not None:
            require_mapping_processing(selected, self.processing, processing)
        return SyncAuthorityCapture(
            grant.revision,
            digest,
            policy.id,
            policy.policy_sha256,
            processing,
        )
