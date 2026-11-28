// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonCreator;
import com.fasterxml.jackson.annotation.JsonValue;



public enum SourceMappingOperationalScheduleState {
    MANUAL("manual"),
    SCHEDULED("scheduled"),
    PAUSED("paused"),
    RETIRED("retired"),
    RECONNECT_REQUIRED("reconnect_required"),
    UNSTARTED("unstarted");
    private final String value;
    SourceMappingOperationalScheduleState(String value){this.value=value;}
    @JsonValue public String value(){return value;}
    @JsonCreator public static SourceMappingOperationalScheduleState from(String value){for(var candidate:values())if(candidate.value.equals(value))return candidate;throw new IllegalArgumentException("Unknown SourceMappingOperationalScheduleState value: "+value);}
}
