// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;



/** Typed canonical SourceProcessingLimits contract. */
public record SourceProcessingLimits(
    @JsonProperty("max_file_bytes") Long maxFileBytes,
    @JsonProperty("max_batch_bytes") Long maxBatchBytes,
    @JsonProperty("max_expanded_bytes") Long maxExpandedBytes,
    @JsonProperty("max_processing_seconds") Long maxProcessingSeconds,
    @JsonProperty("max_text_bytes") Long maxTextBytes,
    @JsonProperty("max_chunks") Long maxChunks
) {

}
