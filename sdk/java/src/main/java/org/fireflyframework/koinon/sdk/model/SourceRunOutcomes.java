// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.Instant;



/** Typed canonical SourceRunOutcomes contract. */
public record SourceRunOutcomes(
    @JsonProperty("scope") SourceRunOutcomesScope scope,
    @JsonProperty("observed_at") Instant observedAt,
    @JsonProperty("complete") Boolean complete,
    @JsonProperty("total") Long total,
    @JsonProperty("waiting") Long waiting,
    @JsonProperty("processing") Long processing,
    @JsonProperty("searchable_files") Long searchableFiles,
    @JsonProperty("synchronized_folders") Long synchronizedFolders,
    @JsonProperty("skipped") Long skipped,
    @JsonProperty("retired") Long retired,
    @JsonProperty("conflicted") Long conflicted,
    @JsonProperty("failed") Long failed,
    @JsonProperty("indeterminate") Long indeterminate
) {

}
