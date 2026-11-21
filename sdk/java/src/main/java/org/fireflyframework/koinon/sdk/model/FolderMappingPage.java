// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical FolderMappingPage contract. */
public record FolderMappingPage(
    @JsonProperty("items") List<VersionedMappingSummary> items,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("next_cursor") String nextCursor
) {
    public FolderMappingPage {
        items=items==null?null:List.copyOf(items);
    }

}
