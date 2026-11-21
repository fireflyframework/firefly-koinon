// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical FolderMappingSelection contract. */
public record FolderMappingSelection(
    @JsonProperty("schema_version") Long schemaVersion,
    @JsonProperty("source_kind") AcceptedFolderMappingPolicySourceKind sourceKind,
    @JsonProperty("connection_id") String connectionId,
    @JsonProperty("drive_id") String driveId,
    @JsonProperty("root_id") String rootId,
    @JsonProperty("destination") BulkDestination destination,
    @JsonProperty("recursive") Boolean recursive,
    @JsonProperty("removal_policy") MappingReviewInputRemovalPolicy removalPolicy,
    @JsonProperty("hierarchy") MappingReviewInputHierarchy hierarchy,
    @JsonProperty("excluded_ids") List<String> excludedIds,
    @JsonProperty("schedule") SourceSchedule schedule,
    @JsonProperty("replacement_resolutions") List<ReplacementResolutionInput> replacementResolutions
) {
    public FolderMappingSelection {
        excludedIds=excludedIds==null?null:List.copyOf(excludedIds);
        replacementResolutions=replacementResolutions==null?null:List.copyOf(replacementResolutions);
    }

    public static FolderMappingSelection empty(){return new FolderMappingSelection(null,null,null,null,null,null,null,null,null,null,null,null);}
    public FolderMappingSelection withSchemaVersion(Long value){return new FolderMappingSelection(value,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions);}
    public FolderMappingSelection withSourceKind(AcceptedFolderMappingPolicySourceKind value){return new FolderMappingSelection(schemaVersion,value,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions);}
    public FolderMappingSelection withConnectionId(String value){return new FolderMappingSelection(schemaVersion,sourceKind,value,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions);}
    public FolderMappingSelection withDriveId(String value){return new FolderMappingSelection(schemaVersion,sourceKind,connectionId,value,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions);}
    public FolderMappingSelection withRootId(String value){return new FolderMappingSelection(schemaVersion,sourceKind,connectionId,driveId,value,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions);}
    public FolderMappingSelection withDestination(BulkDestination value){return new FolderMappingSelection(schemaVersion,sourceKind,connectionId,driveId,rootId,value,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions);}
    public FolderMappingSelection withRecursive(Boolean value){return new FolderMappingSelection(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,value,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions);}
    public FolderMappingSelection withRemovalPolicy(MappingReviewInputRemovalPolicy value){return new FolderMappingSelection(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,value,hierarchy,excludedIds,schedule,replacementResolutions);}
    public FolderMappingSelection withHierarchy(MappingReviewInputHierarchy value){return new FolderMappingSelection(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,value,excludedIds,schedule,replacementResolutions);}
    public FolderMappingSelection withExcludedIds(List<String> value){return new FolderMappingSelection(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,value,schedule,replacementResolutions);}
    public FolderMappingSelection withSchedule(SourceSchedule value){return new FolderMappingSelection(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,value,replacementResolutions);}
    public FolderMappingSelection withReplacementResolutions(List<ReplacementResolutionInput> value){return new FolderMappingSelection(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,value);}
}
