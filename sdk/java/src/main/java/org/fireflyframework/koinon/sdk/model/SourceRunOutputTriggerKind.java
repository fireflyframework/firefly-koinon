// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonCreator;
import com.fasterxml.jackson.annotation.JsonValue;



public enum SourceRunOutputTriggerKind {
    MANUAL("manual"),
    INTERVAL("interval"),
    CALENDAR("calendar"),
    RETRY("retry"),
    UNKNOWN("unknown");
    private final String value;
    SourceRunOutputTriggerKind(String value){this.value=value;}
    @JsonValue public String value(){return value;}
    @JsonCreator public static SourceRunOutputTriggerKind from(String value){for(var candidate:values())if(candidate.value.equals(value))return candidate;throw new IllegalArgumentException("Unknown SourceRunOutputTriggerKind value: "+value);}
}
