// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.Instant;



/** Typed canonical FolderUpgradeOutput contract. */
public record FolderUpgradeOutput(
    @JsonProperty("operation_id") String operationId,
    @JsonProperty("state") FolderUpgradeOutputState state,
    @JsonProperty("total") Long total,
    @JsonProperty("verified") Long verified,
    @JsonProperty("failed") Long failed,
    @JsonProperty("sealed") Boolean sealed,
    @JsonProperty("updated_at") Instant updatedAt,
    @JsonProperty("expires_at") Instant expiresAt,
    @JsonProperty("issue") String issue,
    @JsonProperty("object_id") String objectId,
    @JsonProperty("retry_after") Long retryAfter
) {

}
