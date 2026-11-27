// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
export interface Destination {
  workspace_id: string;
  project_id: string;
  parent_id: string;
}
export interface DestinationPresentation {
  segments: { id: string; kind: string; name: string }[];
}
export type SourceSchedule =
  | { kind: 'manual' }
  | { kind: 'interval'; seconds: number }
  | { kind: 'calendar'; timezone: string; time: string; weekdays: number[] };
import type {
  ReplacementResolutionInput,
  AcceptedFolderProcessingPolicy,
  FolderProcessingPolicyInput,
  FolderReviewPage,
  SourceReviewRootPresentation,
  SourceMappingOperational,
} from '@fireflyframework/koinon-sdk';
interface PolicySelection {
  replacement_resolutions?: ReplacementResolutionInput[];
  connection_id: string;
  drive_id: string;
  root_id: string;
  destination: Destination;
  recursive: boolean;
  removal_policy: 'retire' | 'pause_for_review';
  hierarchy: 'preserve' | 'flatten';
  excluded_ids: string[];
  schedule: SourceSchedule;
}
export interface LegacyMappingPolicy extends PolicySelection {
  schema_version: 1;
  mode: 'document' | 'dataset';
  formats: string[];
}
export interface FolderMappingPolicy extends PolicySelection {
  schema_version: 2;
  source_kind: 'folder';
  processing_policy: FolderProcessingPolicyInput & Partial<AcceptedFolderProcessingPolicy>;
}
export type MappingPolicy = LegacyMappingPolicy | FolderMappingPolicy;
export function policyFormats(policy: MappingPolicy): string[] {
  return policy.schema_version === 2 ? policy.processing_policy.included_formats : policy.formats;
}
export interface MappingPresentation {
  source_root: { name: string; relative_path: string[] } | null;
  destination: DestinationPresentation | null;
  unavailable_reason: 'access_denied' | 'reconnect_required' | 'unavailable' | null;
}
export interface MappingSummary {
  policy?: MappingPolicy;
  operational?: SourceMappingOperational | null;
  operational_unavailable_reason?: 'access_denied' | 'reconnect_required' | 'unavailable' | null;
  id: string;
  status: 'reviewed' | 'active' | 'paused' | 'reconnect_required' | 'retired';
  connection_id: string;
  policy_revision: number | null;
  latest_review_revision: number;
  control_revision: number | null;
  next_run_at: string | null;
  presentation: MappingPresentation;
}
export interface SourceMapping extends MappingSummary {
  compatibility?: 'legacy_file' | 'legacy_single_mode';
  revision: number;
  policy: MappingPolicy;
  can_pause: boolean;
  can_resume: boolean;
  can_retire: boolean;
  can_sync: boolean;
}
export interface CursorPage<T> {
  items: T[];
  next_cursor: string | null;
}
export interface PolicyReceipt {
  operation_id: string;
  receipt_id: string;
  action: 'review' | 'apply';
  mapping_id: string;
  policy_id: string;
  expected_policy_revision: number | null;
  result_policy_revision: number;
  review_digest: string;
  review_expires_at: string;
  disposition: 'reviewed' | 'accepted';
}
export interface PreviewItem {
  reason_code?: string | null;
  item_id: string;
  name: string;
  kind: string;
  version: string | null;
  filename: string;
  reason: string | null;
  resolved_mode?: 'document' | 'dataset' | null;
  resolved_format?: string | null;
  export_mime?: string | null;
  ancestry: string[];
  relative_path: string[];
  size_bytes: number | null;
  action: 'create' | 'replace' | 'move' | 'skip' | 'conflict' | 'retire';
  destination_relative_path: string[];
  collision: 'none' | 'source_name' | 'destination_name' | 'local_edit';
}
export interface ReviewPage
  extends
    CursorPage<PreviewItem>,
    Pick<FolderReviewPage, 'processing_unavailable_reason' | 'missing_processing_roles'> {
  source_root?: SourceReviewRootPresentation | null;
  review_id: string;
  normalized_policy: MappingPolicy;
  next_occurrence_at: string | null;
  validation_id?: string | null;
  root_kind?: 'file' | 'folder';
  policy_revision: number;
  review_digest: string;
  expires_at: string;
  enumeration_complete: boolean;
  total: number | null;
  observed_count: number | null;
  known_bytes: number | null;
  unknown_size_count: number | null;
  can_apply: boolean;
  destination: DestinationPresentation;
}
export interface ControlReceipt {
  operation_id: string;
  receipt_id: string;
  action: 'sync' | 'pause' | 'resume' | 'cancel' | 'retry' | 'retire';
  control_revision: number;
  run_id: string | null;
  disposition: 'queued' | 'paused' | 'active' | 'stopping' | 'reconciling' | 'retired';
}

export interface FolderUpgradeStatus {
  operation_id: string;
  state:
    | 'enumerating'
    | 'verifying'
    | 'ready'
    | 'applied'
    | 'needs_review'
    | 'access_required'
    | 'canceled'
    | 'expired';
  total: number;
  verified: number;
  retry_after?: number | null;
  failed: number;
  sealed: boolean;
  updated_at: string;
  expires_at: string;
}

export interface FolderUpgradeItem {
  state:
    | 'pending'
    | 'checking'
    | 'retrying'
    | 'verified'
    | 'stopped'
    | 'access_required'
    | 'needs_review'
    | 'expired'
    | 'canceled';
  object_id: string | null;
}
