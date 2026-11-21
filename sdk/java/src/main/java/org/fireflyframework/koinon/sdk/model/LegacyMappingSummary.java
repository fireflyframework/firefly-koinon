// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.Instant;



/** Typed canonical LegacyMappingSummary contract. */
public record LegacyMappingSummary(
    @JsonProperty("id") String id,
    @JsonProperty("status") SourceMappingOutputStatus status,
    @JsonProperty("connection_id") String connectionId,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("policy_revision") Long policyRevision,
    @JsonProperty("latest_review_revision") Long latestReviewRevision,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("control_revision") Long controlRevision,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("next_run_at") Instant nextRunAt,
    @JsonProperty("presentation") SourceMappingPresentation presentation,
    @JsonProperty("operational") SourceMappingOperational operational,
    @JsonProperty("operational_unavailable_reason") SourceMappingOutputOperationalUnavailableReason operationalUnavailableReason,
    @JsonProperty("schema_version") Long schemaVersion,
    @JsonProperty("compatibility") LegacyMappingOutputCompatibility compatibility,
    @JsonProperty("policy") MappingReviewInput policy
) implements VersionedMappingSummary {

}
