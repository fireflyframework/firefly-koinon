# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Authenticated folder verification operations used by the synchronization wizard."""

from uuid import UUID

from pydantic import RootModel
from pyfly.container import rest_controller
from pyfly.web import Body, PathVar, QueryParam, Valid, get_mapping, post_mapping, request_mapping
from starlette.requests import Request

from koinon.integrations.content_sources.controllers import _actor, _safe, _session
from koinon.integrations.content_sources.folder_policy_upgrades import (
    FolderPolicyUpgrades,
    UpgradeItemPage,
    UpgradeScope,
    UpgradeStatus,
)
from koinon.integrations.content_sources.folder_upgrade_authority import FolderUpgradeAuthority
from koinon.integrations.content_sources.folder_upgrade_postgres import SqlFolderUpgradeOperations
from koinon.integrations.content_sources.mapping_policies import policy_deadline
from koinon.integrations.content_sources.mapping_v2_dtos import (
    FolderExistingPolicyReviewInput,
    FolderPolicyOperationOutput,
)
from koinon.integrations.content_sources.mapping_v2_service import FolderPolicies, VerifiedFolderPolicyChanges
from koinon.integrations.content_sources.sync_dtos import SourcePolicyApplyInput


class FolderUpgradeOutput(RootModel[UpgradeStatus]):
    """Durable status with only those item details the caller can currently read."""


class FolderUpgradeItemsOutput(RootModel[UpgradeItemPage]):
    """One authorized page of retained file verification results."""


def _scope(request: Request, tenant_id: str, mapping_id: str) -> UpgradeScope:
    return UpgradeScope(_actor(request), tenant_id, mapping_id, _session(request))


@rest_controller
@request_mapping("/api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/upgrade-operations")
class FolderUpgradeController:
    def __init__(
        self,
        authority: FolderUpgradeAuthority,
        operations: SqlFolderUpgradeOperations,
        policies: FolderPolicies,
    ):
        self.upgrades = FolderPolicyUpgrades(authority, operations, VerifiedFolderPolicyChanges(policies))

    @post_mapping("", status_code=202)
    async def start(
        self,
        tenant_id: PathVar[str],
        mapping_id: PathVar[str],
        body: Valid[Body[FolderExistingPolicyReviewInput]],
        request: Request,
    ) -> FolderUpgradeOutput:
        return FolderUpgradeOutput(
            await _safe(self.upgrades.start(_scope(request, tenant_id, mapping_id), body))
        )

    @get_mapping("/{operation_id}")
    async def status(
        self, tenant_id: PathVar[str], mapping_id: PathVar[str], operation_id: PathVar[UUID], request: Request
    ) -> FolderUpgradeOutput:
        return FolderUpgradeOutput(
            await _safe(self.upgrades.status(_scope(request, tenant_id, mapping_id), operation_id))
        )

    @get_mapping("/{operation_id}/items")
    async def items(
        self,
        tenant_id: PathVar[str],
        mapping_id: PathVar[str],
        operation_id: PathVar[UUID],
        request: Request,
        limit: QueryParam[int] = 25,
        cursor: QueryParam[str | None] = None,
    ) -> FolderUpgradeItemsOutput:
        return FolderUpgradeItemsOutput(
            await _safe(
                policy_deadline(self.upgrades.items)(
                    _scope(request, tenant_id, mapping_id), operation_id, limit, cursor
                )
            )
        )

    @post_mapping("/{operation_id}/cancel")
    async def cancel(
        self, tenant_id: PathVar[str], mapping_id: PathVar[str], operation_id: PathVar[UUID], request: Request
    ) -> FolderUpgradeOutput:
        return FolderUpgradeOutput(
            await _safe(self.upgrades.cancel(_scope(request, tenant_id, mapping_id), operation_id))
        )

    @post_mapping("/{operation_id}/renew")
    async def renew(
        self,
        tenant_id: PathVar[str],
        mapping_id: PathVar[str],
        operation_id: PathVar[UUID],
        body: Valid[Body[FolderExistingPolicyReviewInput]],
        request: Request,
    ) -> FolderUpgradeOutput:
        return FolderUpgradeOutput(
            await _safe(self.upgrades.renew(_scope(request, tenant_id, mapping_id), operation_id, body))
        )

    @post_mapping("/{operation_id}/review", status_code=201)
    async def review(
        self,
        tenant_id: PathVar[str],
        mapping_id: PathVar[str],
        operation_id: PathVar[UUID],
        body: Valid[Body[FolderExistingPolicyReviewInput]],
        request: Request,
    ) -> FolderPolicyOperationOutput:
        return await _safe(self.upgrades.review(_scope(request, tenant_id, mapping_id), operation_id, body))

    @post_mapping("/{operation_id}/apply")
    async def apply(
        self,
        tenant_id: PathVar[str],
        mapping_id: PathVar[str],
        operation_id: PathVar[UUID],
        body: Valid[Body[SourcePolicyApplyInput]],
        request: Request,
    ) -> FolderPolicyOperationOutput:
        return await _safe(self.upgrades.apply(_scope(request, tenant_id, mapping_id), operation_id, body))
