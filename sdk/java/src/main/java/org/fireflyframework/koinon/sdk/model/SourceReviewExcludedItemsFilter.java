// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import org.fireflyframework.koinon.sdk.RequestOptions;

public record SourceReviewExcludedItemsFilter(Integer limit,String cursor) {
public static SourceReviewExcludedItemsFilter empty(){return new SourceReviewExcludedItemsFilter(null,null);}
public SourceReviewExcludedItemsFilter withLimit(Integer value){return new SourceReviewExcludedItemsFilter(value,cursor);}
public SourceReviewExcludedItemsFilter withCursor(String value){return new SourceReviewExcludedItemsFilter(limit,value);}
public RequestOptions applyTo(RequestOptions options){
if(limit!=null)options=options.query("limit",String.valueOf(limit));
if(cursor!=null)options=options.query("cursor",String.valueOf(cursor));
return options;}
}
