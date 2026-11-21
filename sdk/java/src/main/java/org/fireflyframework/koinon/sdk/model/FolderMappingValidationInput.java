// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical FolderMappingValidationInput contract. */
public record FolderMappingValidationInput(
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
    @JsonProperty("operation_id") String operationId,
    @JsonProperty("mapping_id") JsonField<String> mappingId,
    @JsonProperty("expected_revision") JsonField<Long> expectedRevision
) implements VersionedMappingValidationInput {
    public FolderMappingValidationInput {
        excludedIds=excludedIds==null?null:List.copyOf(excludedIds);
        replacementResolutions=replacementResolutions==null?null:List.copyOf(replacementResolutions);
    }

    public static FolderMappingValidationInput empty(){return new FolderMappingValidationInput(null,null,null,null,null,null,null,null,null,null,null,null,null,null,null,null);}
    public FolderMappingValidationInput withSchemaVersion(Long value){return new FolderMappingValidationInput(value,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,operationId,mappingId,expectedRevision);}
    public FolderMappingValidationInput withSourceKind(AcceptedFolderMappingPolicySourceKind value){return new FolderMappingValidationInput(schemaVersion,value,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,operationId,mappingId,expectedRevision);}
    public FolderMappingValidationInput withConnectionId(String value){return new FolderMappingValidationInput(schemaVersion,sourceKind,value,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,operationId,mappingId,expectedRevision);}
    public FolderMappingValidationInput withDriveId(String value){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,value,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,operationId,mappingId,expectedRevision);}
    public FolderMappingValidationInput withRootId(String value){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,value,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,operationId,mappingId,expectedRevision);}
    public FolderMappingValidationInput withDestination(BulkDestination value){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,rootId,value,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,operationId,mappingId,expectedRevision);}
    public FolderMappingValidationInput withRecursive(Boolean value){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,value,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,operationId,mappingId,expectedRevision);}
    public FolderMappingValidationInput withRemovalPolicy(MappingReviewInputRemovalPolicy value){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,value,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,operationId,mappingId,expectedRevision);}
    public FolderMappingValidationInput withHierarchy(MappingReviewInputHierarchy value){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,value,excludedIds,schedule,replacementResolutions,processingPolicy,operationId,mappingId,expectedRevision);}
    public FolderMappingValidationInput withExcludedIds(List<String> value){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,value,schedule,replacementResolutions,processingPolicy,operationId,mappingId,expectedRevision);}
    public FolderMappingValidationInput withSchedule(SourceSchedule value){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,value,replacementResolutions,processingPolicy,operationId,mappingId,expectedRevision);}
    public FolderMappingValidationInput withReplacementResolutions(List<ReplacementResolutionInput> value){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,value,processingPolicy,operationId,mappingId,expectedRevision);}
    public FolderMappingValidationInput withProcessingPolicy(FolderProcessingPolicyInput value){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,value,operationId,mappingId,expectedRevision);}
    public FolderMappingValidationInput withOperationId(String value){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,value,mappingId,expectedRevision);}
    public FolderMappingValidationInput withMappingId(String value){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,operationId,JsonField.of(value),expectedRevision);}
    public FolderMappingValidationInput clearMappingId(){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,operationId,JsonField.clear(),expectedRevision);}
    public FolderMappingValidationInput omitMappingId(){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,operationId,null,expectedRevision);}
    public FolderMappingValidationInput withExpectedRevision(Long value){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,operationId,mappingId,JsonField.of(value));}
    public FolderMappingValidationInput clearExpectedRevision(){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,operationId,mappingId,JsonField.clear());}
    public FolderMappingValidationInput omitExpectedRevision(){return new FolderMappingValidationInput(schemaVersion,sourceKind,connectionId,driveId,rootId,destination,recursive,removalPolicy,hierarchy,excludedIds,schedule,replacementResolutions,processingPolicy,operationId,mappingId,null);}
}
