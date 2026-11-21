// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;
import java.util.Map;



/** Typed canonical AcceptedFolderProcessingPolicy contract. */
public record AcceptedFolderProcessingPolicy(
    @JsonProperty("kind") AcceptedFolderProcessingPolicyKind kind,
    @JsonProperty("routing_revision") String routingRevision,
    @JsonProperty("included_formats") List<String> includedFormats,
    @JsonProperty("available_formats") List<String> availableFormats,
    @JsonProperty("routes") List<FileProcessingRoute> routes,
    @JsonProperty("exports") List<FileExportRoute> exports,
    @JsonProperty("processor_revisions") Map<String,String> processorRevisions,
    @JsonProperty("processing_revision") String processingRevision
) {
    public AcceptedFolderProcessingPolicy {
        includedFormats=includedFormats==null?null:List.copyOf(includedFormats);
        availableFormats=availableFormats==null?null:List.copyOf(availableFormats);
        routes=routes==null?null:List.copyOf(routes);
        exports=exports==null?null:List.copyOf(exports);
        processorRevisions=processorRevisions==null?null:Map.copyOf(processorRevisions);
    }

    public static AcceptedFolderProcessingPolicy empty(){return new AcceptedFolderProcessingPolicy(null,null,null,null,null,null,null,null);}
    public AcceptedFolderProcessingPolicy withKind(AcceptedFolderProcessingPolicyKind value){return new AcceptedFolderProcessingPolicy(value,routingRevision,includedFormats,availableFormats,routes,exports,processorRevisions,processingRevision);}
    public AcceptedFolderProcessingPolicy withRoutingRevision(String value){return new AcceptedFolderProcessingPolicy(kind,value,includedFormats,availableFormats,routes,exports,processorRevisions,processingRevision);}
    public AcceptedFolderProcessingPolicy withIncludedFormats(List<String> value){return new AcceptedFolderProcessingPolicy(kind,routingRevision,value,availableFormats,routes,exports,processorRevisions,processingRevision);}
    public AcceptedFolderProcessingPolicy withAvailableFormats(List<String> value){return new AcceptedFolderProcessingPolicy(kind,routingRevision,includedFormats,value,routes,exports,processorRevisions,processingRevision);}
    public AcceptedFolderProcessingPolicy withRoutes(List<FileProcessingRoute> value){return new AcceptedFolderProcessingPolicy(kind,routingRevision,includedFormats,availableFormats,value,exports,processorRevisions,processingRevision);}
    public AcceptedFolderProcessingPolicy withExports(List<FileExportRoute> value){return new AcceptedFolderProcessingPolicy(kind,routingRevision,includedFormats,availableFormats,routes,value,processorRevisions,processingRevision);}
    public AcceptedFolderProcessingPolicy withProcessorRevisions(Map<String,String> value){return new AcceptedFolderProcessingPolicy(kind,routingRevision,includedFormats,availableFormats,routes,exports,value,processingRevision);}
    public AcceptedFolderProcessingPolicy withProcessingRevision(String value){return new AcceptedFolderProcessingPolicy(kind,routingRevision,includedFormats,availableFormats,routes,exports,processorRevisions,value);}
}
