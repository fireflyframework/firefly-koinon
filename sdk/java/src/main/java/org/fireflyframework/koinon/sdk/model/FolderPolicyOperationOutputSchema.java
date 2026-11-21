// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonCreator;
import com.fasterxml.jackson.annotation.JsonValue;



public enum FolderPolicyOperationOutputSchema {
    KOINON_SOURCE_POLICY_OPERATION_V2("koinon.source-policy-operation.v2");
    private final String value;
    FolderPolicyOperationOutputSchema(String value){this.value=value;}
    @JsonValue public String value(){return value;}
    @JsonCreator public static FolderPolicyOperationOutputSchema from(String value){for(var candidate:values())if(candidate.value.equals(value))return candidate;throw new IllegalArgumentException("Unknown FolderPolicyOperationOutputSchema value: "+value);}
}
