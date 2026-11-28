// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;



/** Typed canonical WorkspaceQueryAccess contract. */
public record WorkspaceQueryAccess(
    @JsonProperty("tenant_id") String tenantId,
    @JsonProperty("workspace_id") String workspaceId,
    @JsonProperty("allow_direct_sql") Boolean allowDirectSql,
    @JsonProperty("revision") Long revision
) {

    public static WorkspaceQueryAccess empty(){return new WorkspaceQueryAccess(null,null,null,null);}
    public WorkspaceQueryAccess withTenantId(String value){return new WorkspaceQueryAccess(value,workspaceId,allowDirectSql,revision);}
    public WorkspaceQueryAccess withWorkspaceId(String value){return new WorkspaceQueryAccess(tenantId,value,allowDirectSql,revision);}
    public WorkspaceQueryAccess withAllowDirectSql(Boolean value){return new WorkspaceQueryAccess(tenantId,workspaceId,value,revision);}
    public WorkspaceQueryAccess withRevision(Long value){return new WorkspaceQueryAccess(tenantId,workspaceId,allowDirectSql,value);}
}
