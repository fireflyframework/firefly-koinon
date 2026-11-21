// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;



/** Typed canonical RecordedRunContext contract. */
public record RecordedRunContext(
    @JsonProperty("kind") RecordedRunContextKind kind,
    @JsonProperty("run_id") String runId,
    @JsonProperty("message_id") String messageId
) {

    public static RecordedRunContext empty(){return new RecordedRunContext(null,null,null);}
    public RecordedRunContext withKind(RecordedRunContextKind value){return new RecordedRunContext(value,runId,messageId);}
    public RecordedRunContext withRunId(String value){return new RecordedRunContext(kind,value,messageId);}
    public RecordedRunContext withMessageId(String value){return new RecordedRunContext(kind,runId,value);}
}
