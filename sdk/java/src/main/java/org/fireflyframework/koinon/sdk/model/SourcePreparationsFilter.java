// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.model;
import org.fireflyframework.koinon.sdk.RequestOptions;

public record SourcePreparationsFilter(String cursor,Integer limit) {
public static SourcePreparationsFilter empty(){return new SourcePreparationsFilter(null,null);}
public SourcePreparationsFilter withCursor(String value){return new SourcePreparationsFilter(value,limit);}
public SourcePreparationsFilter withLimit(Integer value){return new SourcePreparationsFilter(cursor,value);}
public RequestOptions applyTo(RequestOptions options){
if(cursor!=null)options=options.query("cursor",String.valueOf(cursor));
if(limit!=null)options=options.query("limit",String.valueOf(limit));
return options;}
}
