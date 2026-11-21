// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
import test from 'node:test';
import assert from 'node:assert/strict';

test('excluded item helpers distinguish proposed review and configured mapping',async()=>{
 const {createContentSourcesApi}=await import('../dist/content-sources.js');
 const calls=[];
 const api=createContentSourcesApi({request:async(...args)=>{calls.push(args);return {items:[],next_cursor:null};}});
 await api.reviewExcludedItems('tenant/a','review/a',{limit:3,cursor:'next',secret:'NO'});
 await api.mappingExcludedItems('tenant/a','mapping/a',{limit:4,cursor:'previous'});
 assert.equal(calls[0][1],'/tenants/tenant%2Fa/content-sources/mapping-reviews/review%2Fa/excluded-items');
 assert.equal(calls[1][1],'/tenants/tenant%2Fa/content-sources/mappings/mapping%2Fa/excluded-items');
 assert.deepEqual(calls[0][2].query,{limit:3,cursor:'next'});
 assert.deepEqual(calls[1][2].query,{limit:4,cursor:'previous'});
});

test('preparation recovery and replacement preview preserve encoded paths and exact revisions',async()=>{
 const {createContentSourcesApi}=await import('../dist/content-sources.js');
 const calls=[];
 const api=createContentSourcesApi({request:async(...args)=>{calls.push(args);return {items:[],next_cursor:null};}});
 await api.preparations('tenant/a',{limit:12,cursor:'opaque',secret:'NO'});
 await api.discardPreparation('tenant/a','id/a',{expected_revision:3,continuation_token:'NO'});
 await api.replacementPreview('tenant/a','mapping/a','object/a',{expected_revision:4,remote_version:'v2',url:'NO'});
 assert.deepEqual(calls.map(call=>call.slice(0,2)),[
  ['GET','/tenants/tenant%2Fa/content-sources/mapping-validations'],
  ['POST','/tenants/tenant%2Fa/content-sources/mapping-validations/id%2Fa/discard'],
  ['POST','/tenants/tenant%2Fa/content-sources/mappings/mapping%2Fa/objects/object%2Fa/replacement-preview'],
 ]);
 assert.deepEqual(calls[0][2].query,{limit:12,cursor:'opaque'});
 assert.deepEqual(calls[1][2].body,{expected_revision:3});
 assert.deepEqual(calls[2][2].body,{expected_revision:4,remote_version:'v2'});
});

test('source helpers preserve owner paths and revision, stripping unknown request fields',async()=>{
 const module=await import('../dist/content-sources.js').catch(()=>({}));
 assert.equal(typeof module.createContentSourcesApi,'function');
 const calls=[];
 const api=module.createContentSourcesApi({request:async(...args)=>{calls.push(args);return {items:[],next_cursor:null};}});
 await api.list('north/office',{cursor:'opaque',limit:2,secret:'NO'});
 await api.children('north/office','c/id',{drive_id:'drive',folder_id:'folder',cursor:'next',secret:'NO'});
 await api.disconnect('north/office','c/id',{expected_revision:3,access_token:'NO'});
 assert.equal(calls[0][1],'/tenants/north%2Foffice/content-sources/connections');
 assert.deepEqual(calls[0][2].query,{cursor:'opaque',limit:2});
 assert.equal(calls[1][1],'/tenants/north%2Foffice/content-sources/connections/c%2Fid/children');
 assert.deepEqual(calls[1][2].query,{drive_id:'drive',folder_id:'folder',cursor:'next'});
 assert.deepEqual(calls[2][2].body,{expected_revision:3});
 assert.equal(api.begin,undefined);
});
