// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical SourceExcludedItem contract. */
public record SourceExcludedItem(
    @JsonProperty("item_id") String itemId,
    @JsonProperty("name") String name,
    @JsonProperty("kind") SourceExcludedItemKind kind,
    @JsonProperty("relative_path") List<String> relativePath
) {
    public SourceExcludedItem {
        relativePath=relativePath==null?null:List.copyOf(relativePath);
    }

}
