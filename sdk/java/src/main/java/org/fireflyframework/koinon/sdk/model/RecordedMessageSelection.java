// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical RecordedMessageSelection contract. */
public record RecordedMessageSelection(
    @JsonProperty("message_ids") List<String> messageIds
) {
    public RecordedMessageSelection {
        messageIds=messageIds==null?null:List.copyOf(messageIds);
    }

    public static RecordedMessageSelection empty(){return new RecordedMessageSelection(null);}
    public RecordedMessageSelection withMessageIds(List<String> value){return new RecordedMessageSelection(value);}
}
