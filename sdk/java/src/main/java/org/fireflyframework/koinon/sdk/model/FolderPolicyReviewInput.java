// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical FolderPolicyReviewInput contract. */
public record FolderPolicyReviewInput(
    @JsonProperty("operation_id") String operationId,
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
    @JsonProperty("processing_policy") FolderProcessingPolicyInput processingPolicy,
    @JsonProperty("validation_id") JsonField<String> validationId
) {
    public FolderPolicyReviewInput {
        excludedIds=excludedIds==null?null:List.copyOf(excludedIds);
        replacementResolutions=replacementResolutions==null?null:List.copyOf(replacementResolutions);
    }

    public static FolderPolicyReviewInput empty(){return new FolderPolicyReviewInput(null,null,null,null,null,null,null,null,null,null,null,null,null,null,null);}
    public FolderPolicyReviewInput withOperationId(String value){return new FolderPolicyReviewInput(value,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId);}
    public FolderPolicyReviewInput withSchemaVersion(Long value){return new FolderPolicyReviewInput(operationId,value,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId);}
    public FolderPolicyReviewInput withSourceKind(AcceptedFolderMappingPolicySourceKind value){return new FolderPolicyReviewInput(operationId,schemaVersion,value,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId);}
    public FolderPolicyReviewInput withConnectionId(String value){return new FolderPolicyReviewInput(operationId,schemaVersion,sourceKind,value,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId);}
    public FolderPolicyReviewInput withDriveId(String value){return new FolderPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,value,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId);}
    public FolderPolicyReviewInput withRootId(String value){return new FolderPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,value,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId);}
    public FolderPolicyReviewInput withDestination(BulkDestination value){return new FolderPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,value,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId);}
    public FolderPolicyReviewInput withRecursive(Boolean value){return new FolderPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,value,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId);}
    public FolderPolicyReviewInput withRemovalPolicy(MappingReviewInputRemovalPolicy value){return new FolderPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,value,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId);}
    public FolderPolicyReviewInput withHierarchy(MappingReviewInputHierarchy value){return new FolderPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,value,excludedIds,schedule,replacementResolutions,processingPolicy,validationId);}
    public FolderPolicyReviewInput withExcludedIds(List<String> value){return new FolderPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,value,schedule,replacementResolutions,processingPolicy,validationId);}
    public FolderPolicyReviewInput withSchedule(SourceSchedule value){return new FolderPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,value,replacementResolutions,processingPolicy,validationId);}
    public FolderPolicyReviewInput withReplacementResolutions(List<ReplacementResolutionInput> value){return new FolderPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,value,processingPolicy,validationId);}
    public FolderPolicyReviewInput withProcessingPolicy(FolderProcessingPolicyInput value){return new FolderPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,value,validationId);}
    public FolderPolicyReviewInput withValidationId(String value){return new FolderPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,JsonField.of(value));}
    public FolderPolicyReviewInput clearValidationId(){return new FolderPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,JsonField.clear());}
    public FolderPolicyReviewInput omitValidationId(){return new FolderPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,null);}
}
