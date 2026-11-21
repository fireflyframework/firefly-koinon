// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import org.fireflyframework.koinon.sdk.RequestOptions;

public record SourceMappingExcludedItemsFilter(Integer limit,String cursor) {
public static SourceMappingExcludedItemsFilter empty(){return new SourceMappingExcludedItemsFilter(null,null);}
public SourceMappingExcludedItemsFilter withLimit(Integer value){return new SourceMappingExcludedItemsFilter(value,cursor);}
public SourceMappingExcludedItemsFilter withCursor(String value){return new SourceMappingExcludedItemsFilter(limit,value);}
public RequestOptions applyTo(RequestOptions options){
if(limit!=null)options=options.query("limit",String.valueOf(limit));
if(cursor!=null)options=options.query("cursor",String.valueOf(cursor));
return options;}
}
