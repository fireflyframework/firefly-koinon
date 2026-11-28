// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonProperty;



/** Typed canonical FolderPolicyReceipt contract. */
public record FolderPolicyReceipt(
    @JsonProperty("kind") SourcePolicyReceiptKind kind,
    @JsonProperty("receipt") FolderPolicyOperationOutput receipt
) implements FolderOperationReceipt {

}
