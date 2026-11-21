// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonCreator;
import com.fasterxml.jackson.annotation.JsonValue;



public enum SourceMappingOperationalStatusReason {
    REQUIRES_ATTENTION("requires_attention"),
    RECONNECT_REQUIRED("reconnect_required"),
    DISPATCH_DELAYED("dispatch_delayed"),
    UNKNOWN_OUTCOME("unknown_outcome");
    private final String value;
    SourceMappingOperationalStatusReason(String value){this.value=value;}
    @JsonValue public String value(){return value;}
    @JsonCreator public static SourceMappingOperationalStatusReason from(String value){for(var candidate:values())if(candidate.value.equals(value))return candidate;throw new IllegalArgumentException("Unknown SourceMappingOperationalStatusReason value: "+value);}
}
