// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical RecordedShareContext contract. */
public record RecordedShareContext(
    @JsonProperty("message_ids") List<String> messageIds,
    @JsonProperty("kind") RecordedShareContextKind kind,
    @JsonProperty("share_id") String shareId,
    @JsonProperty("expected_revision") String expectedRevision,
    @JsonProperty("reader_source_connections") JsonField<List<ReaderSourceSelection>> readerSourceConnections
) {
    public RecordedShareContext {
        messageIds=messageIds==null?null:List.copyOf(messageIds);
    }

    public static RecordedShareContext empty(){return new RecordedShareContext(null,null,null,null,null);}
    public RecordedShareContext withMessageIds(List<String> value){return new RecordedShareContext(value,kind,shareId,expectedRevision,readerSourceConnections);}
    public RecordedShareContext withKind(RecordedShareContextKind value){return new RecordedShareContext(messageIds,value,shareId,expectedRevision,readerSourceConnections);}
    public RecordedShareContext withShareId(String value){return new RecordedShareContext(messageIds,kind,value,expectedRevision,readerSourceConnections);}
    public RecordedShareContext withExpectedRevision(String value){return new RecordedShareContext(messageIds,kind,shareId,value,readerSourceConnections);}
    public RecordedShareContext withReaderSourceConnections(List<ReaderSourceSelection> value){return new RecordedShareContext(messageIds,kind,shareId,expectedRevision,JsonField.of(value));}
    public RecordedShareContext clearReaderSourceConnections(){return new RecordedShareContext(messageIds,kind,shareId,expectedRevision,JsonField.clear());}
    public RecordedShareContext omitReaderSourceConnections(){return new RecordedShareContext(messageIds,kind,shareId,expectedRevision,null);}
}
