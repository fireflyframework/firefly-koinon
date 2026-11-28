// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical RecordedConversationContext contract. */
public record RecordedConversationContext(
    @JsonProperty("message_ids") List<String> messageIds,
    @JsonProperty("kind") ConversationExportInputKind kind,
    @JsonProperty("thread_id") String threadId,
    @JsonProperty("expected_manifest_revision") String expectedManifestRevision
) {
    public RecordedConversationContext {
        messageIds=messageIds==null?null:List.copyOf(messageIds);
    }

    public static RecordedConversationContext empty(){return new RecordedConversationContext(null,null,null,null);}
    public RecordedConversationContext withMessageIds(List<String> value){return new RecordedConversationContext(value,kind,threadId,expectedManifestRevision);}
    public RecordedConversationContext withKind(ConversationExportInputKind value){return new RecordedConversationContext(messageIds,value,threadId,expectedManifestRevision);}
    public RecordedConversationContext withThreadId(String value){return new RecordedConversationContext(messageIds,kind,value,expectedManifestRevision);}
    public RecordedConversationContext withExpectedManifestRevision(String value){return new RecordedConversationContext(messageIds,kind,threadId,value);}
}
