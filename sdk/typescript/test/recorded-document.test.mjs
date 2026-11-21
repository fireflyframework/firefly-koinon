// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import {FetchTransport, KoinonClient} from '@fireflyframework/koinon-sdk';

test('recorded document helper posts exact discriminated context with encoded tenant',async()=>{
 const calls=[];
 const transport=new FetchTransport({baseUrl:'https://example.invalid/api/v1',fetch:async(url,options)=>{
  calls.push([url,options]);
  return new Response(JSON.stringify({text:'recorded text'}),{status:200,headers:{'Content-Type':'application/json'}});
 }});
 const client=new KoinonClient({transport});
 const input={source_reference_id:'source',context:{kind:'share',share_id:'share',message_ids:['message'],expected_revision:'a'.repeat(64),reader_source_connections:null}};
 const result=await client.evidence.readRecordedDocument('tenant/a',input);
 assert.equal(result.text,'recorded text');
 assert.equal(calls.length,1);
 assert.equal(String(calls[0][0]),'https://example.invalid/api/v1/tenants/tenant%2Fa/evidence/recorded-document/read');
 assert.equal(calls[0][1].method,'POST');
 assert.deepEqual(JSON.parse(calls[0][1].body),input);
});
