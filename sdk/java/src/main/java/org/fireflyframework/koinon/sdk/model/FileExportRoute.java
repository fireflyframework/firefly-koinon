// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;



/** Typed canonical FileExportRoute contract. */
public record FileExportRoute(
    @JsonProperty("source_mime") String sourceMime,
    @JsonProperty("export_mime") String exportMime,
    @JsonProperty("format") String format,
    @JsonProperty("mode") AddKnowledgeMode mode
) {

    public static FileExportRoute empty(){return new FileExportRoute(null,null,null,null);}
    public FileExportRoute withSourceMime(String value){return new FileExportRoute(value,exportMime,format,mode);}
    public FileExportRoute withExportMime(String value){return new FileExportRoute(sourceMime,value,format,mode);}
    public FileExportRoute withFormat(String value){return new FileExportRoute(sourceMime,exportMime,value,mode);}
    public FileExportRoute withMode(AddKnowledgeMode value){return new FileExportRoute(sourceMime,exportMime,format,value);}
}
