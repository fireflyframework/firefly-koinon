// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical SourceProcessingPresentation contract. */
public record SourceProcessingPresentation(
    @JsonProperty("authority") SourceProcessingPresentationAuthority authority,
    @JsonProperty("revision") String revision,
    @JsonProperty("mode") AddKnowledgeMode mode,
    @JsonProperty("available") Boolean available,
    @JsonProperty("formats") List<String> formats,
    @JsonProperty("limits") SourceProcessingLimits limits
) {
    public SourceProcessingPresentation {
        formats=formats==null?null:List.copyOf(formats);
    }

}
