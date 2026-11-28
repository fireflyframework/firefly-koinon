// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical FolderMappingReviewInput contract. */
public record FolderMappingReviewInput(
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
    @JsonProperty("replacement_resolutions") List<ReplacementResolutionInput> replacementResolutions,
    @JsonProperty("processing_policy") FolderProcessingPolicyInput processingPolicy
) {
    public FolderMappingReviewInput {
        excludedIds=excludedIds==null?null:List.copyOf(excludedIds);
        replacementResolutions=replacementResolutions==null?null:List.copyOf(replacementResolutions);
    }

    public static FolderMappingReviewInput empty(){return new FolderMappingReviewInput(null,null,null,null,null,null,null,null,null,null,null,null,null);}
    public FolderMappingReviewInput withSchemaVersion(Long value){return new FolderMappingReviewInput(value,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public FolderMappingReviewInput withSourceKind(AcceptedFolderMappingPolicySourceKind value){return new FolderMappingReviewInput(schemaVersion,value,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public FolderMappingReviewInput withConnectionId(String value){return new FolderMappingReviewInput(schemaVersion,sourceKind,value,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public FolderMappingReviewInput withDriveId(String value){return new FolderMappingReviewInput(schemaVersion,sourceKind,connectionId,value,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public FolderMappingReviewInput withRootId(String value){return new FolderMappingReviewInput(schemaVersion,sourceKind,connectionId,driveId,value,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public FolderMappingReviewInput withDestination(BulkDestination value){return new FolderMappingReviewInput(schemaVersion,sourceKind,connectionId,driveId,rootId,value,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public FolderMappingReviewInput withRecursive(Boolean value){return new FolderMappingReviewInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,value,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public FolderMappingReviewInput withRemovalPolicy(MappingReviewInputRemovalPolicy value){return new FolderMappingReviewInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,value,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public FolderMappingReviewInput withHierarchy(MappingReviewInputHierarchy value){return new FolderMappingReviewInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,value,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public FolderMappingReviewInput withExcludedIds(List<String> value){return new FolderMappingReviewInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,value,schedule,replacementResolutions,processingPolicy);}
    public FolderMappingReviewInput withSchedule(SourceSchedule value){return new FolderMappingReviewInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,value,replacementResolutions,processingPolicy);}
    public FolderMappingReviewInput withReplacementResolutions(List<ReplacementResolutionInput> value){return new FolderMappingReviewInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,value,processingPolicy);}
    public FolderMappingReviewInput withProcessingPolicy(FolderProcessingPolicyInput value){return new FolderMappingReviewInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,value);}
}
