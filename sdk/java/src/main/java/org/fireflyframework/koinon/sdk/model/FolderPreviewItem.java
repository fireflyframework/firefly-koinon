// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical FolderPreviewItem contract. */
public record FolderPreviewItem(
    @JsonProperty("item_id") String itemId,
    @JsonProperty("name") String name,
    @JsonProperty("kind") String kind,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("version") String version,
    @JsonProperty("filename") String filename,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("export_mime") String exportMime,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("reason") String reason,
    @JsonProperty("ancestry") List<String> ancestry,
    @JsonProperty("relative_path") List<String> relativePath,
    @JsonProperty("destination_relative_path") List<String> destinationRelativePath,
    @JsonProperty("collision") SourceMappingValidationItemCollision collision,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("size_bytes") Long sizeBytes,
    @JsonProperty("action") SourceMappingValidationItemAction action,
    @JsonProperty("resolved_mode") AddKnowledgeMode resolvedMode,
    @JsonProperty("resolved_format") String resolvedFormat,
    @JsonProperty("processing_revision") String processingRevision
) {
    public FolderPreviewItem {
        ancestry=ancestry==null?null:List.copyOf(ancestry);
        relativePath=relativePath==null?null:List.copyOf(relativePath);
        destinationRelativePath=destinationRelativePath==null?null:List.copyOf(destinationRelativePath);
    }

}
