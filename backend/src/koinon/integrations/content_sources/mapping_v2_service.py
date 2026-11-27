# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Versioned folder API adapters over existing authorization and review units."""

from pyfly.container import service

from koinon.integrations.content_sources.folder_execution_gate import inspect_folder, policy_requirements
from koinon.integrations.content_sources.folder_execution_readiness import FolderExecutionReadiness
from koinon.integrations.content_sources.mapping_policies import SourcePolicies, SourcePolicyRepository
from koinon.integrations.content_sources.mapping_preview import SourceMappingPreview
from koinon.integrations.content_sources.mapping_review import SourceMappingReviews
from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.mapping_v2_dtos import (
    FolderMappingOutput,
    FolderReviewPage,
    FolderRunItem,
    FolderRunItemPage,
    FolderValidationItem,
    FolderValidationItemPage,
    LegacyMappingOutput,
    parse_mapping_policy,
)
from koinon.integrations.content_sources.mapping_validation import SourceMappingValidations
from koinon.integrations.content_sources.paused_policy_verification import PausedPolicyVerifier
from koinon.integrations.content_sources.sessions import SourceBrowserSessions
from koinon.integrations.content_sources.settings import ContentSourceSettings


@service(name="content_sources.folder_validations")
class FolderMappingValidations(SourceMappingValidations):
    api_version = 2
    item_type = FolderValidationItem
    item_page_type = FolderValidationItemPage


@service(name="content_sources.folder_policies")
class FolderPolicies(SourcePolicies):
    api_version = 2
    review_page_type = FolderReviewPage

    def _processing(self, selected, policy):
        value, reason = super()._processing(selected, policy)
        if value is not None and getattr(selected, "schema_version", 1) == 1:
            return [value], reason
        return value, reason

    def __init__(
        self,
        records: SourcePolicyRepository,
        reviews: SourceMappingReviews,
        preview: SourceMappingPreview,
        sessions: SourceBrowserSessions,
        settings: ContentSourceSettings,
        validations: FolderMappingValidations,
        execution_readiness: FolderExecutionReadiness | None = None,
        paused_verifier: PausedPolicyVerifier | None = None,
    ):
        super().__init__(records, reviews, preview, sessions, settings, validations, execution_readiness)
        self.paused_verifier = paused_verifier

    async def items(self, actor, tenant, review_id, *, limit=25, cursor=None, browser_session=None):
        page = await super().items(
            actor, tenant, review_id, limit=limit, cursor=cursor, browser_session=browser_session
        )
        if page.can_apply and getattr(page.normalized_policy, "schema_version", 1) == 2:
            status = await inspect_folder(
                self.execution_readiness, policy_requirements(page.normalized_policy, tenant)
            )
            if not status.available:
                return page.model_copy(
                    update={
                        "can_apply": False,
                        "processing_unavailable_reason": "not_configured"
                        if status.missing_roles
                        else "unavailable",
                        "missing_processing_roles": list(status.missing_roles),
                    }
                )
        return page


@service(name="content_sources.folder_mappings")
class FolderMappings(SourceMappings):
    api_version = 2
    run_item_type = FolderRunItem
    run_item_page_type = FolderRunItemPage

    async def _mapping_output(self, mapping, stored_policy, **values):
        if mapping.schema_version == 2:
            if values["can_sync"] or values["can_resume"]:
                status = await inspect_folder(
                    self.execution_readiness, policy_requirements(values["policy"], mapping.tenant_id)
                )
                if not status.available:
                    values.update(can_sync=False, can_resume=False)
            return FolderMappingOutput(**values)
        return LegacyMappingOutput(
            **values,
            compatibility="legacy_file"
            if stored_policy.policy_json.get("root_kind") == "file"
            else "legacy_single_mode",
        )

    def _mapping_summary(self, mapping, policy):
        values = {
            "schema_version": mapping.schema_version,
            "policy": parse_mapping_policy(policy.policy_json["request"]).model_dump(mode="json"),
        }
        if mapping.schema_version == 1:
            values["compatibility"] = (
                "legacy_file" if policy.policy_json.get("root_kind") == "file" else "legacy_single_mode"
            )
        return values


class VerifiedFolderPolicyChanges:
    """Bind durable compatibility evidence to the existing policy transaction."""

    def __init__(self, policies: FolderPolicies):
        self.policies = policies

    async def review(self, scope, operation_id, request):
        return await self.policies.review(
            scope.actor, scope.tenant, scope.browser_session, request, mapping_id=scope.mapping_id,
            expected_revision=request.expected_revision, upgrade_id=operation_id,
        )

    async def apply(self, scope, operation_id, request):
        return await self.policies.apply(
            scope.actor, scope.tenant, scope.browser_session, scope.mapping_id, request,
            upgrade_id=operation_id,
        )
