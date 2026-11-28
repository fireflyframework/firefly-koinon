// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.Instant;



/** Typed canonical SourceRunReference contract. */
public record SourceRunReference(
    @JsonProperty("id") String id,
    @JsonProperty("status") SourceRunOutputStatus status,
    @JsonProperty("created_at") Instant createdAt,
    @JsonProperty("finished_at") Instant finishedAt,
    @JsonProperty("policy_revision") Long policyRevision,
    @JsonProperty("completion_outcome") SourceCompletionFactOutcome completionOutcome
) {

}
