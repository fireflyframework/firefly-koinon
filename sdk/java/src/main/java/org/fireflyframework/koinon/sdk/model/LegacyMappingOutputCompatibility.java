// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonCreator;
import com.fasterxml.jackson.annotation.JsonValue;



public enum LegacyMappingOutputCompatibility {
    LEGACY_FILE("legacy_file"),
    LEGACY_SINGLE_MODE("legacy_single_mode");
    private final String value;
    LegacyMappingOutputCompatibility(String value){this.value=value;}
    @JsonValue public String value(){return value;}
    @JsonCreator public static LegacyMappingOutputCompatibility from(String value){for(var candidate:values())if(candidate.value.equals(value))return candidate;throw new IllegalArgumentException("Unknown LegacyMappingOutputCompatibility value: "+value);}
}
