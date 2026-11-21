# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Current mapping and original-file permissions for operation progress."""

from pyfly.container import service
from sqlalchemy import select

from koinon.integrations.content_sources.folder_policy_upgrades import UpgradeScope
from koinon.integrations.content_sources.import_entities import SourceImportAttempt
from koinon.integrations.content_sources.mapping_entities import SourceObject
from koinon.integrations.content_sources.mapping_v2_service import FolderMappings
from koinon.integrations.content_sources.read_authority import SourceReadAuthority
from koinon.integrations.content_sources.read_dtos import LocalSourcePin, ReaderSourceSelection
from koinon.integrations.content_sources.sync_entities import SourceImportedVersion
from koinon.security.authority import primary_authority


@service(name="content_sources.folder_upgrade_authority")
class FolderUpgradeAuthority:
    def __init__(self, mappings: FolderMappings, readers: SourceReadAuthority):
        self.mappings = mappings
        self.readers = readers

    async def require(self, scope: UpgradeScope) -> None:
        await self.mappings.connections.sessions.require(scope.actor, scope.browser_session)
        await self.readers.catalog._refresh_managed_memberships(scope.actor)
        async with primary_authority(read_only=False, fresh=True):
            await self.mappings._scope(
                scope.actor, scope.tenant, scope.mapping_id, write=True, check_api=False
            )

    async def can_disclose_object(self, scope: UpgradeScope, object_id: str) -> bool:
        async with primary_authority(read_only=False, fresh=True):
            mapping, _, _ = await self.mappings._scope(
                scope.actor, scope.tenant, scope.mapping_id, write=True, check_api=False
            )
            version = await self.mappings.controls._require_session().scalar(
                select(SourceImportedVersion)
                .join(SourceImportAttempt, SourceImportAttempt.id == SourceImportedVersion.attempt_id)
                .join(SourceObject, SourceObject.id == SourceImportAttempt.object_id)
                .where(
                    SourceObject.id == object_id,
                    SourceObject.tenant_id == scope.tenant,
                    SourceObject.mapping_id == scope.mapping_id,
                    SourceImportAttempt.tenant_id == scope.tenant,
                    SourceImportedVersion.tenant_id == scope.tenant,
                    SourceObject.published_native_version_id == SourceImportedVersion.native_version_id,
                )
            )
            if version is None or version.domain not in ("canon", "structured"):
                return False
            pin = LocalSourcePin(
                version.asset_id,
                version.domain,
                version.native_workspace_id,
                version.native_source_id,
                version.native_version_id,
                version.extraction_id,
            )
            account = ReaderSourceSelection(
                provider=mapping.provider,
                external_tenant=mapping.external_tenant,
                connection_id=mapping.connection_id,
            )
        await self.readers.check(scope.actor, scope.tenant, (pin,), (account,))
        return True
