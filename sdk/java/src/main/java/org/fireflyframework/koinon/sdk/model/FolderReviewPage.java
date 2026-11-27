// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.Instant;
import java.util.List;



/** Typed canonical FolderReviewPage contract. */
public record FolderReviewPage(
    @JsonProperty("review_id") String reviewId,
    @JsonProperty("normalized_policy") VersionedMappingPolicy normalizedPolicy,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("next_occurrence_at") Instant nextOccurrenceAt,
    @JsonProperty("validation_id") String validationId,
    @JsonProperty("root_kind") SourceReviewPageRootKind rootKind,
    @JsonProperty("policy_revision") Long policyRevision,
    @JsonProperty("review_digest") String reviewDigest,
    @JsonProperty("expires_at") Instant expiresAt,
    @JsonProperty("items") List<FolderPreviewItem> items,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("next_cursor") String nextCursor,
    @JsonProperty("enumeration_complete") Boolean enumerationComplete,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("total") Long total,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("observed_count") Long observedCount,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("known_bytes") Long knownBytes,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("unknown_size_count") Long unknownSizeCount,
    @JsonProperty("can_apply") Boolean canApply,
    @JsonProperty("destination") SourceDestinationPresentation destination,
    @JsonProperty("processing") List<SourceProcessingPresentation> processing,
    @JsonProperty("processing_unavailable_reason") SourceCapabilitiesOutputProcessingUnavailableReason processingUnavailableReason,
    @JsonProperty("missing_processing_roles") List<FolderReviewPageMissingProcessingRoles> missingProcessingRoles,
    @JsonProperty("source_root") SourceReviewRootPresentation sourceRoot
) {
    public FolderReviewPage(String reviewId, VersionedMappingPolicy normalizedPolicy, Instant nextOccurrenceAt, String validationId, SourceReviewPageRootKind rootKind, Long policyRevision, String reviewDigest, Instant expiresAt, List<FolderPreviewItem> items, String nextCursor, Boolean enumerationComplete, Long total, Long observedCount, Long knownBytes, Long unknownSizeCount, Boolean canApply, SourceDestinationPresentation destination, List<SourceProcessingPresentation> processing, SourceCapabilitiesOutputProcessingUnavailableReason processingUnavailableReason, SourceReviewRootPresentation sourceRoot){this(reviewId,normalizedPolicy,nextOccurrenceAt,validationId,rootKind,policyRevision,reviewDigest,expiresAt,items,nextCursor,enumerationComplete,total,observedCount,knownBytes,unknownSizeCount,canApply,destination,processing,processingUnavailableReason,List.of(),sourceRoot);}
    public FolderReviewPage {
        items=items==null?null:List.copyOf(items);
        processing=processing==null?null:List.copyOf(processing);
        missingProcessingRoles=missingProcessingRoles==null?List.of():List.copyOf(missingProcessingRoles);
    }

}
