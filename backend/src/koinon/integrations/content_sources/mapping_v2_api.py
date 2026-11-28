# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Folder API generation; connection and provider browsing remain on v1."""

from uuid import UUID

from pyfly.container import Provider, rest_controller
from pyfly.kernel import ServiceUnavailableException
from pyfly.web import Body, PathVar, QueryParam, Valid, get_mapping, post_mapping, request_mapping
from starlette.requests import Request

from koinon.integrations.content_sources.controllers import _actor, _safe, _session
from koinon.integrations.content_sources.folder_execution_gate import inspect_folder, requirements
from koinon.integrations.content_sources.folder_execution_readiness import FolderExecutionReadiness
from koinon.integrations.content_sources.mapping_api import SourceMappingController
from koinon.integrations.content_sources.mapping_v2_dtos import (
    FolderCapabilitiesOutput,
    FolderMappingPage,
    FolderOperationReceipt,
    FolderPolicyOperationOutput,
    FolderPolicyReviewInput,
    FolderProcessingCapabilities,
    FolderReviewPage,
    FolderRunItemPage,
    FolderValidationItemPage,
    VersionedExistingPolicyReviewInput,
    VersionedMappingOutput,
    VersionedMappingValidationInput,
    current_folder_processing,
)
from koinon.integrations.content_sources.mapping_v2_service import (
    FolderMappings,
    FolderMappingValidations,
    FolderPolicies,
)
from koinon.integrations.content_sources.mapping_validation_api import SourceMappingValidationController
from koinon.integrations.content_sources.mapping_validation_dtos import (
    SourceMappingValidationOutput,
)
from koinon.integrations.content_sources.presentation import SourcePresentation
from koinon.integrations.content_sources.processing_presentation import SourceProcessing
from koinon.integrations.content_sources.replacement_preview import SourceReplacementPreviews
from koinon.integrations.content_sources.sync_dtos import (
    SourcePolicyApplyInput,
    SourceReplacementPreview,
    SourceReplacementPreviewInput,
)


@rest_controller
@request_mapping("/api/v2/tenants/{tenant_id}/content-sources")
class FolderMappingController(SourceMappingController):
    def __init__(
        self,
        policies: FolderPolicies,
        mappings: FolderMappings,
        replacements: Provider[SourceReplacementPreviews | None] | None = None,
    ):
        super().__init__(policies, mappings, replacements)

    @get_mapping("/operations/{operation_id}")
    async def initial_operation(
        self,
        tenant_id: PathVar[str],
        operation_id: PathVar[str],
        action: QueryParam[str],
        request: Request,
    ) -> FolderOperationReceipt:
        return await _safe(self.mappings.initial_operation(_actor(request), tenant_id, operation_id, action))

    @get_mapping("/mappings/{mapping_id}/operations/{operation_id}")
    async def operation(
        self,
        tenant_id: PathVar[str],
        mapping_id: PathVar[str],
        operation_id: PathVar[str],
        action: QueryParam[str],
        request: Request,
    ) -> FolderOperationReceipt:
        return await _safe(
            self.mappings.operation(_actor(request), tenant_id, mapping_id, operation_id, action)
        )

    @post_mapping("/mappings", status_code=201)
    async def create(
        self,
        tenant_id: PathVar[str],
        body: Valid[Body[SourcePolicyApplyInput]],
        request: Request,
    ) -> FolderPolicyOperationOutput:
        return FolderPolicyOperationOutput.model_validate(await super().create(tenant_id, body, request))

    @post_mapping("/mappings/{mapping_id}/apply")
    async def apply(
        self,
        tenant_id: PathVar[str],
        mapping_id: PathVar[str],
        body: Valid[Body[SourcePolicyApplyInput]],
        request: Request,
    ) -> FolderPolicyOperationOutput:
        return FolderPolicyOperationOutput.model_validate(
            await super().apply(tenant_id, mapping_id, body, request)
        )

    @get_mapping("/mappings")
    async def mappings_page(
        self,
        tenant_id: PathVar[str],
        request: Request,
        limit: QueryParam[int] = 25,
        cursor: QueryParam[str | None] = None,
    ) -> FolderMappingPage:
        return FolderMappingPage.model_validate(
            await _safe(self.mappings.list(_actor(request), tenant_id, limit=limit, cursor=cursor))
        )

    @post_mapping("/mappings/{mapping_id}/objects/{object_id}/replacement-preview")
    async def replacement_preview(
        self,
        tenant_id: PathVar[str],
        mapping_id: PathVar[str],
        object_id: PathVar[str],
        body: Valid[Body[SourceReplacementPreviewInput]],
        request: Request,
    ) -> SourceReplacementPreview:
        return await super().replacement_preview(tenant_id, mapping_id, object_id, body, request)

    @get_mapping("/runs/{run_id}/items")
    async def run_items(
        self,
        tenant_id: PathVar[str],
        run_id: PathVar[str],
        request: Request,
        limit: QueryParam[int] = 25,
        cursor: QueryParam[str | None] = None,
    ) -> FolderRunItemPage:
        return await _safe(
            self.mappings.run_items(
                _actor(request),
                tenant_id,
                run_id,
                limit=limit,
                cursor=cursor,
            )
        )

    @get_mapping("/mappings/{mapping_id}")
    async def get(
        self, tenant_id: PathVar[str], mapping_id: PathVar[str], request: Request
    ) -> VersionedMappingOutput:
        return await _safe(self.mappings.get(_actor(request), tenant_id, mapping_id))

    @post_mapping("/mapping-reviews", status_code=201)
    async def review(
        self, tenant_id: PathVar[str], body: Valid[Body[FolderPolicyReviewInput]], request: Request
    ) -> FolderPolicyOperationOutput:
        result = await _safe(self.policies.review(_actor(request), tenant_id, _session(request), body))
        return result

    @post_mapping("/mappings/{mapping_id}/reviews", status_code=201)
    async def revise(
        self,
        tenant_id: PathVar[str],
        mapping_id: PathVar[str],
        body: Valid[Body[VersionedExistingPolicyReviewInput]],
        request: Request,
    ) -> FolderPolicyOperationOutput:
        result = await _safe(
            self.policies.review(
                _actor(request),
                tenant_id,
                _session(request),
                body.root,
                mapping_id=mapping_id,
                expected_revision=body.root.expected_revision,
            )
        )
        return result

    @get_mapping("/mapping-reviews/{review_id}/items")
    async def items(
        self,
        tenant_id: PathVar[str],
        review_id: PathVar[str],
        request: Request,
        limit: QueryParam[int] = 25,
        cursor: QueryParam[str | None] = None,
    ) -> FolderReviewPage:
        return await _safe(
            self.policies.items(
                _actor(request),
                tenant_id,
                review_id,
                limit=limit,
                cursor=cursor,
                browser_session=_session(request),
            )
        )


