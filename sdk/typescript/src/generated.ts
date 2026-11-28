// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
// Generated from source-backed standalone SDK wire schemas.
import type {Json} from './types.js';

export interface AcceptedFolderMappingPolicy {
 "schema_version": 2;
 "source_kind": "folder";
 "connection_id": string;
 "drive_id": string;
 "root_id": string;
 "destination": BulkDestination;
 "recursive": boolean;
 "removal_policy": "retire" | "pause_for_review";
 "hierarchy"?: "preserve" | "flatten";
 "excluded_ids"?: Array<string>;
 "schedule"?: ManualSchedule | IntervalSchedule | CalendarSchedule;
 "replacement_resolutions"?: Array<ReplacementResolutionInput>;
 "processing_policy": AcceptedFolderProcessingPolicy;
}
export interface AcceptedFolderProcessingPolicy {
 "kind": "by_file_type";
 "routing_revision": string;
 "included_formats": Array<string>;
 "available_formats": Array<string>;
 "routes": Array<FileProcessingRoute>;
 "exports": Array<FileExportRoute>;
 "processor_revisions": Record<string,string>;
 "processing_revision": string;
}
export interface ActivityCoverage {
 "observed_since": string | null;
 "complete_window": boolean;
 "missing_observations"?: number | null;
 "reasons"?: Array<string>;
}
export interface ActivitySummary {
 "tenant_id": string;
 "audience": "personal" | "organization_administrators";
 "window": ActivityWindow;
 "coverage": ActivityCoverage;
 "knowledge": KnowledgeActivityCounts;
 "top_projects"?: Array<ProjectActivity>;
 "daily_activity"?: Array<DailyActivity>;
 "mcp": McpActivityCounts;
 "models": ModelActivityCounts;
}
export interface ActivityValue {
}
export interface ActivityWindow {
 "start_at": string;
 "end_at": string;
 "time_zone": string;
}
export interface AddKnowledge {
 "expected_revision": number;
 "action": "add";
 "mode": "document" | "dataset";
 "workspace_id": string;
 "project_id": string;
 "parent_id": string;
}
export interface BatchQueryAgentUsage {
 "agent": string;
 "model"?: string | null;
 "input_tokens"?: number;
 "output_tokens"?: number;
 "total_tokens"?: number;
 "cost_usd"?: number;
 "latency_ms"?: number;
 "calls"?: number;
}
export interface AnswerAudit {
 "run_id": string;
 "provenance_status": "recorded" | "not_recorded";
 "source_provenance_complete"?: boolean | null;
 "output_release"?: AnswerRelease | null;
 "product_context"?: ProductHelpContext | null;
 "knowledge_settings_snapshot"?: OrganizationKnowledgeSnapshot | null;
 "memory"?: MemoryReceipt | null;
 "generations"?: Array<GenerationReceipt>;
 "sources"?: Array<SourceReference>;
 "private_files"?: Array<PrivateFileReceipt>;
 "native_reads"?: Array<NativeReadReceipt>;
 "sql_attempts"?: Array<SqlAttemptReceipt>;
 "rlm_tools"?: Array<RlmToolReceipt> | null;
}
export interface AnswerRelease {
 "version"?: 1;
 "policy_version"?: "knowledge-only-v1" | "knowledge-only-v2";
 "run_id": string;
 "message_id": string;
 "tenant_id": string;
 "generation_id"?: string | null;
 "publication_sequence": number;
 "outcome": "grounded" | "refused" | "review_required" | "product_help";
 "text_sha256": string;
 "citations_sha256": string;
 "artifacts_sha256": string;
 "policy_sha256": string;
 "fact_ids"?: Array<string>;
 "result_pins"?: Array<ResultPin>;
 "source_refs"?: Array<SourceReference>;
 "created_at": string;
}
export interface AssetAvailability {
 "phase"?: "unknown" | "queued" | "processing" | "indexing" | "complete" | "failed" | "cancelled" | "reconciliation_required";
 "read"?: AvailabilityCapability;
 "search"?: AvailabilityCapability;
 "query"?: AvailabilityCapability;
 "revision"?: AvailabilityRevision;
 "latest_attempt"?: AvailabilityAttempt | null;
}
export interface AttachmentCapabilities {
 "storage": AttachmentObservation;
 "database": AttachmentObservation;
 "extraction": AttachmentObservation;
 "limits": AttachmentLimits;
 "formats": Array<AttachmentFormat>;
 "promotion": AttachmentPromotionRequirements;
}
export interface AttachmentFormat {
 "kind": "document" | "image" | "bundle";
 "media_type": string;
 "extensions": Array<string>;
 "extraction": AttachmentObservation;
}
export interface AttachmentHistorySummary {
 "id": string;
 "filename": string;
 "media_type": string;
 "kind": "document" | "image" | "bundle";
 "size_bytes": number;
 "sha256": string;
 "status": "storing" | "queued" | "extracting" | "ready" | "failed" | "cancelled" | "expired" | "deleted";
 "revision": number;
 "expires_at": string;
 "available": boolean;
}
export interface AttachmentLimits {
 "max_file_bytes": number;
 "max_image_bytes": number;
 "max_selected": number;
 "max_thread_files": number;
 "max_thread_bytes": number;
 "max_model_text_chars": number;
 "max_model_binary_bytes": number;
 "extraction_timeout_seconds": number;
 "ttl_seconds": number;
}
export interface AttachmentObservation {
 "available": boolean | null;
 "reason": string;
 "configured"?: boolean;
}
export interface AttachmentPage {
 "items": Array<AttachmentView>;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
}
export interface AttachmentProgress {
 "status": "storing" | "queued" | "running" | "succeeded" | "failed" | "cancelled";
 "percent": number;
 "attempts": number;
}
export type AttachmentPromotionInput = AddKnowledge | ReplaceDocument | ReplaceTable;
export interface AttachmentPromotionRequirements {
 "ready_attachment"?: boolean;
 "ingest_write"?: boolean;
 "catalog_write"?: boolean;
 "document_sha256"?: boolean;
 "document_chunk_invalidation_acknowledgement"?: boolean;
 "table_snapshot_id"?: boolean;
}
export interface AttachmentPromotionView {
 "promotion_id": string;
 "attachment_id": string;
 "action": "add" | "replace_document" | "replace_table";
 "source"?: PromotedCatalogEntry | null;
 "assets"?: Array<PromotedCatalogEntry>;
 "asset"?: PromotedCatalogEntry | null;
 "table"?: PromotedCatalogEntry | null;
 "version"?: PromotedCatalogEntry | null;
 "effects"?: Record<string,Json>;
}
export interface AttachmentRevision {
 "expected_revision": number;
}
export interface AttachmentView {
 "id": string;
 "tenant_id": string;
 "thread_id": string;
 "filename": string;
 "media_type": string;
 "kind": "document" | "image" | "bundle";
 "size_bytes": number;
 "sha256": string;
 "status": "storing" | "queued" | "extracting" | "ready" | "failed" | "cancelled" | "expired" | "deleted";
 "revision": number;
 "created_at": string;
 "expires_at": string;
 "page_count"?: number | null;
 "chunk_count": number;
 "progress": AttachmentProgress;
 "error_code"?: string | null;
 "error"?: string | null;
 "warnings"?: Array<string>;
}
export interface AuditValue {
}
export interface AuthorSummary {
 "subject": string;
 "display_name": string;
 "avatar_data_url"?: string | null;
 "avatar_version"?: string | null;
}
export interface AuthorizedApplication {
 "id": string;
 "client_id": string;
 "name": string;
 "resource": string;
 "tenant_id": string;
 "tenant_name": string;
 "workspace_id": string;
 "workspace_name": string;
 "scopes": Array<string>;
 "status": "active" | "expired" | "revoked";
 "connected_at": string;
 "expires_at": string;
 "last_used_at": string | null;
 "revoked_at": string | null;
}
export interface AvailabilityAttempt {
 "id": string;
 "operation": string;
 "state": "unknown" | "queued" | "processing" | "indexing" | "complete" | "failed" | "cancelled" | "reconciliation_required";
}
export interface AvailabilityCapability {
 "state"?: "ready" | "pending" | "unavailable" | "unknown" | "not_applicable";
 "reason"?: string;
}
export interface AvailabilityRequest {
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
 "asset_ids": Array<string>;
 "workspace_id"?: string | null;
}
export interface AvailabilityResponse {
 "observed_at": string;
 "items": Record<string,AssetAvailability>;
}
export interface AvailabilityRevision {
 "source_version_id"?: string | null;
 "extraction_id"?: string | null;
 "snapshot_id"?: string | null;
 "active_index_id"?: string | null;
}
export interface BatchQueryOutcome {
 "query_id": string;
 "execution_status": "OK" | "REFINED_OK" | "FAILED" | "REJECTED_BY_FIREWALL" | null;
 "sql"?: string | null;
 "preview"?: Array<Record<string,Json>> | null;
 "row_count"?: number | null;
 "elapsed_ms"?: number | null;
 "truncated"?: boolean;
 "chart_hint"?: "line" | "bar" | "table" | "pie" | "none" | null;
 "explanation"?: string | null;
 "clarification"?: BatchQueryClarificationFrame | null;
 "grounded_summary"?: Record<string,Json> | null;
 "usage"?: BatchQueryUsageSummary | null;
 "snapshot_pins"?: Record<string,string>;
 "knowledge_settings_snapshot": OrganizationKnowledgeSnapshot;
}
export interface BrandingInputValues {
 "product_name"?: string;
 "assistant_name"?: string;
 "logo_light"?: string | null;
 "logo_dark"?: string | null;
 "symbol"?: string | null;
 "favicon"?: string | null;
 "palette"?: BrandingPalettes;
 "font_family"?: "Manrope" | "Inter";
}
export interface BrandingPalette {
 "surface": string;
 "canvas": string;
 "text": string;
 "muted": string;
 "line": string;
 "action": string;
 "action_text": string;
 "accent": string;
}
export interface BrandingPalettes {
 "light"?: BrandingPalette;
 "dark"?: BrandingPalette;
}
export interface BrandingResetInput {
 "expected_revision": number;
}
export interface BrandingValues {
 "product_name"?: string;
 "assistant_name"?: string;
 "logo_light"?: string | null;
 "logo_dark"?: string | null;
 "symbol"?: string | null;
 "favicon"?: string | null;
 "palette"?: BrandingPalettes;
 "font_family"?: "Manrope" | "Inter";
}
export interface BulkAction {
 "expected_revision": number;
}
export interface BulkDestination {
 "workspace_id": string;
 "project_id": string;
 "parent_id": string;
}
export interface BulkRecoveryAction {
 "expected_revision": number;
 "operation": "retry_processing" | "finalize_publication" | "acknowledge_commit";
}
export interface CalendarSchedule {
 "kind": "calendar";
 "timezone": string;
 "time": string;
 "weekdays"?: Array<number>;
}
export interface CatalogBrowseInput {
 "parent_id"?: string | null;
 "workspace_id"?: string | null;
 "project_id"?: string | null;
 "kind"?: string | null;
 "include_archived"?: boolean;
 "view"?: "raw" | "library";
 "q"?: string;
 "status"?: string | null;
 "format"?: string | null;
 "tag"?: string | null;
 "page_size"?: number;
 "sort"?: "name" | "kind" | "created_at" | "updated_at";
 "order"?: "asc" | "desc";
 "cursor"?: string | null;
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
}
export interface CatalogBrowseOutput {
 "items": Array<BrowseCatalogEntry>;
 "actors": Record<string,AuthorSummary>;
 "next_cursor": string | null;
 "summaries"?: Record<string,BrowseCatalogSummary>;
 "total"?: null;
 "total_is_exact"?: false;
}
export interface BrowseCatalogEntry {
 "created_by"?: string | null;
 "updated_by"?: string | null;
 "id": string;
 "tenant_id": string;
 "kind": string;
 "name": string;
 "parent_id"?: string | null;
 "workspace_id"?: string | null;
 "project_id"?: string | null;
 "description"?: string;
 "status": string;
 "system_managed"?: boolean;
 "metadata"?: Record<string,Json>;
 "created_at": string;
 "updated_at"?: string | null;
}
export interface CatalogProposal {
 "id": string;
 "run_id": string;
 "kind"?: "catalog";
 "status": "pending" | "applied" | "cancelled";
 "revision": number;
 "asset_id": string;
 "before": CatalogProposalBefore;
 "changes": CatalogProposalPatch;
 "expected_catalog_digest": string;
 "created_at": string;
 "applied_at"?: string | null;
 "cancelled_at"?: string | null;
}
export interface CatalogProposalBefore {
 "name": string;
 "description": string;
}
export interface CatalogProposalPatch {
 "name"?: string | null;
 "description"?: string | null;
}
export interface BrowseCatalogSummary {
 "child_count"?: number | null;
 "document_count"?: number | null;
 "dataset_count"?: number | null;
 "table_count"?: number | null;
 "row_count"?: number | null;
 "column_count"?: number | null;
 "page_count"?: number | null;
 "size_bytes"?: number | null;
 "format"?: string | null;
 "language"?: string | null;
 "tags"?: Array<string>;
}
export interface BatchQueryClarificationFrame {
 "questions": Array<string>;
 "reasons"?: Array<string>;
}
export interface CommittedKnowledge {
 "status"?: "committed";
 "receipt": KnowledgeCommitReceipt;
}
export interface ConversationExportInput {
 "thread_id": string;
 "message_ids": Array<string>;
 "kind": "conversation";
 "format": "markdown" | "json";
 "include_evidence"?: boolean;
}
export interface ConversationIdentity {
 "product_name": string;
 "assistant_name": string;
 "branding_revision": number;
 "branding_origin": "deployment" | "organization";
 "branding_sha256": string;
}
export interface ConversationMessage {
 "id": string;
 "role": "user" | "assistant";
 "text": string;
 "status": "completed" | "failed" | "cancelled";
 "revision": string;
 "private_derived"?: boolean;
 "source_ids"?: Array<string>;
 "result_ids"?: Array<string>;
 "created_at"?: string | null;
 "presentation"?: EvidencePresentation | null;
}
export interface ConversationOrigin {
 "kind": "conversation";
 "thread_id": string;
 "message_ids": Array<string>;
}
export interface ConversationSnapshot {
 "thread_id": string;
 "tenant_id": string;
 "owner_subject": string;
 "title": string;
 "revision": string;
 "messages": Array<ConversationMessage>;
 "sources"?: Array<SourceReference>;
 "source_manifest_complete"?: boolean;
 "originating_token_ids"?: Array<string>;
 "identity"?: ConversationIdentity | null;
}
export interface CoordinateCellPosition {
 "row": number;
 "column": number;
}
export interface CoordinateCellRequest {
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
 "snapshot_id": string;
 "cells": Array<CoordinateCellPosition>;
}
export interface CoordinateColumnBinding {
 "output_position": number;
 "source_field_index": number | null;
 "source_path": Array<string | number>;
 "source_type": string | null;
 "header_cells": Array<CoordinateHeaderCell>;
}
export interface CoordinateDependency {
 "name": string;
 "version": string | null;
}
export interface CoordinateHeaderCell {
 "row": number;
 "column": number;
}
export interface CoordinatePage {
 "manifest": TableCoordinateManifest;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
 "has_next": boolean;
 "has_previous": boolean;
}
export interface CoordinateParserDecision {
 "name": string;
 "value": string | number | number | boolean | null;
}
export interface CoordinateRowRange {
 "output_start": number;
 "count": number;
 "source_start": number;
 "source_stride": number;
}
export interface CoordinateSourceCell {
 "output_row": number;
 "output_column": number;
 "source_row": number | null;
 "source_column": number | null;
 "source_path": Array<string | number>;
 "header_cells": Array<CoordinateHeaderCell>;
 "source_type": string | null;
}
export interface CorporatePresentationSummary {
 "name_source"?: "organization" | "personal";
 "avatar_source"?: "organization" | "personal";
 "provider_id"?: string | null;
 "provider_name"?: string | null;
 "status"?: "not_configured" | "not_bound" | "queued" | "running" | "current" | "stale" | "unavailable" | "conflict";
 "last_synced_at"?: string | null;
 "corporate_department"?: string | null;
}
export interface CorporateProfileFieldCapability {
 "field": "display_name" | "avatar" | "job_title" | "department" | "manager";
 "source": "directory" | "verified_claims" | "local" | "personal";
 "supported": boolean;
 "required_permissions"?: Array<string>;
 "code"?: string | null;
}
export interface CorporateProfileFieldObservation {
 "field": "display_name" | "avatar" | "job_title" | "department" | "manager";
 "source": "directory" | "verified_claims" | "local" | "personal";
 "status": "not_observed" | "current" | "empty" | "unavailable" | "unsupported" | "stale";
 "observed_at"?: string | null;
 "code"?: string | null;
}
export interface CorporateProfileRefresh {
 "tenant_id": string;
 "profile_id"?: string | null;
 "status": "not_configured" | "not_bound" | "queued" | "running" | "current" | "stale" | "unavailable" | "conflict";
 "snapshot_revision"?: number;
 "last_synced_at"?: string | null;
 "last_attempt_at"?: string | null;
}
export type CorporateProfileRefreshInput = Record<string,never>;
export interface CorporateProfileSyncPolicy {
 "interval_seconds"?: number;
 "allow_personal_overrides"?: boolean;
 "name_source"?: "directory" | "personal";
 "avatar_source"?: "directory" | "personal";
 "job_title_source"?: "directory" | "verified_claims" | "local";
 "unit_source"?: "directory" | "verified_claims" | "local";
 "manager_source"?: "directory" | "verified_claims" | "local";
 "google_department"?: "department" | "org_unit_path";
 "keycloak_attributes"?: KeycloakProfileAttributes;
}
export interface DailyActivity {
 "local_date": string;
 "knowledge": KnowledgeActivityCounts;
 "mcp_tool_calls": ObservedCount;
}
export interface DatasetFileAppendResult {
 "dataset_id": string;
 "file_version_id": string;
 "filename": string;
 "sha256": string;
 "byte_size": number;
 "table_ids": Array<string>;
 "status": "ready";
}
export interface DeliveryInspectionInput {
 "expected_generation": number;
}
export interface DeliveryObservationPage {
 "items": Array<DeliveryOperationObservation>;
 "has_more": boolean;
}
export interface DeliveryOperationObservation {
 "id": string;
 "delivery_id": string;
 "source"?: "operation_lookup";
 "operation_state": "checking" | "pending" | "accepted" | "rejected" | "unknown" | "unavailable";
 "recipient_state"?: "not_observed";
 "checked_at"?: string | null;
 "reason_code"?: string | null;
}
export interface DeliveryRecoveryOptions {
 "delivery_id": string;
 "generation": number;
 "submission_status": "queued" | "sending" | "sent" | "delivered" | "deferred" | "failed" | "suppressed" | "cancelled" | "unknown";
 "attempt_count": number;
 "can_inspect": boolean;
 "inspection_reason"?: string | null;
 "provider_binding_state": "verified" | "operator_verification_required" | "unavailable";
 "can_recover_welcome": boolean;
 "recovery_reason"?: string | null;
 "contact_id"?: string | null;
 "contact_revision"?: number | null;
 "possible_original_late_arrival"?: true;
}
export interface DocumentChunksReadInput {
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
 "offset"?: number;
 "limit"?: number;
 "page"?: number | null;
 "section"?: string | null;
 "q"?: string | null;
}
export interface DocumentEvidence {
 "kind"?: "document_passage";
 "source": SourceReference;
 "basis"?: "direct" | "remembered_context";
}
export interface DocumentExtraction {
 "document_id": string;
 "catalog_source_id": string;
 "native_source_id": string;
 "source_version_id": string;
 "extraction_id": string;
 "purpose": string;
 "coverage": string;
 "normalized_sha256": string;
 "created_at": string;
 "predecessor_extraction_id"?: string | null;
}
export interface DocumentExtractionPage {
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
 "has_next": boolean;
 "has_previous": boolean;
 "items": Array<DocumentExtraction>;
}
export interface DocumentHistoryIdentity {
 "document_id": string;
 "catalog_source_id": string;
 "native_source_id": string;
}
export interface DocumentHistoryPagination {
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
 "has_next": boolean;
 "has_previous": boolean;
}
export interface DocumentKnowledgeBounds {
 "retrieval_top_k": KnowledgeIntegerBounds;
 "retrieval_per_query_k": KnowledgeIntegerBounds;
 "retrieval_rrf_k": KnowledgeIntegerBounds;
 "query_expansion_n": KnowledgeIntegerBounds;
 "answer_top_k": KnowledgeIntegerBounds;
 "rlm_max_iters": KnowledgeIntegerBounds;
 "rlm_sub_budget": KnowledgeIntegerBounds;
 "rlm_max_depth": KnowledgeIntegerBounds;
 "rlm_self_consistency": KnowledgeIntegerBounds;
}
export interface DocumentKnowledgeCapabilities {
 "answer_modes": Array<"rag" | "rlm">;
 "rlm_curated_knowledge_supported": boolean;
 "rlm_curated_knowledge_reason": "KNOWLEDGE_RLM_UNQUALIFIED" | null;
 "rlm_model_role": "documents.rlm";
 "rlm_recorded_views_required": true;
 "rlm_recorded_views_reason": "RLM_DOCUMENT_VIEWS_REQUIRED";
 "bounds": DocumentKnowledgeBounds;
}
export interface DocumentKnowledgeSettings {
 "answer_mode": "rag" | "rlm";
 "retrieval_top_k": number;
 "retrieval_per_query_k": number;
 "retrieval_rrf_k": number;
 "query_expansion_enabled": boolean;
 "query_expansion_n": number;
 "answer_top_k": number;
 "rlm_max_iters": number;
 "rlm_sub_budget": number;
 "rlm_max_depth": number;
 "rlm_self_consistency": number;
 "rlm_extended_reasoning": boolean;
}
export interface DocumentPartContent {
 "document_id": string;
 "catalog_source_id": string;
 "native_source_id": string;
 "source_version_id": string;
 "extraction_id": string;
 "source_part_id": string;
 "kind": "chunk" | "page";
 "sha256": string;
 "text": string;
 "recorded_page"?: number | null;
 "page_basis": "recorded_loader";
 "raw_sha256": string;
 "normalized_sha256": string;
 "input_sha256": string;
}
export interface DocumentPartPage {
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
 "has_next": boolean;
 "has_previous": boolean;
 "items": Array<DocumentPartSummary>;
}
export interface DocumentPartSummary {
 "document_id": string;
 "catalog_source_id": string;
 "native_source_id": string;
 "source_version_id": string;
 "extraction_id": string;
 "source_part_id": string;
 "kind": "artifact" | "section" | "chunk" | "page";
 "ordinal": number;
 "sha256": string;
 "recorded_page"?: number | null;
 "page_basis"?: "recorded_loader" | null;
 "char_start"?: number | null;
 "char_end"?: number | null;
 "offset_basis"?: string | null;
 "created_at": string;
}
export interface DocumentPartsReadInput {
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
 "page"?: number;
 "page_size"?: number;
 "kind"?: "artifact" | "section" | "chunk" | "page" | null;
}
export interface DocumentVersion {
 "document_id": string;
 "catalog_source_id": string;
 "native_source_id": string;
 "source_version_id": string;
 "filename"?: string | null;
 "media_type"?: string | null;
 "sha256": string;
 "byte_size": number;
 "actor"?: string | null;
 "created_at": string;
 "predecessor_source_version_id"?: string | null;
}
export interface DocumentVersionPage {
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
 "has_next": boolean;
 "has_previous": boolean;
 "items": Array<DocumentVersion>;
}
export interface EntraCredential {
 "kind": "entra";
 "secret": string;
 "directory_secret"?: string | null;
}
export interface EntraSettings {
 "kind": "entra";
 "tenant_id": string;
 "client_id": string;
 "directory_client_id"?: string | null;
 "membership_mode"?: "direct" | "transitive";
 "identity_mode"?: "brokered" | "direct";
}
export interface EvidenceManifest {
 "revision": string;
 "sources"?: Array<SourceReference>;
 "complete"?: boolean;
 "omissions"?: Array<string>;
}
export interface EvidencePresentation {
 "locale"?: string;
 "time_zone"?: string;
 "response_language"?: string;
}
export interface Export {
 "id": string;
 "kind": "conversation" | "query_result";
 "format": "markdown" | "json" | "parquet" | "csv" | "jsonl";
 "title": string;
 "status": "ready" | "cancelled" | "expired";
 "revision": string;
 "completeness": "selected_messages" | "bounded" | "unknown";
 "row_count"?: number | null;
 "truncated"?: boolean | null;
 "created_at": string;
 "expires_at": string;
}
export interface ExportBrowseInput {
 "q"?: string;
 "status"?: "all" | "ready" | "cancelled" | "expired";
 "page_size"?: number;
 "cursor"?: string | null;
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
}
export interface ExportBrowsePage {
 "items": Array<Export>;
 "next_cursor"?: string | null;
 "total"?: null;
 "total_is_exact"?: false;
}
export interface ExportCreate {
 "review_id": string;
 "expected_revision": string;
}
export interface ExportPage {
 "items": Array<Export>;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
}
export interface ExportReview {
 "id": string;
 "revision": string;
 "kind": "conversation" | "query_result";
 "format": "markdown" | "json" | "parquet" | "csv" | "jsonl";
 "title": string;
 "message_count": number;
 "source_count": number;
 "row_count"?: number | null;
 "row_cap"?: number | null;
 "truncated"?: boolean | null;
 "completeness": "selected_messages" | "bounded" | "unknown";
 "messages"?: Array<ConversationMessage>;
 "sources"?: Array<SourceReference>;
 "source_manifest_complete"?: boolean;
 "result"?: StoredResult | null;
 "omissions"?: Array<string>;
 "expires_at": string;
 "identity"?: ConversationIdentity | null;
}
export type ExportReviewRequest = ConversationExportInput | QueryResultExportInput;
export interface ExternalFileCatalogEntry {
 "id": string;
 "tenant_id": string;
 "kind": string;
 "name": string;
 "parent_id": string | null;
 "workspace_id": string;
 "project_id": string | null;
 "description": string;
 "status": string;
 "created_by": string;
 "updated_by": string;
 "metadata": Record<string,Json>;
 "created_at": string;
 "updated_at": string;
}
export interface ExternalFileChunkInput {
 "index": number;
 "data_base64": string;
 "sha256": string;
}
export interface ExternalFileCleanupInput {
 "review_ids": Array<string>;
 "max_objects"?: number;
}
export interface ExternalFileCleanupResult {
 "reviews": Array<ExternalFileCleanupReview>;
}
export interface ExternalFileCleanupReview {
 "id": string;
 "status": "purging" | "purged";
 "processed_objects": number;
 "total_objects": number;
}
export interface ExternalFileReceipt {
 "source": ExternalFileCatalogEntry;
 "assets": Array<ExternalFileCatalogEntry>;
}
export interface ExternalFileReviewInput {
 "filename": string;
 "content_type"?: string | null;
 "mode": "document" | "dataset";
 "destination_id": string;
 "size_bytes": number;
 "sha256": string;
}
export interface ExternalFileReviewView {
 "id": string;
 "tenant_id": string;
 "revision": number;
 "authorization_digest": string;
 "status": "uploading" | "preview" | "ingesting" | "committed" | "cancelled" | "unresolved";
 "filename": string;
 "content_type": string | null;
 "mode": "document" | "dataset";
 "size_bytes": number;
 "sha256": string;
 "destination": KnowledgeDestination;
 "received_chunks": number;
 "total_chunks": number;
 "expires_at": string;
 "submitted_by": string;
 "credential_id": string;
 "application_id": string | null;
 "origin"?: "external_proposal";
 "authority"?: "unverified";
 "provider"?: null;
 "model"?: null;
 "source_id"?: string | null;
 "intake_status"?: string | null;
 "receipt"?: ExternalFileReceipt | null;
}
export interface ExternalProposalEvidence {
 "kind"?: "external_proposal";
 "text": string;
 "sha256": string;
 "submitted_by": string;
 "credential_id": string;
 "application_id"?: string | null;
 "source_receipt_ids"?: Array<string>;
 "recorded_at": string;
 "authority"?: "unverified";
 "provider"?: null;
 "model"?: null;
}
export interface ExternalProposalOrigin {
 "kind": "external_proposal";
 "source_receipt_ids"?: Array<string>;
}
export interface ExternalReviewDecision {
 "expected_revision": number;
 "authorization_digest": string;
 "nonce": string;
}
export interface ExternalReviewInput {
 "action": "create_draft" | "create_published" | "update_draft" | "update_published" | "publish_draft";
 "destination_id": string;
 "target_item_id"?: string | null;
 "expected_version"?: number | null;
 "content": KnowledgeContent;
 "source_receipt_ids"?: Array<string>;
}
export interface ExternalReviewView {
 "id": string;
 "review": KnowledgeIntent;
 "status": "preview" | "committing" | "committed" | "cancelled" | "stale" | "unresolved";
 "expires_at": string;
}
export interface FileBatchCapabilities {
 "configured": boolean;
 "modes": Array<"document" | "dataset">;
 "formats"?: Array<UploadFormat>;
 "processing_policy"?: "extract_only_v1";
 "staging_backend"?: "private_local_posix" | "private_azure_blob" | "private_gcs_object";
 "staging_topology"?: "single_host_shared_durable_posix" | "shared_private_object_store";
 "writer_fence"?: "primary_database_generation_lease";
 "worker"?: "external_native_worker";
 "automatic_unknown_replay"?: false;
 "synchronous_max_file_bytes"?: number;
 "large_file_transport"?: "queued_file_spool";
 "quota_semantics"?: "lifetime_admission_bytes";
 "max_files": number;
 "max_file_bytes": number;
 "max_batch_bytes": number;
 "max_active_batches_per_subject": number;
}
export interface FileBatchCreate {
 "destination": BulkDestination;
 "processing_policy"?: "extract_only_v1";
 "items": Array<FileManifestItem>;
}
export interface FileBatchItemView {
 "id": string;
 "client_item_id": string;
 "filename": string;
 "mode": "document" | "dataset";
 "size_bytes": number;
 "sha256": string;
 "status": "awaiting_upload" | "staged" | "queued" | "running" | "succeeded" | "failed" | "cancelled" | "reconciling";
 "source_id": string;
 "asset_id": string;
 "job_id": string | null;
 "file_version_id"?: string | null;
 "table_ids"?: Array<string>;
 "source_version_id"?: string | null;
 "extraction_id"?: string | null;
 "error_code"?: string | null;
}
export interface FileBatchPage {
 "items": Array<FileBatchView>;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
}
export interface FileBatchView {
 "id": string;
 "tenant_id": string;
 "destination": BulkDestination;
 "status": "expired" | "staging" | "queued" | "running" | "succeeded" | "partial" | "failed" | "cancelled" | "reconciling";
 "revision": number;
 "total_items": number;
 "total_bytes": number;
 "counts": Record<string,number>;
 "cancellation_requested": boolean;
 "created_at": string;
 "expires_at": string;
}
export interface FileExportRoute {
 "source_mime": string;
 "export_mime": string;
 "format": string;
 "mode": "document" | "dataset";
}
export interface FileItemPage {
 "items": Array<FileBatchItemView>;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
}
export interface FileManifestItem {
 "client_item_id": string;
 "filename": string;
 "mode": "document" | "dataset";
 "size_bytes": number;
 "sha256": string;
}
export interface FileProcessingRoute {
 "format": string;
 "mode": "document" | "dataset";
 "processor_revision": string;
}
export interface FileRecoveryView {
 "batch_id": string;
 "item_id": string;
 "batch_revision": number;
 "native_state": "absent" | "admitted" | "failed" | "prepared" | "committed" | "unknown" | "not_checked";
 "operation": "retry_processing" | "finalize_publication" | "acknowledge_commit" | null;
 "reason_code"?: string | null;
 "attempts": number;
 "max_attempts": number;
 "checked_at": string | null;
 "job_status": "queued" | "running" | "succeeded" | "failed" | "cancelled" | "unknown";
 "original_receipt_state": "verified" | "unavailable" | "not_checked";
}
export interface FolderCapabilitiesOutput {
 "accounts_available": boolean;
 "inbound_only"?: true;
 "synchronization_available": boolean;
 "providers": Array<SourceProviderCapability>;
 "modes": Array<"document" | "dataset">;
 "formats": Array<SourceFormatCapability>;
 "schedule": SourceScheduleCapability;
 "validation_limits": SourceValidationLimits;
 "processing"?: Array<SourceProcessingPresentation> | null;
 "processing_unavailable_reason"?: "not_configured" | "unavailable" | null;
 "folder_processing"?: FolderProcessingCapabilities | null;
 "folder_creation_available"?: boolean;
}
export interface FolderExistingPolicyReviewInput {
 "operation_id": string;
 "schema_version": 2;
 "source_kind": "folder";
 "connection_id": string;
 "drive_id": string;
 "root_id": string;
 "destination": BulkDestination;
 "recursive": boolean;
 "removal_policy": "retire" | "pause_for_review";
 "hierarchy"?: "preserve" | "flatten";
 "excluded_ids"?: Array<string>;
 "schedule"?: ManualSchedule | IntervalSchedule | CalendarSchedule;
 "replacement_resolutions"?: Array<ReplacementResolutionInput>;
 "processing_policy": FolderProcessingPolicyInput;
 "validation_id"?: string | null;
 "expected_revision": number;
}
export interface FolderFilePublication {
 "remote_version": string;
 "published_at": string;
 "searchable": boolean;
}
export interface FolderMappingOutput {
 "schema_version": 2;
 "id": string;
 "revision": number;
 "policy_revision": number | null;
 "latest_review_revision": number;
 "control_revision": number | null;
 "connection_id": string;
 "policy": AcceptedFolderMappingPolicy;
 "presentation": SourceMappingPresentation;
 "status": "reviewed" | "active" | "paused" | "reconnect_required" | "retired";
 "next_run_at": string | null;
 "can_pause": boolean;
 "can_resume": boolean;
 "can_retire": boolean;
 "can_sync": boolean;
 "operational"?: SourceMappingOperational | null;
 "operational_unavailable_reason"?: "access_denied" | "reconnect_required" | "unavailable" | null;
}
export interface FolderMappingPage {
 "items": Array<FolderMappingSummary | LegacyMappingSummary>;
 "next_cursor": string | null;
}
export interface FolderMappingReviewInput {
 "schema_version": 2;
 "source_kind": "folder";
 "connection_id": string;
 "drive_id": string;
 "root_id": string;
 "destination": BulkDestination;
 "recursive": boolean;
 "removal_policy": "retire" | "pause_for_review";
 "hierarchy"?: "preserve" | "flatten";
 "excluded_ids"?: Array<string>;
 "schedule"?: ManualSchedule | IntervalSchedule | CalendarSchedule;
 "replacement_resolutions"?: Array<ReplacementResolutionInput>;
 "processing_policy": FolderProcessingPolicyInput;
}
export interface FolderMappingSelection {
 "schema_version": 2;
 "source_kind": "folder";
 "connection_id": string;
 "drive_id": string;
 "root_id": string;
 "destination": BulkDestination;
 "recursive": boolean;
 "removal_policy": "retire" | "pause_for_review";
 "hierarchy"?: "preserve" | "flatten";
 "excluded_ids"?: Array<string>;
 "schedule"?: ManualSchedule | IntervalSchedule | CalendarSchedule;
 "replacement_resolutions"?: Array<ReplacementResolutionInput>;
}
export interface FolderMappingSummary {
 "id": string;
 "status": "reviewed" | "active" | "paused" | "reconnect_required" | "retired";
 "connection_id": string;
 "policy_revision": number | null;
 "latest_review_revision": number;
 "control_revision": number | null;
 "next_run_at": string | null;
 "presentation": SourceMappingPresentation;
 "operational"?: SourceMappingOperational | null;
 "operational_unavailable_reason"?: "access_denied" | "reconnect_required" | "unavailable" | null;
 "schema_version": 2;
 "policy": AcceptedFolderMappingPolicy;
}
export interface FolderMappingValidationInput {
 "schema_version": 2;
 "source_kind": "folder";
 "connection_id": string;
 "drive_id": string;
 "root_id": string;
 "destination": BulkDestination;
 "recursive": boolean;
 "removal_policy": "retire" | "pause_for_review";
 "hierarchy"?: "preserve" | "flatten";
 "excluded_ids"?: Array<string>;
 "schedule"?: ManualSchedule | IntervalSchedule | CalendarSchedule;
 "replacement_resolutions"?: Array<ReplacementResolutionInput>;
 "processing_policy": FolderProcessingPolicyInput;
 "operation_id": string;
 "mapping_id"?: string | null;
 "expected_revision"?: number | null;
}
export type FolderOperationReceipt = FolderPolicyReceipt | SourceControlReceipt;
export interface FolderPolicyOperationOutput {
 "schema"?: "koinon.source-policy-operation.v2";
 "receipt_id": string;
 "operation_id": string;
 "action": "review" | "apply";
 "mapping_id": string;
 "policy_id": string;
 "expected_policy_revision": number | null;
 "result_policy_revision": number;
 "review_digest": string;
 "review_expires_at": string;
 "disposition": "reviewed" | "accepted";
}
export interface FolderPolicyReceipt {
 "kind"?: "policy";
 "receipt": FolderPolicyOperationOutput;
}
export interface FolderPolicyReviewInput {
 "operation_id": string;
 "schema_version": 2;
 "source_kind": "folder";
 "connection_id": string;
 "drive_id": string;
 "root_id": string;
 "destination": BulkDestination;
 "recursive": boolean;
 "removal_policy": "retire" | "pause_for_review";
 "hierarchy"?: "preserve" | "flatten";
 "excluded_ids"?: Array<string>;
 "schedule"?: ManualSchedule | IntervalSchedule | CalendarSchedule;
 "replacement_resolutions"?: Array<ReplacementResolutionInput>;
 "processing_policy": FolderProcessingPolicyInput;
 "validation_id"?: string | null;
}
export interface FolderPreviewItem {
 "item_id": string;
 "name": string;
 "kind": string;
 "version": string | null;
 "filename": string;
 "export_mime": string | null;
 "reason": string | null;
 "ancestry": Array<string>;
 "relative_path": Array<string>;
 "destination_relative_path": Array<string>;
 "collision": "none" | "source_name" | "destination_name" | "local_edit";
 "size_bytes": number | null;
 "action": "create" | "replace" | "move" | "skip";
 "resolved_mode"?: "document" | "dataset" | null;
 "resolved_format"?: string | null;
 "processing_revision"?: string | null;
}
export interface FolderProcessingCapabilities {
 "routing_revision": string;
 "routes": Array<FileProcessingRoute>;
 "processing": Array<SourceProcessingPresentation>;
 "exports": Array<FileExportRoute>;
}
export interface FolderProcessingPolicyInput {
 "kind": "by_file_type";
 "routing_revision": string;
 "included_formats": Array<string>;
}
export interface FolderReviewPage {
 "review_id": string;
 "normalized_policy": AcceptedFolderMappingPolicy | MappingReviewInput;
 "next_occurrence_at": string | null;
 "validation_id"?: string | null;
 "root_kind"?: "file" | "folder";
 "policy_revision": number;
 "review_digest": string;
 "expires_at": string;
 "items": Array<FolderPreviewItem>;
 "next_cursor": string | null;
 "enumeration_complete": boolean;
 "total": number | null;
 "observed_count": number | null;
 "known_bytes": number | null;
 "unknown_size_count": number | null;
 "can_apply": boolean;
 "destination": SourceDestinationPresentation;
 "processing"?: Array<SourceProcessingPresentation> | null;
 "processing_unavailable_reason"?: "not_configured" | "unavailable" | null;
 "missing_processing_roles"?: Array<"documents.embedding" | "structured.embedding">;
 "source_root"?: SourceReviewRootPresentation | null;
}
export interface FolderRunItem {
 "id": string;
 "object_id": string;
 "generation": number;
 "remote_version": string | null;
 "kind": "file" | "folder" | "deleted" | "unknown";
 "name": string;
 "relative_path": Array<string>;
 "status": "observed" | "downloading" | "processing" | "synchronized" | "searchable" | "skipped" | "conflict" | "retired" | "failed" | "indeterminate";
 "error_code": string | null;
 "source_id": string | null;
 "asset_id": string | null;
 "attempt_id": string | null;
 "updated_at": string;
 "last_publication"?: FolderFilePublication | null;
 "resolved_mode"?: "document" | "dataset" | null;
 "resolved_format"?: string | null;
 "processing_revision"?: string | null;
 "export_mime"?: string | null;
}
export interface FolderRunItemPage {
 "items": Array<FolderRunItem>;
 "next_cursor": string | null;
}
export interface FolderUpgradeItem {
 "state": "pending" | "checking" | "retrying" | "verified" | "stopped" | "access_required" | "needs_review" | "expired" | "canceled";
 "object_id": string | null;
}
export interface FolderUpgradeItemsOutput {
 "items": Array<FolderUpgradeItem>;
 "next_cursor": string | null;
}
export interface FolderUpgradeOutput {
 "operation_id": string;
 "state": "enumerating" | "verifying" | "ready" | "applied" | "needs_review" | "access_required" | "canceled" | "expired";
 "total": number;
 "verified": number;
 "failed": number;
 "sealed": boolean;
 "updated_at": string;
 "expires_at": string;
 "issue"?: string | null;
 "object_id"?: string | null;
 "retry_after"?: number | null;
}
export interface FolderValidationItem {
 "item_id": string;
 "name": string;
 "kind": "file" | "folder" | "shortcut";
 "version": string | null;
 "filename": string;
 "export_mime": string | null;
 "reason": string | null;
 "relative_path": Array<string>;
 "destination_relative_path": Array<string>;
 "size_bytes": number | null;
 "collision": "none" | "source_name" | "destination_name" | "local_edit";
 "action": "create" | "replace" | "move" | "skip";
 "resolved_mode"?: "document" | "dataset" | null;
 "resolved_format"?: string | null;
 "processing_revision"?: string | null;
}
export interface FolderValidationItemPage {
 "validation_id": string;
 "revision": number;
 "items": Array<FolderValidationItem>;
 "visible_count": number;
 "next_cursor": string | null;
 "total"?: number | null;
}
export interface Frozen {
}
export interface GenerationReceipt {
 "id": string;
 "start_sequence": number;
 "agent_id": string;
 "agent_revision": number;
 "provider_id": string;
 "provider_revision": number;
 "provider_kind": "ollama" | "openai" | "anthropic";
 "model_id": string;
 "model_class": string;
 "api": "chat" | "responses" | "messages";
 "binding_output_mode"?: "default" | "native" | null;
 "model_options_sha256"?: string | null;
 "started_at": string;
 "finished_at"?: string | null;
 "status"?: "started" | "completed" | "failed";
}
export interface GlossaryPage {
 "items": Array<GlossaryTermRead>;
 "total"?: number | null;
 "limit"?: number | null;
 "offset"?: number | null;
 "has_more"?: boolean | null;
}
export interface GlossaryTermCreate {
 "term": string;
 "definition": string;
 "synonyms"?: Array<string>;
 "tags"?: Array<string>;
 "related_columns"?: Array<string>;
 "related_metrics"?: Array<string>;
}
export interface GlossaryTermRead {
 "id": string;
 "tenant_id": string;
 "workspace_id": string;
 "term": string;
 "definition": string;
 "synonyms_json": Array<string>;
 "tags_json": Array<string>;
 "related_columns_json": Array<string>;
 "related_metrics_json": Array<string>;
 "created_at": string;
 "updated_at": string;
}
export interface GlossaryTermUpdate {
 "definition"?: string | null;
 "synonyms"?: Array<string> | null;
 "tags"?: Array<string> | null;
 "related_columns"?: Array<string> | null;
 "related_metrics"?: Array<string> | null;
}
export interface GoogleCredential {
 "kind": "google_workspace";
 "secret"?: string | null;
 "service_account_email"?: string | null;
 "private_key"?: string | null;
 "private_key_id"?: string | null;
 "delegated_admin"?: string | null;
}
export interface GoogleWorkspaceSettings {
 "kind": "google_workspace";
 "client_id": string;
 "hosted_domains": Array<string>;
 "customer_id"?: string | null;
 "membership_mode"?: "direct" | "transitive";
}
export interface HealthComponent {
 "id": "database-primary" | "database-documents" | "database-documents-control" | "database-structured" | "database-structured-control" | "storage-documents" | "storage-structured" | "indexes-documents" | "indexes-structured" | "ingestion-documents" | "ingestion-structured" | "model-configuration" | "communications" | "workers";
 "configured": boolean;
 "status": "passed" | "failed" | "unknown" | "disabled";
 "basis": "observed" | "configuration" | "none";
 "freshness": "current" | "stale" | "unknown";
 "observed_at"?: string | null;
 "expires_at"?: string | null;
 "reason": "DATABASE_OK" | "DATABASE_UNAVAILABLE" | "RUNTIME_ROLE_UNVERIFIED" | "RUNTIME_ROLE_UNSAFE" | "MODULE_DISABLED" | "STORAGE_NOT_PROBED" | "INDEXES_VERIFIED" | "INDEXES_INCOMPLETE" | "INDEXES_NOT_PROBED" | "NO_INDEXES" | "INGESTION_STATE_OBSERVED" | "INGESTION_FAILURES" | "MODEL_CONFIGURATION_PRESENT" | "MODEL_CONFIGURATION_INCOMPLETE" | "PROVIDER_NOT_PROBED" | "COMMUNICATIONS_DISABLED" | "COMMUNICATIONS_CONFIGURED" | "COMMUNICATIONS_INCOMPLETE" | "WORKER_LIVENESS_UNKNOWN" | "OBSERVATION_UNAVAILABLE" | "OBSERVATION_BOUNDED" | "OBSERVATION_STALE";
 "remediation": "none" | "retry_read" | "review_configuration" | "review_indexes" | "review_ingestion" | "review_communications" | "review_worker";
 "counts"?: HealthCounts | null;
 "coverage": "complete" | "partial" | "unavailable";
}
export interface HealthCounts {
 "observed_total": number;
 "observed_ready"?: number;
 "observed_pending"?: number;
 "observed_running"?: number;
 "observed_failed"?: number;
}
export interface HealthSummary {
 "passed"?: number;
 "failed"?: number;
 "unknown"?: number;
 "disabled"?: number;
}
export interface HistoryBrowseInput {
 "q"?: string;
 "page_size"?: number;
 "cursor"?: string | null;
 "status"?: "active" | "archived" | "all";
 "folder_id"?: string | null;
 "workspace_id"?: string | null;
 "project_id"?: string | null;
 "unfiled"?: boolean;
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
}
export interface HistoryBrowsePage {
 "items": Array<HistoryThreadOutput>;
 "next_cursor"?: string | null;
 "total"?: null;
 "total_is_exact"?: false;
}
export interface HistoryThreadOutput {
 "id": string;
 "title": string;
 "title_source": "default" | "manual" | "ai";
 "revision": number;
 "folder_id": string | null;
 "archived_at": string | null;
 "scope": BrowseKnowledgeScope;
 "created_at": string;
 "updated_at": string;
}
export interface IdentityActivation {
 "expected_revision": number;
 "validation_id": string;
}
export interface IdentityCheck {
 "id": string;
 "status": "unconfigured" | "unknown" | "passed" | "failed" | "blocked" | "not_run";
 "message": string;
 "supported"?: boolean | null;
 "verified"?: boolean;
 "available"?: boolean | null;
 "observed_at"?: string | null;
}
export interface IdentityGroup {
 "id": string;
 "provider_id": string;
 "name": string;
 "path"?: string | null;
 "membership_mode": "direct" | "transitive";
}
export interface IdentityGroupPage {
 "items": Array<IdentityGroup>;
 "next_cursor"?: string | null;
}
export interface IdentityMapping {
 "id": string;
 "tenant_id": string;
 "provider_id": string;
 "group_id": string;
 "group_name": string;
 "role": "viewer" | "analyst" | "editor" | "operator" | "admin";
 "workspace_id": string | null;
 "enabled": boolean;
 "revision": number;
}
export interface IdentityMappingInput {
 "group_id": string;
 "role": "viewer" | "analyst" | "editor" | "operator" | "admin";
 "workspace_id"?: string | null;
 "enabled"?: boolean;
 "expected_revision"?: number | null;
}
export interface IdentityMappingPage {
 "items": Array<IdentityMapping>;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
}
export interface IdentityProvider {
 "id": string;
 "tenant_id": string;
 "kind": "keycloak" | "entra" | "google_workspace";
 "name": string;
 "canonical_issuer": string;
 "broker_alias": string | null;
 "ownership": "deployment" | "tenant";
 "revision": number;
 "policy_revision"?: number;
 "status": "draft" | "configured" | "blocked" | "verified" | "active" | "disabled";
 "credential_configured": boolean;
 "settings": KeycloakSettings | EntraSettings | GoogleWorkspaceSettings;
 "checks"?: Array<IdentityCheck>;
 "capabilities"?: Array<string>;
 "observed_at"?: string | null;
 "created_at"?: string | null;
 "updated_at"?: string | null;
 "created_by"?: string | null;
 "updated_by"?: string | null;
}
export interface IdentityProviderInput {
 "kind": "keycloak" | "entra" | "google_workspace";
 "name": string;
 "broker_alias"?: string | null;
 "settings": KeycloakSettings | EntraSettings | GoogleWorkspaceSettings;
 "credential"?: KeycloakCredential | EntraCredential | GoogleCredential | null;
 "credential_reference"?: string | null;
}
export interface IdentityProviderPage {
 "items": Array<IdentityProvider>;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
}
export interface IdentityProviderPatch {
 "expected_revision": number;
 "name"?: string | null;
 "settings"?: KeycloakSettings | EntraSettings | GoogleWorkspaceSettings | null;
 "credential"?: KeycloakCredential | EntraCredential | GoogleCredential | null;
 "credential_reference"?: string | null;
}
export interface IdentityRevision {
 "expected_revision": number;
}
export interface IdentityValidation {
 "id": string;
 "candidate_revision": number;
 "expires_at": string;
 "checks": Array<IdentityCheck>;
 "status"?: "pending" | "verified" | "failed" | "consumed";
 "authorization_url"?: string | null;
}
export interface IndexActivateInput {
 "expected_revision": number;
 "expected_active_id": string | null;
 "expected_connection_revision": number | null;
 "recovery"?: "finish" | "restore_previous" | null;
}
export interface IndexCreateInput {
 "workspace_id": string;
 "domain": "documents" | "structured";
 "provider_id": string;
 "model_id": string;
 "expected_dimensions"?: number | null;
 "expected_active_id": string | null;
 "expected_connection_revision": number | null;
 "batch_size"?: number;
}
export interface IndexJobView {
 "index": KnowledgeIndexView;
 "job_id": string;
}
export interface IndexPage {
 "items": Array<KnowledgeIndexView>;
 "total": number;
 "limit": number;
 "offset": number;
}
export interface IndexPlanInput {
 "workspace_id": string;
 "domain": "documents" | "structured";
 "provider_id": string;
 "model_id": string;
 "expected_dimensions"?: number | null;
}
export interface IndexPlanView {
 "tenant_id": string;
 "workspace_id": string;
 "domain": "documents" | "structured";
 "provider_id": string;
 "provider_kind": string;
 "provider_revision": number;
 "model_id": string;
 "dimensions": number;
 "storage_dimensions": number;
 "qualification": string;
 "expected_connection_revision": number | null;
 "active_space_id": string | null;
 "active_index_id": string | null;
 "chunk_count": number;
 "warnings": Array<string>;
}
export interface IndexRevisionInput {
 "expected_revision": number;
}
export type Input = Record<string,never>;
export interface IntervalSchedule {
 "kind": "interval";
 "seconds": number;
}
export type JsonValue = Json;
export interface KeycloakCredential {
 "kind": "keycloak";
 "secret": string;
 "directory_secret"?: string | null;
}
export interface KeycloakProfileAttributes {
 "display_name"?: string | null;
 "job_title"?: string | null;
 "department"?: string | null;
 "manager"?: string | null;
 "picture"?: string | null;
}
export interface KeycloakSettings {
 "kind": "keycloak";
 "issuer": string;
 "client_id": string;
 "directory_client_id"?: string | null;
 "membership_mode"?: "direct" | "transitive";
}
export interface KnowledgeActivityCounts {
 "created": ObservedCount;
 "updated": ObservedCount;
 "consulted": ObservedCount;
}
export interface KnowledgeCancellation {
 "expected_revision": number;
}
export interface KnowledgeCommitReceipt {
 "operation_id": string;
 "intent_id": string;
 "intent_revision": number;
 "authorization_digest": string;
 "item_id": string;
 "native_item_id": string;
 "native_version_id": string;
 "version": number;
 "serving_version"?: number | null;
 "action": "create_draft" | "create_published" | "update_draft" | "update_published" | "publish_draft";
 "content_sha256": string;
 "evidence_sha256": string;
 "committed_at": string;
 "retrieval_state": "not_published" | "lexical_ready" | "indexing" | "ready" | "unavailable";
 "reason"?: string | null;
}
export interface KnowledgeConfirmation {
 "confirm": true;
 "expected_revision": number;
 "authorization_digest": string;
 "include_remembered_context"?: boolean;
}
export interface KnowledgeContent {
 "title": string;
 "body": string;
 "summary"?: string | null;
 "domain"?: "legal" | "compliance" | "process" | "network" | "ai_platform" | "executive" | "hr" | "cto" | "engineering" | "security" | "other";
 "tags"?: Array<string>;
}
export interface KnowledgeDestination {
 "id": string;
 "workspace_id": string;
 "project_id": string;
 "name": string;
 "ancestry_digest": string;
}
export interface KnowledgeIndexView {
 "id": string;
 "tenant_id": string;
 "workspace_id": string;
 "domain": "documents" | "structured";
 "native_id": string;
 "space_id": string;
 "provider_kind": string;
 "model_id": string;
 "dimensions": number;
 "storage_dimensions": number;
 "status": string;
 "active": boolean;
 "revision": number;
 "job_id"?: string | null;
 "chunk_count": number;
 "vector_count": number;
 "indexed": boolean;
 "qualification": string;
 "recovery_required"?: boolean;
 "native_status"?: string | null;
 "provider_id"?: string | null;
 "created_by"?: string | null;
 "updated_by"?: string | null;
 "previous_space_id"?: string | null;
 "created_at"?: string | null;
 "ready_at"?: string | null;
 "activated_at"?: string | null;
 "retired_at"?: string | null;
 "error_code"?: string | null;
 "error"?: string | null;
}
export interface KnowledgeIntegerBounds {
 "minimum": number;
 "maximum": number;
}
export interface KnowledgeIntent {
 "id": string;
 "revision": number;
 "tenant_id": string;
 "owner_subject": string;
 "action": "create_draft" | "create_published" | "update_draft" | "update_published" | "publish_draft";
 "destination": KnowledgeDestination;
 "target_item_id": string;
 "expected_version"?: number | null;
 "before"?: KnowledgeContent | null;
 "after": KnowledgeContent;
 "evidence": Array<UserStatementEvidence | DocumentEvidence | StructuredEvidence | ExternalProposalEvidence>;
 "authorization_digest": string;
 "remembered_context_present"?: boolean;
 "status": "preview" | "committing" | "committed" | "cancelled" | "stale" | "unresolved";
 "created_at": string;
 "expires_at": string;
 "receipt"?: KnowledgeCommitReceipt | null;
}
export interface KnowledgeIntentInput {
 "action": "create_draft" | "create_published" | "update_draft" | "update_published" | "publish_draft";
 "destination_id": string;
 "target_item_id"?: string | null;
 "expected_version"?: number | null;
 "content": KnowledgeContent;
 "include_remembered_context"?: boolean;
 "origin": UserStatementOrigin | ConversationOrigin | ExternalProposalOrigin;
}
export interface KnowledgeItemPage {
 "items": Array<KnowledgeItemSummary>;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
 "has_next": boolean;
 "has_previous": boolean;
}
export interface KnowledgeItemSummary {
 "id": string;
 "tenant_id": string;
 "workspace_id": string;
 "project_id": string;
 "destination_id": string;
 "title": string;
 "summary": string;
 "head_version": number;
 "serving_version"?: number | null;
}
export interface KnowledgeItemView {
 "id": string;
 "tenant_id": string;
 "workspace_id": string;
 "project_id": string;
 "destination_id": string;
 "head_version": number;
 "serving_version"?: number | null;
 "selected_version": KnowledgeVersionView;
}
export interface KnowledgeModeCurrentView {
 "transition": KnowledgeModeTransitionView | null;
}
export interface KnowledgeModeIndexRecovery {
 "index_id": string;
 "job_id": string | null;
 "state": "in_progress" | "required" | "resolved";
 "activation_job_id": string;
 "activation_lease_until": string | null;
 "index_status": string;
 "native_pointer_state"?: "target" | "previous" | "other" | "unavailable";
 "expected_revision"?: number | null;
 "expected_active_id"?: string | null;
 "expected_connection_revision"?: number | null;
 "actions": Array<"finish" | "restore_previous">;
 "message": string;
}
export interface KnowledgeModeRecoveryPage {
 "items": Array<KnowledgeModeRecoveryReceipt>;
 "next_cursor": string | null;
}
export interface KnowledgeModeRecoveryReceipt {
 "index_id": string;
 "job_id": string | null;
 "state": "in_progress" | "required" | "resolved";
 "activation_job_id": string;
 "activation_lease_until": string | null;
 "index_status": string;
 "native_pointer_state"?: "target" | "previous" | "other" | "unavailable";
 "expected_revision"?: number | null;
 "expected_active_id"?: string | null;
 "expected_connection_revision"?: number | null;
 "actions": Array<"finish" | "restore_previous">;
 "message": string;
 "receipt_id": string;
 "attempt_revision": number;
 "resolution_revision": number;
 "resolution": "pending" | "finished" | "restored" | "aborted";
 "native_index_id": string;
 "provider_id": string;
 "model_id": string;
 "workspace_id": string;
 "native_workspace_id": string;
}
export interface KnowledgeModeRevisionInput {
 "expected_revision": number;
}
export interface KnowledgeModeTargetPage {
 "items": Array<KnowledgeModeTargetView>;
 "next_cursor": string | null;
}
export interface KnowledgeModeTargetView {
 "id": string;
 "kind": "workspace" | "document" | "curated";
 "catalog_id": string;
 "workspace_id": string;
 "status": "queued" | "prepared" | "ready" | "waiting" | "failed" | "excluded";
 "error_code"?: string | null;
 "message"?: string | null;
 "action"?: "reprocess_document" | "inspect_document_job" | "keep_rag" | "inspect_source_integrity" | "inspect_source_limits" | "restart_preparation" | "retry_preparation" | "configure_models" | "inspect_preparation" | "inspect_index_job" | "reconcile_index" | null;
 "index_id"?: string | null;
 "job_id"?: string | null;
 "job_status"?: string | null;
 "index_recovery"?: KnowledgeModeIndexRecovery | null;
 "lease_until"?: string | null;
 "source_version_id"?: string | null;
 "ingestion_extraction_id"?: string | null;
 "view_extraction_id"?: string | null;
 "raw_sha256"?: string | null;
 "raw_bytes"?: number | null;
 "normalized_sha256"?: string | null;
 "parts"?: number | null;
 "text_bytes"?: number | null;
}
export interface KnowledgeModeTransitionView {
 "id": string;
 "tenant_id": string;
 "job_id": string;
 "revision": number;
 "base_revision": number;
 "base_digest": string;
 "active_mode": "rag" | "rlm";
 "requested_mode": "rag" | "rlm";
 "requested_settings": OrganizationKnowledgeSettingsInput;
 "status": "queued" | "running" | "failed" | "cancelled" | "superseded" | "succeeded";
 "stage": "discovery" | "preflight" | "repair_views" | "prepare_indexes" | "verify" | "activate";
 "counters": Record<string,number>;
 "stage_milliseconds": Record<string,number>;
 "pending_index_recoveries"?: number;
 "progress_reason"?: "knowledge_changed" | null;
 "error_code": string | null;
 "error": string | null;
 "created_at": string;
 "updated_at": string;
}
export interface KnowledgeNumberBounds {
 "minimum": number;
 "maximum": number;
}
export type KnowledgePolicyValue = Record<string,never>;
export interface BrowseKnowledgeScope {
 "workspace_id"?: string | null;
 "project_id"?: string | null;
 "collection_id"?: string | null;
 "asset_ids"?: Array<string> | null;
}
export interface KnowledgeVersionView {
 "item_id": string;
 "version": number;
 "version_id": string;
 "publication": "draft" | "published";
 "serving": boolean;
 "content": KnowledgeContent;
 "evidence": Array<UserStatementEvidence | DocumentEvidence | StructuredEvidence | ExternalProposalEvidence>;
 "content_sha256": string;
 "evidence_sha256": string;
 "operation_id": string;
 "author_subject": string;
 "committed_at": string;
}
export interface LegacyMappingOutput {
 "id": string;
 "revision": number;
 "policy_revision": number | null;
 "latest_review_revision": number;
 "control_revision": number | null;
 "connection_id": string;
 "policy": MappingReviewInput;
 "presentation": SourceMappingPresentation;
 "status": "reviewed" | "active" | "paused" | "reconnect_required" | "retired";
 "next_run_at": string | null;
 "can_pause": boolean;
 "can_resume": boolean;
 "can_retire": boolean;
 "can_sync": boolean;
 "operational"?: SourceMappingOperational | null;
 "operational_unavailable_reason"?: "access_denied" | "reconnect_required" | "unavailable" | null;
 "schema_version": 1;
 "compatibility": "legacy_file" | "legacy_single_mode";
}
export interface LegacyMappingSummary {
 "id": string;
 "status": "reviewed" | "active" | "paused" | "reconnect_required" | "retired";
 "connection_id": string;
 "policy_revision": number | null;
 "latest_review_revision": number;
 "control_revision": number | null;
 "next_run_at": string | null;
 "presentation": SourceMappingPresentation;
 "operational"?: SourceMappingOperational | null;
 "operational_unavailable_reason"?: "access_denied" | "reconnect_required" | "unavailable" | null;
 "schema_version": 1;
 "compatibility": "legacy_file" | "legacy_single_mode";
 "policy": MappingReviewInput;
}
export interface LineageReadInput {
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
 "asset_id"?: string | null;
}
export interface ManualSchedule {
 "kind"?: "manual";
}
export interface MappingReviewInput {
 "connection_id": string;
 "drive_id": string;
 "root_id": string;
 "destination": BulkDestination;
 "recursive": boolean;
 "removal_policy": "retire" | "pause_for_review";
 "schema_version"?: 1;
 "mode"?: "document" | "dataset";
 "hierarchy"?: "preserve" | "flatten";
 "excluded_ids"?: Array<string>;
 "formats"?: Array<string>;
 "schedule"?: ManualSchedule | IntervalSchedule | CalendarSchedule;
 "replacement_resolutions"?: Array<ReplacementResolutionInput>;
}
export interface MappingReviewOutput {
 "id": string;
 "revision": number;
 "status"?: "reviewed";
 "expires_at": string;
}
export interface MappingSummary {
 "id": string;
 "status": "reviewed" | "active" | "paused" | "reconnect_required" | "retired";
 "connection_id": string;
 "policy_revision": number | null;
 "latest_review_revision": number;
 "control_revision": number | null;
 "next_run_at": string | null;
 "presentation": SourceMappingPresentation;
 "operational"?: SourceMappingOperational | null;
 "operational_unavailable_reason"?: "access_denied" | "reconnect_required" | "unavailable" | null;
}
export interface McpActivityCounts {
 "requests": ObservedCount;
 "tool_calls": ObservedCount;
 "succeeded": ObservedCount;
 "failed": ObservedCount;
 "rejected": ObservedCount;
 "average_duration_ms": ObservedCount;
 "p95_duration_ms": ObservedCount;
 "tool_cancelled"?: ObservedCount;
 "request_succeeded"?: ObservedCount;
 "request_failed"?: ObservedCount;
 "request_rejected"?: ObservedCount;
 "request_cancelled"?: ObservedCount;
}
export interface McpConnectionDescriptor {
 "enabled": boolean;
 "local_only"?: boolean;
 "endpoint": string | null;
 "transport"?: "streamable-http";
 "authentication": Array<"personal_token" | "oauth">;
 "clients"?: Array<McpRegisteredClient>;
 "oauth_enabled": boolean;
 "oauth_registration": "pre_registered" | null;
 "supported_scopes": Array<string>;
 "tools": Array<McpToolCapability>;
 "review": McpReviewSupport;
 "client_acceptance"?: "not_verified";
}
export interface McpOAuthClient {
 "name": string;
 "redirect_uris": Array<string>;
 "scopes": Array<"catalog:read" | "catalog:write" | "ingest:write" | "knowledge:search" | "query:execute" | "chat:use" | "evidence:read" | "activity:read">;
 "id": string;
 "tenant_id": string;
 "client_id": string;
 "client_type": "public" | "confidential";
 "enabled": boolean;
 "revision": number;
 "created_at": string;
 "updated_at": string;
 "created_by": string;
 "updated_by": string;
}
export interface McpOAuthClientCredential {
 "client": McpOAuthClient;
 "client_secret"?: string | null;
}
export interface McpOAuthClientInput {
 "name": string;
 "redirect_uris": Array<string>;
 "scopes": Array<"catalog:read" | "catalog:write" | "ingest:write" | "knowledge:search" | "query:execute" | "chat:use" | "evidence:read" | "activity:read">;
 "client_type": "public" | "confidential";
}
export interface McpOAuthClientPage {
 "items": Array<McpOAuthClient>;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
}
export interface McpOAuthClientPatch {
 "expected_revision": number;
 "name"?: string | null;
 "redirect_uris"?: Array<string> | null;
 "scopes"?: Array<"catalog:read" | "catalog:write" | "ingest:write" | "knowledge:search" | "query:execute" | "chat:use" | "evidence:read" | "activity:read"> | null;
 "enabled"?: boolean | null;
}
export interface McpOAuthClientReadiness {
 "ready": boolean;
 "endpoint_enabled": boolean;
 "oauth_enabled": boolean;
 "encryption_configured": boolean;
 "missing_configuration": Array<"mcp_endpoint" | "oauth_enabled" | "oauth_encryption_key">;
 "static_clients_read_only"?: boolean;
}
export interface McpOAuthClientRevision {
 "expected_revision": number;
}
export interface McpOAuthClientValues {
 "name": string;
 "redirect_uris": Array<string>;
 "scopes": Array<"catalog:read" | "catalog:write" | "ingest:write" | "knowledge:search" | "query:execute" | "chat:use" | "evidence:read" | "activity:read">;
}
export interface McpReadReceipt {
 "status": "recorded" | "not_recorded";
 "id"?: string | null;
 "sha256"?: string | null;
 "expires_at"?: string | null;
 "sources"?: Array<SourceReference>;
 "reason"?: "incomplete_or_unsupported_source_manifest" | "source_manifest_limit_or_missing_revision" | "receipt_byte_limit" | "active_receipt_limit" | "source_reuse_scope_required" | "capture_unavailable" | "transitive_lineage_unqualified" | "catalog_is_not_source_evidence" | null;
}
export interface McpRegisteredClient {
 "client_id": string;
 "name": string;
 "scopes": Array<string>;
 "client_auth": "public" | "confidential";
}
export interface McpReviewSupport {
 "supported": boolean;
 "mechanism"?: "mcp_apps";
 "resource_uri"?: "ui://koinon/knowledge-review";
 "mime_type"?: "text/html;profile=mcp-app";
 "external_redirect"?: false;
 "client_support"?: "not_observed";
}
export interface McpToolCapability {
 "name": string;
 "required_scopes": Array<string>;
 "access": "read" | "query" | "proposal" | "app_only";
 "requires_app"?: boolean;
}
export interface MemoryReceipt {
 "validation_mode"?: "generation" | "historical_replay";
 "generation_id": string;
 "policy_version"?: 1;
 "mode": "current_thread" | "personal_project";
 "folder_id"?: string | null;
 "folder_revision"?: number | null;
 "scope_sha256": string;
 "manifest_sha256": string;
 "organization_policy_revision": number;
 "effective_policy": OrganizationMemoryPolicy;
 "turns"?: Array<MemoryTurnReference>;
 "dependency_count": number;
 "context_available"?: boolean;
 "unavailable_dependency_count"?: number;
 "created_at": string;
}
export interface MemoryTurnReference {
 "run_id": string;
 "generation_id"?: string | null;
 "thread_id": string;
 "conversation_title": string;
 "user_created_at": string;
 "user_message_id": string;
 "user_sha256": string;
 "answer_message_id": string;
 "answer_sha256": string;
 "answer_included"?: boolean;
 "availability"?: "available" | "archived" | "deleted" | "moved" | "memory_disabled" | "changed" | "unverified";
}
export interface MemoryValue {
}
export interface MessageBrowseInput {
 "page_size"?: number;
 "cursor"?: string | null;
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
}
export interface MessageBrowsePage {
 "items": Array<Record<string,Json>>;
 "next_cursor"?: string | null;
 "total"?: null;
 "total_is_exact"?: false;
}
export interface MessageSelection {
 "thread_id": string;
 "message_ids": Array<string>;
}
export interface ModelActivityCounts {
 "input_tokens": ObservedCount;
 "output_tokens": ObservedCount;
 "embedding_tokens": ObservedCount;
 "cost": ObservedCost;
 "external_client_consumption"?: "not_observed";
}
export interface NativeFailureProof {
 "version_id": string;
 "event_id": string;
 "failed_at": string;
 "attempt": number;
 "attempt_started_at": string;
}
export interface NativeIndexChoice {
 "id": string;
 "tenant_id": string;
 "workspace_id": string;
 "domain": "documents" | "structured";
 "native_id": string;
 "space_id": string | null;
 "provider_kind": string | null;
 "model_id": string | null;
 "dimensions": number | null;
 "storage_dimensions": number;
 "status": string;
 "active": boolean;
 "chunk_count": number;
 "vector_count": number;
 "indexed": boolean | null;
 "qualification": string;
 "managed_id"?: string | null;
 "created_at"?: string | null;
 "ready_at"?: string | null;
 "activated_at"?: string | null;
 "retired_at"?: string | null;
}
export interface NativeIndexPage {
 "items": Array<NativeIndexChoice>;
 "total": number;
 "limit": number;
 "offset": number;
}
export interface NativeReadOrigin {
 "original_filename"?: string | null;
 "sheet_or_json_path"?: string | null;
 "connection_id"?: string | null;
 "connection_name"?: string | null;
 "database"?: string | null;
 "schema"?: string | null;
 "table"?: string | null;
}
export interface NativeReadReceipt {
 "result_id": string;
 "generation_id"?: string | null;
 "stage": string;
 "domain": "documents" | "structured" | "knowledge";
 "tenant_id": string;
 "workspace_id": string;
 "entity_id": string;
 "content_sha256": string;
 "source_ids"?: Array<string>;
 "snapshot_ids"?: Array<string>;
 "engine"?: string | null;
 "database"?: string | null;
 "catalog"?: string | null;
 "schema"?: string | null;
 "read_kind"?: "indexed_document" | "metadata" | "document_extraction" | "knowledge_version" | null;
 "origin"?: NativeReadOrigin | null;
 "source_version_id"?: string | null;
 "extraction_id"?: string | null;
 "knowledge_item_id"?: string | null;
 "knowledge_version_id"?: string | null;
 "knowledge_version"?: number | null;
}
export interface NativeTableSnapshot {
 "table_id": string;
 "table_name": string;
 "snapshot_id": string;
}
export interface ObservedCost {
 "amount"?: number | string | null;
 "currency"?: string | null;
 "status": "observed" | "partial" | "unavailable";
 "source"?: string | null;
 "reason"?: string | null;
}
export interface ObservedCount {
 "value"?: number | null;
 "status": "observed" | "partial" | "unavailable";
 "reason"?: string | null;
}
export interface OperationInput {
 "operation_id": string;
}
export interface OrganizationBranding {
 "tenant_id": string;
 "schema_version"?: 1;
 "revision": number;
 "origin": "deployment" | "organization";
 "branding": BrandingValues;
}
export interface OrganizationBrandingInput {
 "expected_revision": number;
 "branding": BrandingInputValues;
}
export interface OrganizationChatSettings {
 "tenant_id": string;
 "default_agent_id": string | null;
 "revision": number;
 "configured": boolean;
 "memory"?: OrganizationMemoryPolicy;
 "can_run": boolean;
 "status": "unconfigured" | "unavailable" | "disabled" | "needs_setup" | "unverified" | "ready";
}
export interface OrganizationChatSettingsInput {
 "default_agent_id": string | null;
 "expected_revision": number;
 "memory"?: OrganizationMemoryPolicyInput;
}
export interface OrganizationDirectorySettings {
 "tenant_id": string;
 "visibility"?: "administrators" | "shared_workspaces";
 "revision"?: number;
}
export interface OrganizationDirectorySettingsInput {
 "expected_revision": number;
 "visibility": "administrators" | "shared_workspaces";
}
export interface OrganizationKnowledgeCapabilities {
 "documents": DocumentKnowledgeCapabilities;
 "structured": StructuredKnowledgeCapabilities;
}
export interface OrganizationKnowledgeSettings {
 "tenant_id": string;
 "schema_version": 1;
 "revision": number;
 "origin": "deployment" | "organization";
 "documents": DocumentKnowledgeSettings;
 "structured": StructuredKnowledgeSettings;
 "capabilities": OrganizationKnowledgeCapabilities;
}
export interface OrganizationKnowledgeSettingsInput {
 "expected_revision": number;
 "documents": DocumentKnowledgeSettings;
 "structured": StructuredKnowledgeSettings;
}
export interface OrganizationKnowledgeSnapshot {
 "tenant_id": string;
 "schema_version": 1;
 "revision": number;
 "origin": "deployment" | "organization";
 "documents": DocumentKnowledgeSettings;
 "structured": StructuredKnowledgeSettings;
 "digest": string;
}
export interface OrganizationMemoryPolicy {
 "allow_project_memory"?: boolean;
 "max_history_messages"?: number;
 "max_history_tokens"?: number;
 "max_project_memory_messages"?: number;
}
export interface OrganizationMemoryPolicyInput {
 "allow_project_memory"?: boolean;
 "max_history_messages"?: number;
 "max_history_tokens"?: number;
 "max_project_memory_messages"?: number;
}
export interface OrganizationPerson {
 "id"?: string | null;
 "profile_id"?: string | null;
 "display_name": string;
 "avatar_url"?: string | null;
 "avatar_version"?: string | null;
 "job_title"?: string | null;
 "unit"?: OrganizationUnitSummary | null;
 "department"?: OrganizationUnitSummary | null;
 "manager"?: OrganizationPersonReference | null;
 "manager_unavailable"?: boolean;
 "revision"?: number;
 "source"?: "unassigned" | "manual" | "provider";
 "provider_id"?: string | null;
 "provider_name"?: string | null;
 "managed_fields"?: Array<"job_title" | "unit_id" | "manager_id">;
 "observed_at"?: string | null;
 "updated_at"?: string | null;
 "observation_status"?: "not_observed" | "current" | "unavailable";
 "presentation"?: CorporatePresentationSummary | null;
}
export interface OrganizationPersonCreate {
 "profile_id"?: string | null;
 "subject"?: string | null;
 "job_title"?: string | null;
 "unit_id"?: string | null;
 "manager_id"?: string | null;
}
export interface OrganizationPersonPage {
 "items": Array<OrganizationPerson>;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
}
export interface OrganizationPersonPatch {
 "expected_revision": number;
 "job_title"?: string | null;
 "unit_id"?: string | null;
 "manager_id"?: string | null;
 "manage_locally"?: boolean;
 "managed_provider_id"?: string | null;
}
export interface OrganizationPersonReference {
 "id": string;
 "display_name": string;
}
export interface OrganizationPresentation {
 "name_source"?: "organization" | "personal";
 "avatar_source"?: "organization" | "personal";
 "provider_id"?: string | null;
 "provider_name"?: string | null;
 "status"?: "not_configured" | "not_bound" | "queued" | "running" | "current" | "stale" | "unavailable" | "conflict";
 "last_synced_at"?: string | null;
 "corporate_department"?: string | null;
 "tenant_id": string;
 "profile_id"?: string | null;
 "revision"?: number;
 "name_mode"?: "organization" | "personal";
 "avatar_mode"?: "organization" | "personal";
 "allow_personal_overrides"?: boolean;
 "display_name"?: string;
 "avatar_url"?: string | null;
 "avatar_version"?: string | null;
 "last_attempt_at"?: string | null;
 "fields"?: Array<CorporateProfileFieldObservation>;
}
export interface OrganizationPresentationInput {
 "expected_revision": number;
 "name_mode"?: "organization" | "personal";
 "avatar_mode"?: "organization" | "personal";
}
export interface OrganizationProfileFields {
 "job_title"?: string | null;
 "unit_external_key"?: string | null;
 "manager_external_subject"?: string | null;
}
export interface OrganizationProfileMapping {
 "tenant_id": string;
 "provider_id": string;
 "revision"?: number;
 "enabled"?: boolean;
 "fields"?: OrganizationProfileFields;
 "source"?: "verified_claims";
 "profile_sync"?: CorporateProfileSyncPolicy | null;
 "profile_capabilities"?: Array<CorporateProfileFieldCapability>;
}
export interface OrganizationProfileMappingInput {
 "expected_revision": number;
 "enabled": boolean;
 "fields": OrganizationProfileFields;
 "profile_sync"?: CorporateProfileSyncPolicy | null;
}
export interface OrganizationUnit {
 "id": string;
 "name": string;
 "kind": "division" | "department" | "team";
 "updated_at"?: string | null;
 "tenant_id": string;
 "parent_id"?: string | null;
 "revision": number;
 "provider_id"?: string | null;
 "has_children"?: boolean;
}
export interface OrganizationUnitInput {
 "name": string;
 "kind"?: "division" | "department" | "team";
 "parent_id"?: string | null;
 "provider_id"?: string | null;
 "external_key"?: string | null;
}
export interface OrganizationUnitPage {
 "items": Array<OrganizationUnit>;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
}
export interface OrganizationUnitPatch {
 "expected_revision": number;
 "name"?: string | null;
 "kind"?: "division" | "department" | "team" | null;
 "parent_id"?: string | null;
}
export interface OrganizationUnitSummary {
 "id": string;
 "name": string;
 "kind": "division" | "department" | "team";
}
export interface Output {
}
export interface PendingKnowledgeCommit {
 "status"?: "pending";
 "operation_id": string;
 "intent_id": string;
 "reason"?: "commit_outcome_unresolved";
}
export interface PlatformHealth {
 "tenant_id": string;
 "checked_at": string;
 "summary"?: HealthSummary;
 "components": Array<HealthComponent>;
}
export interface PlatformValue {
}
export interface PrivateChunkPage {
 "items": Array<PrivateChunkView>;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
}
export interface PrivateChunkView {
 "id": string;
 "attachment_id": string;
 "index": number;
 "text": string;
 "page"?: number | null;
 "section_path": Array<string>;
 "char_start": number;
 "char_end": number;
 "offset_basis"?: "normalized_text_code_points";
 "sha256": string;
}
export interface PrivateFileReceipt {
 "id": string;
 "filename": string;
 "media_type": string;
 "sha256": string;
 "used_revision": number;
 "availability": "available" | "expired" | "deleted" | "changed" | "unavailable";
}
export interface ProcessingActivity {
 "id": string;
 "resource_id": string;
 "operation": string;
 "state": "unknown" | "queued" | "processing" | "indexing" | "complete" | "failed" | "cancelled" | "reconciliation_required";
 "updated_at": string;
 "availability": AssetAvailability;
}
export interface ProcessingRequest {
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
 "page"?: number;
 "page_size"?: number;
 "workspace_id"?: string | null;
}
export interface ProcessingResponse {
 "observed_at": string;
 "items": Array<ProcessingActivity>;
 "next_page"?: number | null;
}
export interface ProductHelpContext {
 "kind"?: "product_configuration";
 "product_name": string;
 "assistant_name": string;
 "branding_revision": number;
 "branding_origin"?: "organization" | "deployment";
 "selection"?: "explicit_selection" | "broader_scope" | "private_attachments";
 "tools"?: Array<"search_knowledge" | "inspect_schema" | "query_dataset" | "propose_catalog_update" | "search_private_attachments">;
}
export interface ProjectActivity {
 "project_id": string;
 "workspace_id": string;
 "name": string;
 "knowledge": KnowledgeActivityCounts;
}
export interface PromotedCatalogEntry {
 "id": string;
 "tenant_id": string;
 "kind": string;
 "name": string;
 "parent_id": string | null;
 "workspace_id": string | null;
 "project_id": string | null;
 "description": string;
 "status": string;
 "created_by": string;
 "updated_by": string;
 "metadata": Record<string,Json>;
 "created_at": string;
 "updated_at": string;
}
export interface ProposalConfirmation {
 "confirm": true;
 "expected_revision": number;
}
export interface ProposalRevision {
 "expected_revision": number;
}
export interface ProposalUpdate {
 "id": string;
 "status": "applied" | "cancelled";
 "revision": number;
}
export interface ProvenanceArtifact {
 "id": string;
 "original_filename": string;
 "sha256": string;
 "byte_size": number;
 "file_format": string;
 "compression": string;
 "actor": string;
 "admitted_at": string;
}
export interface ProvenanceTransformStep {
 "id": string;
 "ordinal": number;
 "kind": string;
 "implementation": string;
 "implementation_sha256"?: string | null;
 "input_sha256"?: string | null;
 "output_sha256"?: string | null;
 "parameters"?: Record<string,Json>;
 "actor": string;
 "recorded_at": string;
}
export interface QueryBatchAction {
 "expected_revision": number;
}
export interface QueryBatchCancellation {
 "batch_id": string;
 "revision": number;
 "cancellation_requested"?: true;
}
export interface QueryBatchCapabilities {
 "configured": boolean;
 "processing_policy"?: "independent_nl_v1";
 "automatic_unknown_replay"?: false;
 "shared_conversation"?: false;
 "connection_mode"?: "explicit_provider";
 "max_queries"?: number;
 "max_question_characters"?: number;
 "max_question_bytes_per_batch"?: number;
 "max_result_bytes"?: number;
}
export interface QueryBatchCreate {
 "workspace_id": string;
 "processing_policy"?: "independent_nl_v1";
 "items": Array<QueryManifestItem>;
}
export interface QueryBatchItemPage {
 "items": Array<QueryBatchItemView>;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
}
export interface QueryBatchItemView {
 "id": string;
 "client_item_id": string;
 "dataset_id": string;
 "question": string;
 "status": "queued" | "running" | "succeeded" | "failed" | "cancelled" | "reconciling";
 "job_id": string;
 "error_code"?: string | null;
 "query_id"?: string | null;
}
export interface QueryBatchPage {
 "items": Array<QueryBatchView>;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
}
export interface QueryBatchResult {
 "batch_id": string;
 "item_id": string;
 "status": "queued" | "running" | "succeeded" | "failed" | "cancelled" | "reconciling";
 "result"?: BatchQueryOutcome | null;
 "error_code"?: string | null;
}
export interface QueryBatchView {
 "id": string;
 "tenant_id": string;
 "workspace_id": string;
 "status": "queued" | "running" | "succeeded" | "partial" | "failed" | "cancelled" | "reconciling";
 "revision": number;
 "total_items": number;
 "counts": Record<string,number>;
 "cancellation_requested": boolean;
 "created_at": string;
 "expires_at": string;
}
export interface QueryManifestItem {
 "client_item_id": string;
 "dataset_id": string;
 "question": string;
}
export interface QueryResultExportInput {
 "kind": "query_result";
 "dataset_id": string;
 "query_id": string;
 "format": "parquet" | "csv" | "jsonl";
 "csv_mode"?: "spreadsheet_safe" | "exact";
}
export interface ReaderPageInput {
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
 "page"?: number;
 "page_size"?: number;
}
export interface ReaderReadInput {
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
}
export interface ReaderSelectionInput {
 "expected_revision": number;
 "operation_id": string;
 "connections": Array<ReaderSourceSelection>;
}
export interface ReaderSelectionOutput {
 "revision": number;
 "connections": Array<ReaderSourceSelection>;
}
export interface ReaderSourceSelection {
 "provider": "sharepoint" | "onedrive" | "google_drive";
 "external_tenant"?: string | null;
 "connection_id": string;
}
export interface RecordedConversationContext {
 "message_ids": Array<string>;
 "kind": "conversation";
 "thread_id": string;
 "expected_manifest_revision": string;
}
export interface RecordedDocumentReadInput {
 "source_reference_id": string;
 "context": RecordedRunContext | RecordedConversationContext | RecordedShareContext;
}
export interface RecordedMessageSelection {
 "message_ids": Array<string>;
}
export interface RecordedRunContext {
 "kind": "run";
 "run_id": string;
 "message_id": string;
}
export interface RecordedShareContext {
 "message_ids": Array<string>;
 "kind": "share";
 "share_id": string;
 "expected_revision": string;
 "reader_source_connections": Array<ReaderSourceSelection> | null;
}
export interface ReplaceDocument {
 "expected_source_version_id"?: string | null;
 "expected_extraction_id"?: string | null;
 "expected_revision": number;
 "action": "replace_document";
 "document_id": string;
 "expected_sha256": string;
 "acknowledge_chunk_invalidation": boolean;
}
export interface ReplaceTable {
 "expected_revision": number;
 "action": "replace_table";
 "dataset_id": string;
 "table_id": string;
 "expected_snapshot_id": string;
}
export interface ReplacementMemberInput {
 "new_locator": string;
 "previous_table_id": string | null;
}
export interface ReplacementResolutionInput {
 "object_id": string;
 "remote_version": string;
 "content_sha256": string;
 "baseline_sha256": string;
 "new_locator_set_sha256": string;
 "replacements": Array<ReplacementMemberInput>;
 "removed_table_ids"?: Array<string>;
}
export interface ResultColumn {
 "name": string;
 "data_type": string;
}
export interface ResultPin {
 "id": string;
 "sha256": string;
}
export interface RlmToolReceipt {
 "result_id": string;
 "generation_id"?: string | null;
 "tenant_id": string;
 "workspace_id": string;
 "source_ids"?: Array<string>;
 "knowledge_item_ids"?: Array<string>;
 "tool_call_id": string;
 "tool_name": "python" | "final_answer";
 "request_sha256": string;
 "schema_sha256": string;
 "arguments_sha256": string;
 "result_sha256": string;
 "result_kind": "tool_return" | "accepted_final" | "execution_failure";
 "execution_sha256": string;
 "outcome": "completed" | "rejected" | "failed" | "halted";
 "execution_status": string;
 "execution_state": string;
}
export interface Share {
 "id": string;
 "title": string;
 "revision": string;
 "status": "active" | "revoked" | "expired";
 "recipient_policy"?: "organization_current_acl";
 "created_at": string;
 "expires_at": string;
 "revoked_at"?: string | null;
}
export interface ShareBrowseInput {
 "q"?: string;
 "status"?: "all" | "active" | "revoked" | "expired";
 "page_size"?: number;
 "cursor"?: string | null;
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
}
export interface ShareBrowsePage {
 "items": Array<Share>;
 "next_cursor"?: string | null;
 "total"?: null;
 "total_is_exact"?: false;
}
export interface ShareCreate {
 "review_id": string;
 "expected_revision": string;
 "expires_in_hours"?: number;
 "recipient_policy"?: "organization_current_acl";
 "include_remembered_context"?: boolean;
}
export interface SharePage {
 "items": Array<Share>;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
}
export interface ShareReview {
 "id": string;
 "revision": string;
 "title": string;
 "message_count": number;
 "source_count": number;
 "messages": Array<ConversationMessage>;
 "sources": Array<SourceReference>;
 "source_manifest_complete": boolean;
 "remembered_context_present"?: boolean;
 "recipient_policy"?: "organization_current_acl";
 "omissions"?: Array<string>;
 "expires_at": string;
 "identity"?: ConversationIdentity | null;
}
export interface ShareReviewInput {
 "thread_id": string;
 "message_ids": Array<string>;
}
export interface SharedConversation {
 "share": Share;
 "messages": Array<ConversationMessage>;
 "sources": Array<SourceReference>;
 "source_manifest_complete": boolean;
 "identity"?: ConversationIdentity | null;
}
export interface SnapshotHistoryReadInput {
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
 "cursor"?: string | null;
 "page_size"?: number;
}
export interface SnapshotPageReadInput {
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
 "page"?: number;
 "page_size"?: number;
 "snapshot_id": string;
}
export interface SnapshotReadInput {
 "reader_source_connections"?: Array<ReaderSourceSelection> | null;
 "snapshot_id": string;
}
export interface SourceAccountOutput {
 "provider": "sharepoint" | "onedrive" | "google_drive";
 "subject": string;
 "tenant_id": string | null;
}
export interface SourceAuthorizationCompletion {
 "challenge_id": string;
 "state": string;
 "code": string;
}
export interface SourceAuthorizationInput {
 "provider": "sharepoint" | "onedrive" | "google_drive";
}
export interface SourceAuthorizationOutput {
 "connection_id": string;
 "challenge_id": string;
 "authorization_url": string;
 "callback_uri": string;
 "expires_at": string;
}
export interface SourceCapabilitiesOutput {
 "accounts_available": boolean;
 "inbound_only"?: true;
 "synchronization_available": boolean;
 "providers": Array<SourceProviderCapability>;
 "modes": Array<"document" | "dataset">;
 "formats": Array<SourceFormatCapability>;
 "schedule": SourceScheduleCapability;
 "validation_limits": SourceValidationLimits;
 "processing"?: Array<SourceProcessingPresentation> | null;
 "processing_unavailable_reason"?: "not_configured" | "unavailable" | null;
}
export interface SourceCheckFact {
 "run_id": string;
 "policy_revision": number;
 "checked_at": string;
 "kind": "full" | "changes";
}
export interface SourceCompletionFact {
 "run_id": string;
 "policy_revision": number;
 "finished_at": string;
 "outcome": "changes_applied" | "no_changes";
}
export interface SourceConnectionOutput {
 "id": string;
 "provider": "sharepoint" | "onedrive" | "google_drive";
 "status": "pending" | "connected" | "reconnect_required" | "disconnected";
 "revision": number;
 "account": SourceAccountOutput | null;
 "display_name"?: string | null;
 "display_address"?: string | null;
 "display_address_verified"?: boolean;
 "synchronization_available"?: boolean;
}
export interface SourceConnectionPage {
 "items": Array<SourceConnectionOutput>;
 "next_cursor": string | null;
 "synchronization_available"?: boolean;
}
export interface SourceConnectionRevision {
 "expected_revision": number;
}
export interface SourceControlInput {
 "operation_id": string;
 "expected_revision": number;
}
export interface SourceControlOutput {
 "operation_id": string;
 "receipt_id": string;
 "action": "sync" | "pause" | "resume" | "cancel" | "retry" | "retire";
 "control_revision": number;
 "run_id"?: string | null;
 "disposition": "queued" | "paused" | "active" | "stopping" | "reconciling" | "retired";
}
export interface SourceControlReceipt {
 "kind"?: "control";
 "receipt": SourceControlOutput;
}
export interface SourceDestinationPresentation {
 "segments": Array<SourceDestinationSegment>;
}
export interface SourceDestinationSegment {
 "id": string;
 "kind": string;
 "name": string;
}
export interface SourceDiscoveredMember {
 "locator": string;
 "name": string;
 "ambiguous": boolean;
}
export interface SourceExcludedItem {
 "item_id": string;
 "name": string;
 "kind": "file" | "folder" | "shortcut";
 "relative_path": Array<string>;
}
export interface SourceExcludedItemPage {
 "items": Array<SourceExcludedItem>;
 "next_cursor"?: string | null;
}
export interface SourceExistingPolicyReviewInput {
 "operation_id": string;
 "connection_id": string;
 "drive_id": string;
 "root_id": string;
 "destination": BulkDestination;
 "recursive": boolean;
 "removal_policy": "retire" | "pause_for_review";
 "schema_version"?: 1;
 "mode"?: "document" | "dataset";
 "hierarchy"?: "preserve" | "flatten";
 "excluded_ids"?: Array<string>;
 "formats"?: Array<string>;
 "schedule"?: ManualSchedule | IntervalSchedule | CalendarSchedule;
 "replacement_resolutions"?: Array<ReplacementResolutionInput>;
 "validation_id"?: string | null;
 "expected_revision": number;
}
export interface SourceFolderPage {
 "folder": SourceItemOutput;
 "items": Array<SourceItemOutput>;
 "next_cursor": string | null;
}
export interface SourceFormatCapability {
 "extension": string;
 "mode": "document" | "dataset";
}
export interface SourceItemOutput {
 "item_id": string;
 "name": string;
 "kind": "file" | "folder" | "shortcut";
 "version": string | null;
 "size_bytes": number | null;
 "mime_type": string;
 "parents": Array<string>;
 "can_download": boolean | null;
 "modified_at": string | null;
}
export interface SourceLocationOutput {
 "id": string;
 "name": string;
 "kind": "site" | "drive";
}
export interface SourceLocationPage {
 "items": Array<SourceLocationOutput>;
 "next_cursor": string | null;
}
export interface SourceMappingOperational {
 "observed_at": string;
 "policy_revision": number;
 "current_run": SourceRunReference | null;
 "latest_run": SourceRunReference | null;
 "last_complete_check": SourceCheckFact | null;
 "last_successful_sync": SourceCompletionFact | null;
 "next_check_at": string | null;
 "schedule_state": "manual" | "scheduled" | "paused" | "retired" | "reconnect_required" | "unstarted";
 "dispatch_retry_not_before": string | null;
 "status_reason": "requires_attention" | "reconnect_required" | "dispatch_delayed" | "unknown_outcome" | null;
}
export interface SourceMappingOutput {
 "id": string;
 "revision": number;
 "policy_revision": number | null;
 "latest_review_revision": number;
 "control_revision": number | null;
 "connection_id": string;
 "policy": MappingReviewInput;
 "presentation": SourceMappingPresentation;
 "status": "reviewed" | "active" | "paused" | "reconnect_required" | "retired";
 "next_run_at": string | null;
 "can_pause": boolean;
 "can_resume": boolean;
 "can_retire": boolean;
 "can_sync": boolean;
 "operational"?: SourceMappingOperational | null;
 "operational_unavailable_reason"?: "access_denied" | "reconnect_required" | "unavailable" | null;
}
export interface SourceMappingPage {
 "items": Array<SourceMappingSummary>;
 "next_cursor": string | null;
}
export interface SourceMappingPresentation {
 "source_root"?: SourceRootPresentation | null;
 "destination"?: SourceDestinationPresentation | null;
 "unavailable_reason"?: "access_denied" | "reconnect_required" | "unavailable" | null;
}
export interface SourceMappingSummary {
 "id": string;
 "status": "reviewed" | "active" | "paused" | "reconnect_required" | "retired";
 "connection_id": string;
 "policy_revision": number | null;
 "latest_review_revision": number;
 "control_revision": number | null;
 "next_run_at": string | null;
 "presentation": SourceMappingPresentation;
 "operational"?: SourceMappingOperational | null;
 "operational_unavailable_reason"?: "access_denied" | "reconnect_required" | "unavailable" | null;
}
export interface SourceMappingValidationAbandonInput {
 "expected_revision": number;
}
export interface SourceMappingValidationContinueInput {
 "expected_revision": number;
 "continuation_token": string;
}
export interface SourceMappingValidationInput {
 "connection_id": string;
 "drive_id": string;
 "root_id": string;
 "destination": BulkDestination;
 "recursive": boolean;
 "removal_policy": "retire" | "pause_for_review";
 "schema_version"?: 1;
 "mode"?: "document" | "dataset";
 "hierarchy"?: "preserve" | "flatten";
 "excluded_ids"?: Array<string>;
 "formats"?: Array<string>;
 "schedule"?: ManualSchedule | IntervalSchedule | CalendarSchedule;
 "replacement_resolutions"?: Array<ReplacementResolutionInput>;
 "operation_id": string;
 "mapping_id"?: string | null;
 "expected_revision"?: number | null;
}
export interface SourceMappingValidationItem {
 "item_id": string;
 "name": string;
 "kind": "file" | "folder" | "shortcut";
 "version": string | null;
 "filename": string;
 "export_mime": string | null;
 "reason": string | null;
 "relative_path": Array<string>;
 "destination_relative_path": Array<string>;
 "size_bytes": number | null;
 "collision": "none" | "source_name" | "destination_name" | "local_edit";
 "action": "create" | "replace" | "move" | "skip";
}
export interface SourceMappingValidationItemPage {
 "validation_id": string;
 "revision": number;
 "items": Array<SourceMappingValidationItem>;
 "visible_count": number;
 "next_cursor": string | null;
 "total"?: number | null;
}
export interface SourceMappingValidationOutput {
 "validation_id": string;
 "revision": number;
 "state": "scanning" | "verifying" | "checking_changes" | "complete" | "blocked" | "stale" | "cleaning" | "abandoned" | "expired";
 "expires_at": string;
 "continuation_token"?: string | null;
 "enumeration_complete": boolean;
 "observed_count"?: number | null;
 "total"?: number | null;
 "manifest_sha256"?: string | null;
 "reason_code"?: "SOURCE_NAME_COLLISION" | "SOURCE_DESTINATION_COLLISION" | "SOURCE_LOCAL_EDIT" | "SOURCE_CHANGED" | "SOURCE_AUTHORITY_CHANGED" | "SOURCE_SCAN_LIMIT_EXCEEDED" | "SOURCE_VALIDATION_CAPACITY" | "SOURCE_UNAVAILABLE" | "SOURCE_VALIDATION_REFRESH_REQUIRED" | "SOURCE_INVALID_SELECTION" | null;
}
export interface SourcePolicyApplyInput {
 "operation_id": string;
 "expected_revision": number;
 "review_id": string;
 "review_digest": string;
}
export interface SourcePolicyOperationOutput {
 "schema"?: "koinon.source-policy-operation.v1";
 "receipt_id": string;
 "operation_id": string;
 "action": "review" | "apply";
 "mapping_id": string;
 "policy_id": string;
 "expected_policy_revision": number | null;
 "result_policy_revision": number;
 "review_digest": string;
 "review_expires_at": string;
 "disposition": "reviewed" | "accepted";
}
export interface SourcePolicyReceipt {
 "kind"?: "policy";
 "receipt": SourcePolicyOperationOutput;
}
export interface SourcePolicyReviewInput {
 "operation_id": string;
 "connection_id": string;
 "drive_id": string;
 "root_id": string;
 "destination": BulkDestination;
 "recursive": boolean;
 "removal_policy": "retire" | "pause_for_review";
 "schema_version"?: 1;
 "mode"?: "document" | "dataset";
 "hierarchy"?: "preserve" | "flatten";
 "excluded_ids"?: Array<string>;
 "formats"?: Array<string>;
 "schedule"?: ManualSchedule | IntervalSchedule | CalendarSchedule;
 "replacement_resolutions"?: Array<ReplacementResolutionInput>;
 "validation_id"?: string | null;
}
export interface SourcePreparationLimits {
 "max_active_per_owner": number;
 "max_scan_items": number;
 "max_lifetime_seconds": number;
 "lifetime_limited_by_session"?: true;
}
export interface SourcePreparationPage {
 "items": Array<SourcePreparationSummary>;
 "next_cursor": string | null;
 "limits": SourcePreparationLimits;
}
export interface SourcePreparationSummary {
 "validation_id": string;
 "revision": number;
 "state": "scanning" | "verifying" | "checking_changes" | "complete" | "blocked" | "stale" | "cleaning" | "abandoned" | "expired";
 "created_at": string;
 "expires_at": string;
 "can_resume": boolean;
 "can_abandon": boolean;
 "same_session": boolean;
 "recovery_reason": "different_session" | "expired" | "cleaning" | "blocked" | "unavailable" | null;
}
export interface SourcePreviewItem {
 "item_id": string;
 "name": string;
 "kind": string;
 "version": string | null;
 "filename": string;
 "export_mime": string | null;
 "reason": string | null;
 "ancestry": Array<string>;
 "relative_path": Array<string>;
 "destination_relative_path": Array<string>;
 "collision": "none" | "source_name" | "destination_name" | "local_edit";
 "size_bytes": number | null;
 "action": "create" | "replace" | "move" | "skip";
}
export interface SourcePreviousMember {
 "table_id": string;
 "catalog_table_id": string;
 "locator": string;
 "name": string;
}
export interface SourceProcessingLimits {
 "max_file_bytes"?: number | null;
 "max_batch_bytes"?: number | null;
 "max_expanded_bytes"?: number | null;
 "max_processing_seconds"?: number | null;
 "max_text_bytes"?: number | null;
 "max_chunks"?: number | null;
}
export interface SourceProcessingPresentation {
 "authority"?: "installation";
 "revision": string;
 "mode": "document" | "dataset";
 "available": boolean;
 "formats": Array<string>;
 "limits": SourceProcessingLimits;
}
export interface SourceProviderCapability {
 "provider": "sharepoint" | "onedrive" | "google_drive";
 "display_name": string;
 "consent_available": boolean;
 "unavailable_reason": "disabled" | "not_configured" | null;
}
export interface SourceReference {
 "id": string;
 "asset_id": string;
 "source_id"?: string | null;
 "title": string;
 "kind": "document" | "dataset" | "knowledge_version";
 "knowledge_item_id"?: string | null;
 "knowledge_version_id"?: string | null;
 "knowledge_version"?: number | null;
 "source_version_id"?: string | null;
 "extraction_id"?: string | null;
 "source_part_id"?: string | null;
 "source_part_sha256"?: string | null;
 "recorded_page"?: number | null;
 "page_basis"?: "recorded_loader" | null;
 "used_revision"?: string | null;
 "snapshot_id"?: string | null;
 "query_id"?: string | null;
 "chunk_id"?: string | null;
 "page"?: number | null;
 "section"?: string | null;
 "quote"?: string | null;
 "current_revision"?: string | null;
 "availability"?: "available" | "changed" | "unverified";
}
export interface SourceReplacementPreview {
 "object_id": string;
 "remote_version": string;
 "mapping_revision": number;
 "processing_revision": string;
 "content_sha256": string;
 "baseline_sha256": string;
 "new_locator_set_sha256": string;
 "parser_fingerprint": string;
 "previous_members": Array<SourcePreviousMember>;
 "new_members": Array<SourceDiscoveredMember>;
}
export interface SourceReplacementPreviewInput {
 "expected_revision": number;
 "remote_version": string;
}
export interface SourceReviewPage {
 "review_id": string;
 "normalized_policy": MappingReviewInput;
 "next_occurrence_at": string | null;
 "validation_id"?: string | null;
 "root_kind"?: "file" | "folder";
 "policy_revision": number;
 "review_digest": string;
 "expires_at": string;
 "items": Array<SourcePreviewItem>;
 "next_cursor": string | null;
 "enumeration_complete": boolean;
 "total": number | null;
 "observed_count": number | null;
 "known_bytes": number | null;
 "unknown_size_count": number | null;
 "can_apply": boolean;
 "destination": SourceDestinationPresentation;
 "processing"?: SourceProcessingPresentation | null;
 "processing_unavailable_reason"?: "not_configured" | "unavailable" | null;
 "source_root"?: SourceReviewRootPresentation | null;
}
export interface SourceReviewRootPresentation {
 "name": string;
 "relative_path": Array<string>;
 "item_id": string;
 "kind": "file" | "folder";
}
export interface SourceRootPresentation {
 "name": string;
 "relative_path": Array<string>;
}
export interface SourceRunItem {
 "id": string;
 "object_id": string;
 "generation": number;
 "remote_version": string | null;
 "kind": "file" | "folder" | "deleted" | "unknown";
 "name": string;
 "relative_path": Array<string>;
 "status": "observed" | "downloading" | "processing" | "synchronized" | "searchable" | "skipped" | "conflict" | "retired" | "failed" | "indeterminate";
 "error_code": string | null;
 "source_id": string | null;
 "asset_id": string | null;
 "attempt_id": string | null;
 "updated_at": string;
}
export interface SourceRunItemPage {
 "items": Array<SourceRunItem>;
 "next_cursor": string | null;
}
export interface SourceRunOutcomes {
 "scope"?: "authorized_run";
 "observed_at": string;
 "complete": boolean;
 "total": number | null;
 "waiting": number;
 "processing": number;
 "searchable_files": number;
 "synchronized_folders": number;
 "skipped": number;
 "retired": number;
 "conflicted": number;
 "failed": number;
 "indeterminate": number;
}
export interface SourceRunOutput {
 "id": string;
 "mapping_id": string;
 "policy_revision": number;
 "control_revision": number;
 "status": "queued" | "running" | "reconciling" | "reconnect_required" | "succeeded" | "partial" | "failed" | "cancelled";
 "stopping": boolean;
 "retry_of_run_id": string | null;
 "counters": Record<string,number>;
 "enumeration_complete": boolean;
 "created_at": string;
 "finished_at": string | null;
 "can_cancel": boolean;
 "can_retry": boolean;
 "trigger_kind"?: "manual" | "interval" | "calendar" | "retry" | "unknown";
 "updated_at"?: string | null;
 "completion_outcome"?: "changes_applied" | "no_changes" | null;
 "source_checked_at"?: string | null;
 "retry_not_before"?: string | null;
 "outcomes"?: SourceRunOutcomes | null;
}
export interface SourceRunPage {
 "items": Array<SourceRunOutput>;
 "next_cursor": string | null;
}
export interface SourceRunReference {
 "id": string;
 "status": "queued" | "running" | "reconciling" | "reconnect_required" | "succeeded" | "partial" | "failed" | "cancelled";
 "created_at": string;
 "finished_at": string | null;
 "policy_revision": number;
 "completion_outcome": "changes_applied" | "no_changes" | null;
}
export interface SourceScheduleCapability {
 "min_interval_seconds": number;
 "max_interval_seconds": number;
 "calendar_timezones"?: "iana";
 "max_calendar_weekdays"?: 7;
}
export interface SourceValidationLimits {
 "max_scan_items": number;
 "max_active_per_owner": number;
 "max_active_per_tenant": number;
 "max_records_per_tenant": number;
 "max_retained_bytes_per_tenant": number;
 "max_lifetime_seconds": number;
 "lifetime_limited_by_session"?: true;
}
export interface SqlAttemptReceipt {
 "result_id": string;
 "generation_id"?: string | null;
 "ordinal": number;
 "stage": string;
 "statement_sha256": string;
 "statement"?: string | null;
 "classification"?: string | null;
 "outcome": string;
 "executed": boolean;
 "snapshot_pins"?: Record<string,string>;
 "row_count"?: number | null;
 "truncated"?: boolean | null;
 "reason_code"?: string | null;
 "engine"?: string | null;
 "database"?: string | null;
 "catalog"?: string | null;
 "schema"?: string | null;
 "execution_kind"?: "imported_snapshot" | "computed" | null;
 "dataset_id"?: string | null;
 "native_dataset_id"?: string | null;
 "tables"?: Array<NativeTableSnapshot>;
}
export interface StagedFileReceipt {
 "receipt_id": string;
 "batch_id": string;
 "item_id": string;
 "sha256": string;
 "size_bytes": number;
 "status"?: "staged";
}
export interface StoredResult {
 "query_id": string;
 "asset_id": string;
 "revision": string;
 "row_count": number;
 "row_cap": number | null;
 "truncated": boolean | null;
 "completeness"?: "bounded" | "unknown";
 "byte_size": number;
 "columns"?: Array<ResultColumn>;
 "snapshot_ids"?: Array<string>;
 "snapshot_manifest_complete"?: boolean;
 "expires_at": string;
}
export interface StructuredEvidence {
 "kind"?: "structured_snapshot";
 "source": SourceReference;
 "basis"?: "direct" | "remembered_context";
}
export interface StructuredKnowledgeBounds {
 "top_k_schema": KnowledgeIntegerBounds;
 "top_k_examples": KnowledgeIntegerBounds;
 "top_k_metrics": KnowledgeIntegerBounds;
 "rrf_k": KnowledgeIntegerBounds;
 "generation_candidates": KnowledgeIntegerBounds;
 "max_refine_retries": KnowledgeIntegerBounds;
 "grounding_min_confidence": KnowledgeNumberBounds;
}
export interface StructuredKnowledgeCapabilities {
 "bounds": StructuredKnowledgeBounds;
}
export interface StructuredKnowledgeSettings {
 "top_k_schema": number;
 "top_k_examples": number;
 "top_k_metrics": number;
 "rrf_k": number;
 "generation_candidates": number;
 "max_refine_retries": number;
 "grounding_min_confidence": number;
}
export interface SystemArtifact {
 "component": "backend" | "documents" | "structured" | "storage" | "python-sdk" | "framework";
 "kind": "license" | "notice" | "sbom";
 "present"?: boolean | null;
 "sha256"?: string | null;
 "content_type"?: "text/plain" | "application/json" | null;
}
export interface SystemCapabilities {
 "knowledge_enabled": boolean;
 "mcp_enabled": boolean;
 "communications_enabled": boolean;
 "scheduled_consumers_enabled": boolean;
}
export interface SystemComponentVersion {
 "id": "backend" | "documents" | "structured" | "storage" | "python-sdk" | "framework";
 "distribution": "firefly-koinon" | "firefly-koinon-documents" | "firefly-koinon-structured" | "firefly-koinon-storage" | "firefly-koinon-sdk" | "pyfly";
 "version"?: string | null;
 "available": boolean;
}
export interface SystemInformation {
 "tenant_id": string;
 "checked_at": string;
 "product"?: "koinon";
 "components": Array<SystemComponentVersion>;
 "serving_role": "api" | "worker" | "unknown";
 "capabilities": SystemCapabilities;
 "limits": Array<SystemLimit>;
 "build_revision"?: string | null;
 "license_expression"?: "Apache-2.0";
 "copyright"?: "Copyright 2026 Firefly Software Foundation";
 "artifacts": Array<SystemArtifact>;
}
export interface SystemLimit {
 "id": "api_capacity" | "worker_capacity" | "worker_concurrency" | "max_index_workspaces" | "mcp_max_concurrency" | "mcp_max_request_bytes" | "mcp_max_response_bytes" | "ingestion_raw_max_bytes" | "ingestion_scratch_max_bytes" | "ingestion_child_rss_max_bytes";
 "value": number;
 "unit": "operations" | "bytes" | "workspaces";
 "scope": "process" | "file";
}
export interface TableColumnBindingPage {
 "manifest": TableCoordinateManifest;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
 "has_next": boolean;
 "has_previous": boolean;
 "items": Array<CoordinateColumnBinding>;
}
export interface TableCoordinateManifest {
 "dataset_id": string;
 "table_id": string;
 "native_dataset_id": string;
 "native_table_id": string;
 "snapshot_id": string;
 "status": "complete" | "partial" | "not_recorded";
 "index_base"?: number;
 "row_count"?: number | null;
 "column_count"?: number | null;
 "artifact_id"?: string | null;
 "run_id"?: string | null;
 "input_sha256"?: string | null;
 "mapping_sha256"?: string | null;
 "source_format"?: string | null;
 "source_variant"?: string | null;
 "row_kind"?: "record" | "sheet_row" | "json_array" | "jsonl_record" | "single_object" | null;
 "source_sheet"?: string | null;
 "source_path"?: Array<string | number>;
 "parser_decisions"?: Array<CoordinateParserDecision>;
 "dependencies"?: Array<CoordinateDependency>;
 "reason_code"?: string | null;
 "rejected_source_rows"?: Array<number>;
}
export interface TableCoordinateSelection {
 "manifest": TableCoordinateManifest;
 "items": Array<CoordinateSourceCell>;
}
export interface TableProvenance {
 "dataset_id": string;
 "table_id": string;
 "native_dataset_id": string;
 "native_table_id": string;
 "snapshot_id": string;
 "status": "recorded" | "not_recorded";
 "snapshot_status": "PARTIAL" | "READY" | "FAILED";
 "level": "file_section";
 "operation"?: "upload" | "replace" | "reingest" | null;
 "predecessor_snapshot_id"?: string | null;
 "artifact"?: ProvenanceArtifact | null;
 "sheet_or_json_path"?: string | null;
 "table_label"?: string | null;
 "parquet_sha256"?: string | null;
 "parquet_byte_size"?: number | null;
 "schema_sha256"?: string | null;
 "row_count"?: number | null;
 "actor"?: string | null;
 "recorded_at"?: string | null;
 "run_id"?: string | null;
 "reader_implementation"?: string | null;
 "reader_sha256"?: string | null;
 "parser_parameters"?: Record<string,Json> | null;
 "steps"?: Array<ProvenanceTransformStep>;
}
export interface TableRowRangePage {
 "manifest": TableCoordinateManifest;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
 "has_next": boolean;
 "has_previous": boolean;
 "items": Array<CoordinateRowRange>;
}
export interface TableSnapshotPage {
 "items": Array<TableSnapshotSummary>;
 "total": number;
 "page": number;
 "page_size": number;
 "pages": number;
 "has_next": boolean;
 "has_previous": boolean;
 "current_snapshot_id": string | null;
}
export interface TableSnapshotReadPage {
 "items": Array<TableSnapshotSummary>;
 "next_cursor": string | null;
 "total"?: null;
 "pages"?: null;
 "total_is_exact"?: false;
 "current_snapshot_id"?: string | null;
}
export interface TableSnapshotSummary {
 "dataset_id": string;
 "table_id": string;
 "native_dataset_id": string;
 "native_table_id": string;
 "snapshot_id": string;
 "status": "recorded" | "not_recorded";
 "snapshot_status": "PARTIAL" | "READY" | "FAILED";
 "level": "file_section";
 "operation"?: "upload" | "replace" | "reingest" | null;
 "predecessor_snapshot_id"?: string | null;
 "artifact"?: ProvenanceArtifact | null;
 "sheet_or_json_path"?: string | null;
 "table_label"?: string | null;
 "parquet_sha256"?: string | null;
 "parquet_byte_size"?: number | null;
 "schema_sha256"?: string | null;
 "row_count"?: number | null;
 "actor"?: string | null;
 "recorded_at"?: string | null;
}
export interface UploadFormat {
 "mode": "document" | "dataset";
 "extensions": Array<string>;
 "available": boolean;
 "reason"?: string | null;
}
export interface BatchQueryUsageSummary {
 "total_input_tokens"?: number;
 "total_output_tokens"?: number;
 "total_tokens"?: number;
 "total_cost_usd"?: number;
 "total_latency_ms"?: number;
 "by_agent"?: Array<BatchQueryAgentUsage>;
}
export interface UserStatementEvidence {
 "kind"?: "user_statement";
 "text": string;
 "sha256": string;
 "author_subject": string;
 "recorded_at": string;
 "authority"?: "user_authored";
}
export interface UserStatementOrigin {
 "kind": "user_statement";
}
export type VersionedExistingPolicyReviewInput = FolderExistingPolicyReviewInput | SourceExistingPolicyReviewInput;
export type VersionedMappingOutput = FolderMappingOutput | LegacyMappingOutput;
export type VersionedMappingValidationInput = FolderMappingValidationInput | SourceMappingValidationInput;
export interface WelcomeRecoveryAcknowledgement {
 "original_delivery_id": string;
 "delivery_id": string;
 "status": "queued" | "sending" | "sent" | "delivered" | "deferred" | "failed" | "suppressed" | "cancelled" | "unknown";
 "possible_original_late_arrival"?: true;
}
export interface WelcomeRecoveryInput {
 "expected_generation": number;
 "contact_id": string;
 "expected_contact_revision": number;
 "reason": "recipient_reported_not_received";
 "acknowledge_possible_duplicate": true;
}
export interface WorkspaceQueryAccess {
 "tenant_id": string;
 "workspace_id": string;
 "allow_direct_sql": boolean;
 "revision": number;
}
export interface WorkspaceQueryAccessInput {
 "allow_direct_sql": boolean;
 "expected_revision": number;
}
export type AttachmentStatus = AttachmentView["status"];
export type AttachmentKind = AttachmentView["kind"];
