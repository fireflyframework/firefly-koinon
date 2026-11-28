// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonCreator;
import com.fasterxml.jackson.annotation.JsonValue;



public enum FolderUpgradeItemState {
    PENDING("pending"),
    CHECKING("checking"),
    RETRYING("retrying"),
    VERIFIED("verified"),
    STOPPED("stopped"),
    ACCESS_REQUIRED("access_required"),
    NEEDS_REVIEW("needs_review"),
    EXPIRED("expired"),
    CANCELED("canceled");
    private final String value;
    FolderUpgradeItemState(String value){this.value=value;}
    @JsonValue public String value(){return value;}
    @JsonCreator public static FolderUpgradeItemState from(String value){for(var candidate:values())if(candidate.value.equals(value))return candidate;throw new IllegalArgumentException("Unknown FolderUpgradeItemState value: "+value);}
}
