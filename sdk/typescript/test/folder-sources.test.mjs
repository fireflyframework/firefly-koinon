// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {FetchTransport, KoinonError} from '@fireflyframework/koinon-sdk';
import {createContentSourcesApi} from '../dist/content-sources.js';

test('folder methods keep API family, mount, opaque cursors, flat bodies and gate errors', async()=>{
 const requests=[];
 const transport=new FetchTransport({baseUrl:'https://example.test/mount/api/v1',fetch:async(url,options)=>{
  requests.push({url,options});
  if(options.method==='POST')return new Response(JSON.stringify({error:{code:'SOURCE_PROCESSING_UNAVAILABLE',message:'Folder processing is not available in this installation.',status:503,path:new URL(url).pathname,transaction_id:'test-request',timestamp:'2026-11-13T00:00:00Z'}}),{status:503});
  if(url.includes('/api/v1/'))return new Response(JSON.stringify({code:'SOURCE_API_VERSION_REQUIRED'}),{status:409});
  return new Response(JSON.stringify({items:[],next_cursor:null}));
 }});
 const api=createContentSourcesApi(transport);
 assert.deepEqual(await api.folderMappings('tenant/a',{cursor:'family2/opaque',limit:7}),{items:[],next_cursor:null});
 await assert.rejects(api.mappings('tenant/a'),error=>error instanceof KoinonError&&error.status===409);
 const input={operation_id:'operation',expected_revision:1};
 await assert.rejects(api.folderSyncMapping('tenant/a','mapping/a',input),error=>error instanceof KoinonError&&error.status===503&&error.code==='SOURCE_PROCESSING_UNAVAILABLE');
 assert.equal(requests[0].url,'https://example.test/mount/api/v2/tenants/tenant%2Fa/content-sources/mappings?cursor=family2%2Fopaque&limit=7');
 assert.equal(requests[2].url,'https://example.test/mount/api/v2/tenants/tenant%2Fa/content-sources/mappings/mapping%2Fa/sync');
 assert.deepEqual(JSON.parse(requests[2].options.body),input);
});
