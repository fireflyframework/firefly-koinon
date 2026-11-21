// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical FolderProcessingPolicyInput contract. */
public record FolderProcessingPolicyInput(
    @JsonProperty("kind") AcceptedFolderProcessingPolicyKind kind,
    @JsonProperty("routing_revision") String routingRevision,
    @JsonProperty("included_formats") List<String> includedFormats
) {
    public FolderProcessingPolicyInput {
        includedFormats=includedFormats==null?null:List.copyOf(includedFormats);
    }

    public static FolderProcessingPolicyInput empty(){return new FolderProcessingPolicyInput(null,null,null);}
    public FolderProcessingPolicyInput withKind(AcceptedFolderProcessingPolicyKind value){return new FolderProcessingPolicyInput(value,routingRevision,includedFormats);}
    public FolderProcessingPolicyInput withRoutingRevision(String value){return new FolderProcessingPolicyInput(kind,value,includedFormats);}
    public FolderProcessingPolicyInput withIncludedFormats(List<String> value){return new FolderProcessingPolicyInput(kind,routingRevision,value);}
}
