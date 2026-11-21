// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;



/** Typed canonical FolderUpgradeItem contract. */
public record FolderUpgradeItem(
    @JsonProperty("state") FolderUpgradeItemState state,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("object_id") String objectId
) {

}
