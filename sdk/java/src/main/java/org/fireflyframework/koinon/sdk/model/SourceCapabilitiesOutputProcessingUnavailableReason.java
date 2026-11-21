// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonCreator;
import com.fasterxml.jackson.annotation.JsonValue;



public enum SourceCapabilitiesOutputProcessingUnavailableReason {
    NOT_CONFIGURED("not_configured"),
    UNAVAILABLE("unavailable");
    private final String value;
    SourceCapabilitiesOutputProcessingUnavailableReason(String value){this.value=value;}
    @JsonValue public String value(){return value;}
    @JsonCreator public static SourceCapabilitiesOutputProcessingUnavailableReason from(String value){for(var candidate:values())if(candidate.value.equals(value))return candidate;throw new IllegalArgumentException("Unknown SourceCapabilitiesOutputProcessingUnavailableReason value: "+value);}
}
