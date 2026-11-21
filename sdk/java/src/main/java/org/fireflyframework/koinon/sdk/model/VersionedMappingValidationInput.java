// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import com.fasterxml.jackson.annotation.JsonSubTypes;
import com.fasterxml.jackson.annotation.JsonTypeInfo;


@JsonTypeInfo(use=JsonTypeInfo.Id.NAME,include=JsonTypeInfo.As.EXISTING_PROPERTY,property="schema_version",visible=true)
@JsonSubTypes({@JsonSubTypes.Type(value=FolderMappingValidationInput.class,name="2"),@JsonSubTypes.Type(value=SourceMappingValidationInput.class,name="1")})
public sealed interface VersionedMappingValidationInput permits FolderMappingValidationInput,SourceMappingValidationInput {}
