// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.Instant;



/** Typed canonical SourcePreparationSummary contract. */
public record SourcePreparationSummary(
    @JsonProperty("validation_id") String validationId,
    @JsonProperty("revision") Long revision,
    @JsonProperty("state") SourceMappingValidationOutputState state,
    @JsonProperty("created_at") Instant createdAt,
    @JsonProperty("expires_at") Instant expiresAt,
    @JsonProperty("can_resume") Boolean canResume,
    @JsonProperty("can_abandon") Boolean canAbandon,
    @JsonProperty("same_session") Boolean sameSession,
    @JsonProperty("recovery_reason") SourcePreparationSummaryRecoveryReason recoveryReason
) {

}
