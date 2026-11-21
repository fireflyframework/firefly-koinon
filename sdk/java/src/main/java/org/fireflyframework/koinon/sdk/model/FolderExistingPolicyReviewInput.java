// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical FolderExistingPolicyReviewInput contract. */
public record FolderExistingPolicyReviewInput(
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
    @JsonProperty("validation_id") JsonField<String> validationId,
    @JsonProperty("expected_revision") Integer expectedRevision
) implements VersionedExistingPolicyReviewInput {
    public FolderExistingPolicyReviewInput {
        excludedIds=excludedIds==null?null:List.copyOf(excludedIds);
        replacementResolutions=replacementResolutions==null?null:List.copyOf(replacementResolutions);
    }

    public static FolderExistingPolicyReviewInput empty(){return new FolderExistingPolicyReviewInput(null,null,null,null,null,null,null,null,null,null,null,null,null,null,null,null);}
    public FolderExistingPolicyReviewInput withOperationId(String value){return new FolderExistingPolicyReviewInput(value,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId,expectedRevision);}
    public FolderExistingPolicyReviewInput withSchemaVersion(Long value){return new FolderExistingPolicyReviewInput(operationId,value,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId,expectedRevision);}
    public FolderExistingPolicyReviewInput withSourceKind(AcceptedFolderMappingPolicySourceKind value){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,value,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId,expectedRevision);}
    public FolderExistingPolicyReviewInput withConnectionId(String value){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,sourceKind,value,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId,expectedRevision);}
    public FolderExistingPolicyReviewInput withDriveId(String value){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,value,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId,expectedRevision);}
    public FolderExistingPolicyReviewInput withRootId(String value){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,value,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId,expectedRevision);}
    public FolderExistingPolicyReviewInput withDestination(BulkDestination value){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,value,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId,expectedRevision);}
    public FolderExistingPolicyReviewInput withRecursive(Boolean value){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,value,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId,expectedRevision);}
    public FolderExistingPolicyReviewInput withRemovalPolicy(MappingReviewInputRemovalPolicy value){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,value,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId,expectedRevision);}
    public FolderExistingPolicyReviewInput withHierarchy(MappingReviewInputHierarchy value){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,value,excludedIds,schedule,replacementResolutions,processingPolicy,validationId,expectedRevision);}
    public FolderExistingPolicyReviewInput withExcludedIds(List<String> value){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,value,schedule,replacementResolutions,processingPolicy,validationId,expectedRevision);}
    public FolderExistingPolicyReviewInput withSchedule(SourceSchedule value){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,value,replacementResolutions,processingPolicy,validationId,expectedRevision);}
    public FolderExistingPolicyReviewInput withReplacementResolutions(List<ReplacementResolutionInput> value){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,value,processingPolicy,validationId,expectedRevision);}
    public FolderExistingPolicyReviewInput withProcessingPolicy(FolderProcessingPolicyInput value){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,value,validationId,expectedRevision);}
    public FolderExistingPolicyReviewInput withValidationId(String value){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,JsonField.of(value),expectedRevision);}
    public FolderExistingPolicyReviewInput clearValidationId(){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,JsonField.clear(),expectedRevision);}
    public FolderExistingPolicyReviewInput omitValidationId(){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,null,expectedRevision);}
    public FolderExistingPolicyReviewInput withExpectedRevision(Integer value){return new FolderExistingPolicyReviewInput(operationId,schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,validationId,value);}
}
