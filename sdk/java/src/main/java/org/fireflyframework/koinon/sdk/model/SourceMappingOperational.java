// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.Instant;



/** Typed canonical SourceMappingOperational contract. */
public record SourceMappingOperational(
    @JsonProperty("observed_at") Instant observedAt,
    @JsonProperty("policy_revision") Long policyRevision,
    @JsonProperty("current_run") SourceRunReference currentRun,
    @JsonProperty("latest_run") SourceRunReference latestRun,
    @JsonProperty("last_complete_check") SourceCheckFact lastCompleteCheck,
    @JsonProperty("last_successful_sync") SourceCompletionFact lastSuccessfulSync,
    @JsonProperty("next_check_at") Instant nextCheckAt,
    @JsonProperty("schedule_state") SourceMappingOperationalScheduleState scheduleState,
    @JsonProperty("dispatch_retry_not_before") Instant dispatchRetryNotBefore,
    @JsonProperty("status_reason") SourceMappingOperationalStatusReason statusReason
) {

}
