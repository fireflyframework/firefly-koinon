// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.Instant;



/** Typed canonical SourceCheckFact contract. */
public record SourceCheckFact(
    @JsonProperty("run_id") String runId,
    @JsonProperty("policy_revision") Long policyRevision,
    @JsonProperty("checked_at") Instant checkedAt,
    @JsonProperty("kind") SourceCheckFactKind kind
) {

}
