# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Generated explicit v2 methods; legacy methods retain v1 semantics."""

from abc import ABC, abstractmethod
from typing import Any
from urllib.parse import quote

from pydantic import TypeAdapter

from koinon_sdk.folder_sources import (
    FolderCapabilitiesOutput,
    FolderMappingPage,
    FolderOperationReceipt,
    FolderPolicyOperationOutput,
    FolderPolicyReviewInput,
    FolderReviewPage,
    FolderRunItemPage,
    FolderValidationItemPage,
    VersionedExistingPolicyReviewInput,
    VersionedMappingOutput,
    VersionedMappingValidationInput,
)
from koinon_sdk.source_sync import (
    SourceControlInput,
    SourceControlOutput,
    SourceExcludedItemPage,
    SourcePolicyApplyInput,
    SourceReplacementPreview,
    SourceReplacementPreviewInput,
    SourceRunOutput,
)
from koinon_sdk.source_sync_pages import SourceRunPage
from koinon_sdk.source_validation import (
    SourceMappingValidationAbandonInput,
    SourceMappingValidationContinueInput,
    SourceMappingValidationOutput,
    SourcePreparationPage,
    SourcePreparationSummary,
)


class FolderSourcesClientMixin(ABC):
    @staticmethod
    @abstractmethod
    def _tenant(tenant_id: str) -> str:
        raise NotImplementedError

    @abstractmethod
    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        raise NotImplementedError

    async def folder_source_review_excluded_items(
        self, tenant_id: str, review_id: str, *, limit: int = 25, cursor: str | None = None
    ) -> SourceExcludedItemPage:
        return SourceExcludedItemPage.model_validate(
            await self._request(
                "GET",
                self._tenant(tenant_id)
                + "/content-sources/mapping-reviews/"
                + quote(review_id, safe="")
                + "/excluded-items",
                params={"limit": limit, "cursor": cursor},
                api_version=2,
            )
        )

    async def folder_source_mapping_excluded_items(
        self, tenant_id: str, mapping_id: str, *, limit: int = 25, cursor: str | None = None
    ) -> SourceExcludedItemPage:
        return SourceExcludedItemPage.model_validate(
            await self._request(
                "GET",
                self._tenant(tenant_id)
                + "/content-sources/mappings/"
                + quote(mapping_id, safe="")
                + "/excluded-items",
                params={"limit": limit, "cursor": cursor},
                api_version=2,
            )
        )

    async def folder_source_preparations(
        self, tenant_id: str, *, limit: int = 25, cursor: str | None = None
    ) -> SourcePreparationPage:
        return SourcePreparationPage.model_validate(
            await self._request(
                "GET",
                self._tenant(tenant_id) + "/content-sources/mapping-validations",
                params={"limit": limit, "cursor": cursor},
                api_version=2,
            )
        )

    async def folder_discard_source_preparation(
        self, tenant_id: str, validation_id: str, value: SourceMappingValidationAbandonInput
    ) -> SourcePreparationSummary:
        """Request owner-only cleanup; this never transfers a continuation to this session."""
        return SourcePreparationSummary.model_validate(
            await self._request(
                "POST",
                self._tenant(tenant_id)
                + "/content-sources/mapping-validations/"
                + quote(str(validation_id), safe="")
                + "/discard",
                json=value.model_dump(mode="json", exclude_unset=True),
                api_version=2,
            )
        )

    async def folder_source_replacement_preview(
        self, tenant_id: str, mapping_id: str, object_id: str, value: SourceReplacementPreviewInput
    ) -> SourceReplacementPreview:
        """Read a bounded preview; the server requires a live native browser session."""
        return SourceReplacementPreview.model_validate(
            await self._request(
                "POST",
                self._tenant(tenant_id)
                + "/content-sources/mappings/"
                + quote(mapping_id, safe="")
                + "/objects/"
                + quote(object_id, safe="")
                + "/replacement-preview",
                json=value.model_dump(mode="json", exclude_unset=True),
                api_version=2,
            )
        )

    async def folder_source_capabilities(self, tenant_id: str) -> FolderCapabilitiesOutput:
        return FolderCapabilitiesOutput.model_validate(
            await self._request(
                "GET", self._tenant(tenant_id) + "/content-sources/capabilities", api_version=2
            )
        )

    async def folder_source_mappings(
        self, tenant_id: str, *, limit: int = 25, cursor: str | None = None
    ) -> FolderMappingPage:
        return TypeAdapter(FolderMappingPage).validate_python(
            await self._request(
                "GET",
                self._tenant(tenant_id) + "/content-sources" + "/" + "mappings",
                params={"limit": limit, "cursor": cursor},
                api_version=2,
            )
        )

    async def folder_source_mapping(self, tenant_id: str, mapping_id: str) -> VersionedMappingOutput:
        return TypeAdapter(VersionedMappingOutput).validate_python(
            await self._request(
                "GET",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "mappings"
                + "/"
                + quote(str(mapping_id), safe=""),
                api_version=2,
            )
        )

    async def folder_source_mapping_runs(
        self, tenant_id: str, mapping_id: str, *, limit: int = 25, cursor: str | None = None
    ) -> SourceRunPage:
        return TypeAdapter(SourceRunPage).validate_python(
            await self._request(
                "GET",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "mappings"
                + "/"
                + quote(str(mapping_id), safe="")
                + "/"
                + "runs",
                params={"limit": limit, "cursor": cursor},
                api_version=2,
            )
        )

    async def folder_source_initial_operation(
        self, tenant_id: str, operation_id: str, *, action: str
    ) -> FolderOperationReceipt:
        return TypeAdapter(FolderOperationReceipt).validate_python(
            await self._request(
                "GET",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "operations"
                + "/"
                + quote(str(operation_id), safe=""),
                params={"action": action},
                api_version=2,
            )
        )

    async def folder_source_operation(
        self, tenant_id: str, mapping_id: str, operation_id: str, *, action: str
    ) -> FolderOperationReceipt:
        return TypeAdapter(FolderOperationReceipt).validate_python(
            await self._request(
                "GET",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "mappings"
                + "/"
                + quote(str(mapping_id), safe="")
                + "/"
                + "operations"
                + "/"
                + quote(str(operation_id), safe=""),
                params={"action": action},
                api_version=2,
            )
        )

    async def folder_source_run(self, tenant_id: str, run_id: str) -> SourceRunOutput:
        return TypeAdapter(SourceRunOutput).validate_python(
            await self._request(
                "GET",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "runs"
                + "/"
                + quote(str(run_id), safe=""),
                api_version=2,
            )
        )

    async def folder_source_run_items(
        self, tenant_id: str, run_id: str, *, limit: int = 25, cursor: str | None = None
    ) -> FolderRunItemPage:
        return TypeAdapter(FolderRunItemPage).validate_python(
            await self._request(
                "GET",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "runs"
                + "/"
                + quote(str(run_id), safe="")
                + "/"
                + "items",
                params={"limit": limit, "cursor": cursor},
                api_version=2,
            )
        )

    async def folder_cancel_source_run(
        self, tenant_id: str, run_id: str, value: SourceControlInput
    ) -> SourceControlOutput:
        return TypeAdapter(SourceControlOutput).validate_python(
            await self._request(
                "POST",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "runs"
                + "/"
                + quote(str(run_id), safe="")
                + "/"
                + "cancel",
                json=value.model_dump(mode="json", by_alias=True, exclude_unset=True),
                api_version=2,
            )
        )

    async def folder_retry_source_run(
        self, tenant_id: str, run_id: str, value: SourceControlInput
    ) -> SourceControlOutput:
        return TypeAdapter(SourceControlOutput).validate_python(
            await self._request(
                "POST",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "runs"
                + "/"
                + quote(str(run_id), safe="")
                + "/"
                + "retry",
                json=value.model_dump(mode="json", by_alias=True, exclude_unset=True),
                api_version=2,
            )
        )

    async def folder_review_source_mapping(
        self, tenant_id: str, value: FolderPolicyReviewInput
    ) -> FolderPolicyOperationOutput:
        return TypeAdapter(FolderPolicyOperationOutput).validate_python(
            await self._request(
                "POST",
                self._tenant(tenant_id) + "/content-sources" + "/" + "mapping-reviews",
                json=value.model_dump(mode="json", by_alias=True, exclude_unset=True),
                api_version=2,
            )
        )

    async def folder_source_review_items(
        self, tenant_id: str, review_id: str, *, limit: int = 25, cursor: str | None = None
    ) -> FolderReviewPage:
        return TypeAdapter(FolderReviewPage).validate_python(
            await self._request(
                "GET",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "mapping-reviews"
                + "/"
                + quote(str(review_id), safe="")
                + "/"
                + "items",
                params={"limit": limit, "cursor": cursor},
                api_version=2,
            )
        )

    async def folder_create_source_mapping(
        self, tenant_id: str, value: SourcePolicyApplyInput
    ) -> FolderPolicyOperationOutput:
        return TypeAdapter(FolderPolicyOperationOutput).validate_python(
            await self._request(
                "POST",
                self._tenant(tenant_id) + "/content-sources" + "/" + "mappings",
                json=value.model_dump(mode="json", by_alias=True, exclude_unset=True),
                api_version=2,
            )
        )

    async def folder_revise_source_mapping(
        self, tenant_id: str, mapping_id: str, value: VersionedExistingPolicyReviewInput
    ) -> FolderPolicyOperationOutput:
        return TypeAdapter(FolderPolicyOperationOutput).validate_python(
            await self._request(
                "POST",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "mappings"
                + "/"
                + quote(str(mapping_id), safe="")
                + "/"
                + "reviews",
                json=value.model_dump(mode="json", by_alias=True, exclude_unset=True),
                api_version=2,
            )
        )

    async def folder_apply_source_mapping(
        self, tenant_id: str, mapping_id: str, value: SourcePolicyApplyInput
    ) -> FolderPolicyOperationOutput:
        return TypeAdapter(FolderPolicyOperationOutput).validate_python(
            await self._request(
                "POST",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "mappings"
                + "/"
                + quote(str(mapping_id), safe="")
                + "/"
                + "apply",
                json=value.model_dump(mode="json", by_alias=True, exclude_unset=True),
                api_version=2,
            )
        )

    async def folder_sync_source_mapping(
        self, tenant_id: str, mapping_id: str, value: SourceControlInput
    ) -> SourceControlOutput:
        return TypeAdapter(SourceControlOutput).validate_python(
            await self._request(
                "POST",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "mappings"
                + "/"
                + quote(str(mapping_id), safe="")
                + "/"
                + "sync",
                json=value.model_dump(mode="json", by_alias=True, exclude_unset=True),
                api_version=2,
            )
        )

    async def folder_pause_source_mapping(
        self, tenant_id: str, mapping_id: str, value: SourceControlInput
    ) -> SourceControlOutput:
        return TypeAdapter(SourceControlOutput).validate_python(
            await self._request(
                "POST",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "mappings"
                + "/"
                + quote(str(mapping_id), safe="")
                + "/"
                + "pause",
                json=value.model_dump(mode="json", by_alias=True, exclude_unset=True),
                api_version=2,
            )
        )

    async def folder_resume_source_mapping(
        self, tenant_id: str, mapping_id: str, value: SourceControlInput
    ) -> SourceControlOutput:
        return TypeAdapter(SourceControlOutput).validate_python(
            await self._request(
                "POST",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "mappings"
                + "/"
                + quote(str(mapping_id), safe="")
                + "/"
                + "resume",
                json=value.model_dump(mode="json", by_alias=True, exclude_unset=True),
                api_version=2,
            )
        )

    async def folder_retire_source_mapping(
        self, tenant_id: str, mapping_id: str, value: SourceControlInput
    ) -> SourceControlOutput:
        return TypeAdapter(SourceControlOutput).validate_python(
            await self._request(
                "POST",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "mappings"
                + "/"
                + quote(str(mapping_id), safe="")
                + "/"
                + "retire",
                json=value.model_dump(mode="json", by_alias=True, exclude_unset=True),
                api_version=2,
            )
        )

    async def folder_begin_source_mapping_validation(
        self, tenant_id: str, value: VersionedMappingValidationInput
    ) -> SourceMappingValidationOutput:
        return SourceMappingValidationOutput.model_validate(
            await self._request(
                "POST",
                self._tenant(tenant_id) + "/content-sources" + "/" + "mapping-validations",
                json=value.model_dump(mode="json", by_alias=True, exclude_unset=True),
                api_version=2,
            )
        )

    async def folder_source_mapping_validation_receipt(
        self, tenant_id: str, operation_id: str
    ) -> SourceMappingValidationOutput:
        return SourceMappingValidationOutput.model_validate(
            await self._request(
                "GET",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "mapping-validations"
                + "/"
                + "operations"
                + "/"
                + quote(str(operation_id), safe=""),
                api_version=2,
            )
        )

    async def folder_source_mapping_validation(
        self, tenant_id: str, validation_id: str
    ) -> SourceMappingValidationOutput:
        return SourceMappingValidationOutput.model_validate(
            await self._request(
                "GET",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "mapping-validations"
                + "/"
                + quote(str(validation_id), safe=""),
                api_version=2,
            )
        )

    async def folder_advance_source_mapping_validation(
        self, tenant_id: str, validation_id: str, value: SourceMappingValidationContinueInput
    ) -> SourceMappingValidationOutput:
        return SourceMappingValidationOutput.model_validate(
            await self._request(
                "POST",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "mapping-validations"
                + "/"
                + quote(str(validation_id), safe="")
                + "/"
                + "continue",
                json=value.model_dump(mode="json", by_alias=True, exclude_unset=True),
                api_version=2,
            )
        )

    async def folder_source_mapping_validation_items(
        self, tenant_id: str, validation_id: str, *, cursor: str | None = None, limit: int = 25
    ) -> FolderValidationItemPage:
        return FolderValidationItemPage.model_validate(
            await self._request(
                "GET",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "mapping-validations"
                + "/"
                + quote(str(validation_id), safe="")
                + "/"
                + "items",
                params={"cursor": cursor, "limit": limit},
                api_version=2,
            )
        )

    async def folder_abandon_source_mapping_validation(
        self, tenant_id: str, validation_id: str, value: SourceMappingValidationAbandonInput
    ) -> SourceMappingValidationOutput:
        return SourceMappingValidationOutput.model_validate(
            await self._request(
                "POST",
                self._tenant(tenant_id)
                + "/content-sources"
                + "/"
                + "mapping-validations"
                + "/"
                + quote(str(validation_id), safe="")
                + "/"
                + "abandon",
                json=value.model_dump(mode="json", by_alias=True, exclude_unset=True),
                api_version=2,
            )
        )
