// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical AcceptedFolderMappingPolicy contract. */
public record AcceptedFolderMappingPolicy(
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
    @JsonProperty("processing_policy") AcceptedFolderProcessingPolicy processingPolicy
) implements VersionedMappingPolicy {
    public AcceptedFolderMappingPolicy {
        excludedIds=excludedIds==null?null:List.copyOf(excludedIds);
        replacementResolutions=replacementResolutions==null?null:List.copyOf(replacementResolutions);
    }

    public static AcceptedFolderMappingPolicy empty(){return new AcceptedFolderMappingPolicy(null,null,null,null,null,null,null,null,null,null,null,null,null);}
    public AcceptedFolderMappingPolicy withSchemaVersion(Long value){return new AcceptedFolderMappingPolicy(value,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public AcceptedFolderMappingPolicy withSourceKind(AcceptedFolderMappingPolicySourceKind value){return new AcceptedFolderMappingPolicy(schemaVersion,value,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public AcceptedFolderMappingPolicy withConnectionId(String value){return new AcceptedFolderMappingPolicy(schemaVersion,sourceKind,value,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public AcceptedFolderMappingPolicy withDriveId(String value){return new AcceptedFolderMappingPolicy(schemaVersion,sourceKind,connectionId,value,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public AcceptedFolderMappingPolicy withRootId(String value){return new AcceptedFolderMappingPolicy(schemaVersion,sourceKind,connectionId,driveId,value,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public AcceptedFolderMappingPolicy withDestination(BulkDestination value){return new AcceptedFolderMappingPolicy(schemaVersion,sourceKind,connectionId,driveId,rootId,value,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public AcceptedFolderMappingPolicy withRecursive(Boolean value){return new AcceptedFolderMappingPolicy(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,value,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public AcceptedFolderMappingPolicy withRemovalPolicy(MappingReviewInputRemovalPolicy value){return new AcceptedFolderMappingPolicy(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,value,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public AcceptedFolderMappingPolicy withHierarchy(MappingReviewInputHierarchy value){return new AcceptedFolderMappingPolicy(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,value,excludedIds,schedule,replacementResolutions,processingPolicy);}
    public AcceptedFolderMappingPolicy withExcludedIds(List<String> value){return new AcceptedFolderMappingPolicy(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,value,schedule,replacementResolutions,processingPolicy);}
    public AcceptedFolderMappingPolicy withSchedule(SourceSchedule value){return new AcceptedFolderMappingPolicy(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,value,replacementResolutions,processingPolicy);}
    public AcceptedFolderMappingPolicy withReplacementResolutions(List<ReplacementResolutionInput> value){return new AcceptedFolderMappingPolicy(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,value,processingPolicy);}
    public AcceptedFolderMappingPolicy withProcessingPolicy(AcceptedFolderProcessingPolicy value){return new AcceptedFolderMappingPolicy(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,value);}
}
