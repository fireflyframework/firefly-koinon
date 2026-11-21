// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.Instant;



/** Typed canonical NativeFailureProof contract. */
public record NativeFailureProof(
    @JsonProperty("version_id") String versionId,
    @JsonProperty("event_id") String eventId,
    @JsonProperty("failed_at") Instant failedAt,
    @JsonProperty("attempt") Integer attempt,
    @JsonProperty("attempt_started_at") Instant attemptStartedAt
) {

    public static NativeFailureProof empty(){return new NativeFailureProof(null,null,null,null,null);}
    public NativeFailureProof withVersionId(String value){return new NativeFailureProof(value,eventId,failedAt,attempt,attemptStartedAt);}
    public NativeFailureProof withEventId(String value){return new NativeFailureProof(versionId,value,failedAt,attempt,attemptStartedAt);}
    public NativeFailureProof withFailedAt(Instant value){return new NativeFailureProof(versionId,eventId,value,attempt,attemptStartedAt);}
    public NativeFailureProof withAttempt(Integer value){return new NativeFailureProof(versionId,eventId,failedAt,value,attemptStartedAt);}
    public NativeFailureProof withAttemptStartedAt(Instant value){return new NativeFailureProof(versionId,eventId,failedAt,attempt,value);}
}
