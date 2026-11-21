// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import {FetchTransport,KoinonError} from '@fireflyframework/koinon-sdk';

test('HTTP errors preserve bounded Retry-After metadata without retrying requests',async(t)=>{
 const now=Date.parse('Fri, 13 Nov 2026 12:00:00 GMT');
 t.mock.method(Date,'now',()=>now);
 for(const [header,expected] of [
  ['12',12000], ['0',0], ['Fri, 13 Nov 2026 12:00:45 GMT',45000],
  ['Fri, 13 Nov 2026 11:59:00 GMT',0], ['1.5',undefined], ['-1',undefined],
  ['99999999999999999999',undefined], ['tomorrow',undefined], [null,undefined],
 ]){
  let calls=0;
  const transport=new FetchTransport({baseUrl:'https://example.invalid',fetch:async()=>{
   calls++;
   return new Response(JSON.stringify({detail:'Try later',code:'LIMIT'}),{
    status:429,headers:header===null?{}:{'Retry-After':header,'X-Private':'never-exposed'},
   });
  }});
  await assert.rejects(transport.request('GET','/status'),error=>{
   assert.ok(error instanceof KoinonError);
   assert.equal(error.status,429);
   assert.equal(error.code,'LIMIT');
   assert.equal(error.message,'Try later');
   assert.equal(error.retryAfterMs,expected,header??'missing');
   assert.equal(error.headers,undefined);
   return true;
  });
  assert.equal(calls,1);
 }
});
