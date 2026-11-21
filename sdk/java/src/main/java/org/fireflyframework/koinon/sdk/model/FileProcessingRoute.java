// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;



/** Typed canonical FileProcessingRoute contract. */
public record FileProcessingRoute(
    @JsonProperty("format") String format,
    @JsonProperty("mode") AddKnowledgeMode mode,
    @JsonProperty("processor_revision") String processorRevision
) {

    public static FileProcessingRoute empty(){return new FileProcessingRoute(null,null,null);}
    public FileProcessingRoute withFormat(String value){return new FileProcessingRoute(value,mode,processorRevision);}
    public FileProcessingRoute withMode(AddKnowledgeMode value){return new FileProcessingRoute(format,value,processorRevision);}
    public FileProcessingRoute withProcessorRevision(String value){return new FileProcessingRoute(format,mode,value);}
}
