// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.Instant;
import java.util.List;



/** Typed canonical FolderRunItem contract. */
public record FolderRunItem(
    @JsonProperty("id") String id,
    @JsonProperty("object_id") String objectId,
    @JsonProperty("generation") Long generation,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("remote_version") String remoteVersion,
    @JsonProperty("kind") SourceRunItemKind kind,
    @JsonProperty("name") String name,
    @JsonProperty("relative_path") List<String> relativePath,
    @JsonProperty("status") SourceRunItemStatus status,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("error_code") String errorCode,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("source_id") String sourceId,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("asset_id") String assetId,
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.ALWAYS) @JsonProperty("attempt_id") String attemptId,
    @JsonProperty("updated_at") Instant updatedAt,
    @JsonProperty("last_publication") FolderFilePublication lastPublication,
    @JsonProperty("resolved_mode") AddKnowledgeMode resolvedMode,
    @JsonProperty("resolved_format") String resolvedFormat,
    @JsonProperty("processing_revision") String processingRevision,
    @JsonProperty("export_mime") String exportMime
) {
    public FolderRunItem {
        relativePath=relativePath==null?null:List.copyOf(relativePath);
    }

}
