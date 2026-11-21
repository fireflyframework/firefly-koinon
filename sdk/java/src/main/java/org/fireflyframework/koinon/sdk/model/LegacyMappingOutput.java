// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.Instant;



/** Typed canonical LegacyMappingOutput contract. */
public record LegacyMappingOutput(
    @JsonProperty("id") String id,
    @JsonProperty("revision") Long revision,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("policy_revision") Long policyRevision,
    @JsonProperty("latest_review_revision") Long latestReviewRevision,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("control_revision") Long controlRevision,
    @JsonProperty("connection_id") String connectionId,
    @JsonProperty("policy") MappingReviewInput policy,
    @JsonProperty("presentation") SourceMappingPresentation presentation,
    @JsonProperty("status") SourceMappingOutputStatus status,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("next_run_at") Instant nextRunAt,
    @JsonProperty("can_pause") Boolean canPause,
    @JsonProperty("can_resume") Boolean canResume,
    @JsonProperty("can_retire") Boolean canRetire,
    @JsonProperty("can_sync") Boolean canSync,
    @JsonProperty("operational") SourceMappingOperational operational,
    @JsonProperty("operational_unavailable_reason") SourceMappingOutputOperationalUnavailableReason operationalUnavailableReason,
    @JsonProperty("schema_version") Long schemaVersion,
    @JsonProperty("compatibility") LegacyMappingOutputCompatibility compatibility
) implements VersionedMappingOutput {

}
