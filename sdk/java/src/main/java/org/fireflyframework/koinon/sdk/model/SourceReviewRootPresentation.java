// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical SourceReviewRootPresentation contract. */
public record SourceReviewRootPresentation(
    @JsonProperty("name") String name,
    @JsonProperty("relative_path") List<String> relativePath,
    @JsonProperty("item_id") String itemId,
    @JsonProperty("kind") SourceReviewPageRootKind kind
) {
    public SourceReviewRootPresentation {
        relativePath=relativePath==null?null:List.copyOf(relativePath);
    }

}
