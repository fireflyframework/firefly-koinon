// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.Instant;



/** Typed canonical FolderFilePublication contract. */
public record FolderFilePublication(
    @JsonProperty("remote_version") String remoteVersion,
    @JsonProperty("published_at") Instant publishedAt,
    @JsonProperty("searchable") Boolean searchable
) {

}