@rest_controller
@request_mapping("/api/v2/tenants/{tenant_id}/content-sources")
class FolderMappingValidationController(SourceMappingValidationController):
    def __init__(self, validations: FolderMappingValidations):
        super().__init__(validations)

    @post_mapping("/mapping-validations", status_code=201)
    async def begin(
        self,
        tenant_id: PathVar[str],
        body: Valid[Body[VersionedMappingValidationInput]],
        request: Request,
    ) -> SourceMappingValidationOutput:
        return await _safe(
            self.validations.begin_validation(_actor(request), tenant_id, _session(request), body.root)
        )

    @get_mapping("/mapping-validations/{validation_id}/items")
    async def items(
        self,
        tenant_id: PathVar[str],
        validation_id: PathVar[UUID],
        request: Request,
        cursor: QueryParam[str | None] = None,
        limit: QueryParam[int] = 25,
    ) -> FolderValidationItemPage:
        return await _safe(
            self.validations.validation_items(
                _actor(request),
                tenant_id,
                _session(request),
                validation_id,
                limit=limit,
                cursor=cursor,
            )
        )


@rest_controller
@request_mapping("/api/v2/tenants/{tenant_id}/content-sources")
class FolderCapabilitiesController:
    def __init__(
        self,
        presentation: SourcePresentation,
        processing: SourceProcessing,
        execution_readiness: FolderExecutionReadiness | None = None,
    ):
        self.presentation, self.processing = presentation, processing
        self.execution_readiness = execution_readiness

    @get_mapping("/capabilities")
    async def get(self, tenant_id: PathVar[str], request: Request) -> FolderCapabilitiesOutput:
        existing = await self.presentation.capabilities(_actor(request), tenant_id)
        folder = None
        available = False
        try:
            current = current_folder_processing(self.processing)
            folder = FolderProcessingCapabilities(
                routing_revision=current.routing_revision,
                routes=list(current.routes),
                processing=list(current.processing),
                exports=list(current.exports),
            )
            required = requirements(
                current.routing_revision, {route.mode: route.processor_revision for route in current.routes}
            )
            available = (await inspect_folder(self.execution_readiness, required)).available
        except ServiceUnavailableException:
            pass
        return FolderCapabilitiesOutput(
            **existing.model_dump(),
            folder_processing=folder,
            folder_creation_available=available,
        )
