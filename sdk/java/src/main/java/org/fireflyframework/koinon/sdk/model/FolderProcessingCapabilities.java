// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical FolderProcessingCapabilities contract. */
public record FolderProcessingCapabilities(
    @JsonProperty("routing_revision") String routingRevision,
    @JsonProperty("routes") List<FileProcessingRoute> routes,
    @JsonProperty("processing") List<SourceProcessingPresentation> processing,
    @JsonProperty("exports") List<FileExportRoute> exports
) {
    public FolderProcessingCapabilities {
        routes=routes==null?null:List.copyOf(routes);
        processing=processing==null?null:List.copyOf(processing);
        exports=exports==null?null:List.copyOf(exports);
    }

}
