// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonCreator;
import com.fasterxml.jackson.annotation.JsonValue;



public enum AcceptedFolderProcessingPolicyKind {
    BY_FILE_TYPE("by_file_type");
    private final String value;
    AcceptedFolderProcessingPolicyKind(String value){this.value=value;}
    @JsonValue public String value(){return value;}
    @JsonCreator public static AcceptedFolderProcessingPolicyKind from(String value){for(var candidate:values())if(candidate.value.equals(value))return candidate;throw new IllegalArgumentException("Unknown AcceptedFolderProcessingPolicyKind value: "+value);}
}
