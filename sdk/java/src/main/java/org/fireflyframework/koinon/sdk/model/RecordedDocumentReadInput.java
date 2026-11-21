// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import com.fasterxml.jackson.databind.JsonNode;



/** Typed canonical RecordedDocumentReadInput contract. */
public record RecordedDocumentReadInput(
    @JsonProperty("source_reference_id") String sourceReferenceId,
    @JsonProperty("context") JsonNode context
) {
    public RecordedDocumentReadInput {
        context=ModelValues.json(context);
    }
    @Override public JsonNode context(){return ModelValues.json(context);}
    public static RecordedDocumentReadInput empty(){return new RecordedDocumentReadInput(null,null);}
    public RecordedDocumentReadInput withSourceReferenceId(String value){return new RecordedDocumentReadInput(value,context);}
    public RecordedDocumentReadInput withContext(JsonNode value){return new RecordedDocumentReadInput(sourceReferenceId,value);}
}
