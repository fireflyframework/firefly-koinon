// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;



/** Typed canonical WorkspaceQueryAccessInput contract. */
public record WorkspaceQueryAccessInput(
    @JsonProperty("allow_direct_sql") Boolean allowDirectSql,
    @JsonProperty("expected_revision") Long expectedRevision
) {

    public static WorkspaceQueryAccessInput empty(){return new WorkspaceQueryAccessInput(null,null);}
    public WorkspaceQueryAccessInput withAllowDirectSql(Boolean value){return new WorkspaceQueryAccessInput(value,expectedRevision);}
    public WorkspaceQueryAccessInput withExpectedRevision(Long value){return new WorkspaceQueryAccessInput(allowDirectSql,value);}
}
