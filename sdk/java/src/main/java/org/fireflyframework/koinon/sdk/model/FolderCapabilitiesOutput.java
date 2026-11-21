// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;



/** Typed canonical FolderCapabilitiesOutput contract. */
public record FolderCapabilitiesOutput(
    @JsonProperty("accounts_available") Boolean accountsAvailable,
    @JsonProperty("inbound_only") Boolean inboundOnly,
    @JsonProperty("synchronization_available") Boolean synchronizationAvailable,
    @JsonProperty("providers") List<SourceProviderCapability> providers,
    @JsonProperty("modes") List<AddKnowledgeMode> modes,
    @JsonProperty("formats") List<SourceFormatCapability> formats,
    @JsonProperty("schedule") SourceScheduleCapability schedule,
    @JsonProperty("validation_limits") SourceValidationLimits validationLimits,
    @JsonProperty("processing") List<SourceProcessingPresentation> processing,
    @JsonProperty("processing_unavailable_reason") SourceCapabilitiesOutputProcessingUnavailableReason processingUnavailableReason,
    @JsonProperty("folder_processing") FolderProcessingCapabilities folderProcessing,
    @JsonProperty("folder_creation_available") Boolean folderCreationAvailable
) {
    public FolderCapabilitiesOutput {
        providers=providers==null?null:List.copyOf(providers);
        modes=modes==null?null:List.copyOf(modes);
        formats=formats==null?null:List.copyOf(formats);
        processing=processing==null?null:List.copyOf(processing);
    }

}
