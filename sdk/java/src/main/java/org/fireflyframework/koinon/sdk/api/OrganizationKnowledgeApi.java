// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.api;
import java.util.*;
import java.util.concurrent.CompletableFuture;
import org.fireflyframework.koinon.sdk.*;
import org.fireflyframework.koinon.sdk.internal.Transport;
import org.fireflyframework.koinon.sdk.model.*;

public final class OrganizationKnowledgeApi {
private final Transport transport; private final String prefix;
public OrganizationKnowledgeApi(Transport transport,String tenantId){this.transport=Objects.requireNonNull(transport);this.prefix="/tenants/"+Transport.id(tenantId);}
public WorkspaceQueryAccess workspaceQueryAccess(String workspaceId,RequestOptions options){Objects.requireNonNull(options);return transport.json("GET",prefix+"/workspaces/"+Transport.id(workspaceId)+"/knowledge/query-access",null,options,transport.type(WorkspaceQueryAccess.class));}
public WorkspaceQueryAccess workspaceQueryAccess(String workspaceId){return workspaceQueryAccess(workspaceId,RequestOptions.defaults());}
public CompletableFuture<WorkspaceQueryAccess> workspaceQueryAccessAsync(String workspaceId,RequestOptions options){Objects.requireNonNull(options);return transport.jsonAsync("GET",prefix+"/workspaces/"+Transport.id(workspaceId)+"/knowledge/query-access",null,options,transport.type(WorkspaceQueryAccess.class));}
public CompletableFuture<WorkspaceQueryAccess> workspaceQueryAccessAsync(String workspaceId){return workspaceQueryAccessAsync(workspaceId,RequestOptions.defaults());}
public WorkspaceQueryAccess updateWorkspaceQueryAccess(String workspaceId,WorkspaceQueryAccessInput input,RequestOptions options){Objects.requireNonNull(options);Objects.requireNonNull(input);return transport.json("PUT",prefix+"/workspaces/"+Transport.id(workspaceId)+"/knowledge/query-access",input,options,transport.type(WorkspaceQueryAccess.class));}
public WorkspaceQueryAccess updateWorkspaceQueryAccess(String workspaceId,WorkspaceQueryAccessInput input){return updateWorkspaceQueryAccess(workspaceId,input,RequestOptions.defaults());}
public CompletableFuture<WorkspaceQueryAccess> updateWorkspaceQueryAccessAsync(String workspaceId,WorkspaceQueryAccessInput input,RequestOptions options){Objects.requireNonNull(options);Objects.requireNonNull(input);return transport.jsonAsync("PUT",prefix+"/workspaces/"+Transport.id(workspaceId)+"/knowledge/query-access",input,options,transport.type(WorkspaceQueryAccess.class));}
public CompletableFuture<WorkspaceQueryAccess> updateWorkspaceQueryAccessAsync(String workspaceId,WorkspaceQueryAccessInput input){return updateWorkspaceQueryAccessAsync(workspaceId,input,RequestOptions.defaults());}
public OrganizationKnowledgeSettings get(RequestOptions options){Objects.requireNonNull(options);return transport.json("GET",prefix+"/knowledge/settings",null,options,transport.type(OrganizationKnowledgeSettings.class));}
public OrganizationKnowledgeSettings get(){return get(RequestOptions.defaults());}
public CompletableFuture<OrganizationKnowledgeSettings> getAsync(RequestOptions options){Objects.requireNonNull(options);return transport.jsonAsync("GET",prefix+"/knowledge/settings",null,options,transport.type(OrganizationKnowledgeSettings.class));}
public CompletableFuture<OrganizationKnowledgeSettings> getAsync(){return getAsync(RequestOptions.defaults());}
public OrganizationKnowledgeSettings update(OrganizationKnowledgeSettingsInput input,RequestOptions options){Objects.requireNonNull(options);Objects.requireNonNull(input);return transport.json("PUT",prefix+"/knowledge/settings",input,options,transport.type(OrganizationKnowledgeSettings.class));}
public OrganizationKnowledgeSettings update(OrganizationKnowledgeSettingsInput input){return update(input,RequestOptions.defaults());}
public CompletableFuture<OrganizationKnowledgeSettings> updateAsync(OrganizationKnowledgeSettingsInput input,RequestOptions options){Objects.requireNonNull(options);Objects.requireNonNull(input);return transport.jsonAsync("PUT",prefix+"/knowledge/settings",input,options,transport.type(OrganizationKnowledgeSettings.class));}
public CompletableFuture<OrganizationKnowledgeSettings> updateAsync(OrganizationKnowledgeSettingsInput input){return updateAsync(input,RequestOptions.defaults());}
}
