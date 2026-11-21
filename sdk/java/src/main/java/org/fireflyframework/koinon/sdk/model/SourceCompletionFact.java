// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.Instant;



/** Typed canonical SourceCompletionFact contract. */
public record SourceCompletionFact(
    @JsonProperty("run_id") String runId,
    @JsonProperty("policy_revision") Long policyRevision,
    @JsonProperty("finished_at") Instant finishedAt,
    @JsonProperty("outcome") SourceCompletionFactOutcome outcome
) {

}
