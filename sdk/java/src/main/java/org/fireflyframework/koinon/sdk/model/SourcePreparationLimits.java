// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;



/** Typed canonical SourcePreparationLimits contract. */
public record SourcePreparationLimits(
    @JsonProperty("max_active_per_owner") Long maxActivePerOwner,
    @JsonProperty("max_scan_items") Long maxScanItems,
    @JsonProperty("max_lifetime_seconds") Long maxLifetimeSeconds,
    @JsonProperty("lifetime_limited_by_session") Boolean lifetimeLimitedBySession
) {

}
