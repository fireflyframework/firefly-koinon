// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical SourcePreparationPage contract. */
public record SourcePreparationPage(
    @JsonProperty("items") List<SourcePreparationSummary> items,
    @JsonProperty("next_cursor") String nextCursor,
    @JsonProperty("limits") SourcePreparationLimits limits
) {
    public SourcePreparationPage {
        items=items==null?null:List.copyOf(items);
    }

}
