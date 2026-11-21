// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical FolderValidationItemPage contract. */
public record FolderValidationItemPage(
    @JsonProperty("validation_id") String validationId,
    @JsonProperty("revision") Long revision,
    @JsonProperty("items") List<FolderValidationItem> items,
    @JsonProperty("visible_count") Long visibleCount,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("next_cursor") String nextCursor,
    @JsonProperty("total") Long total
) {
    public FolderValidationItemPage {
        items=items==null?null:List.copyOf(items);
    }

}
