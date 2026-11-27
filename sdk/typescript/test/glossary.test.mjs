// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import {FetchTransport, KoinonClient} from '../dist/index.js';

test('glossary writes preserve operation identity and revision across transport and caller retries', async () => {
 const calls = [];
 const revision = '2026-10-27T12:34:56.123456+00:00';
 const http = new FetchTransport({
  baseUrl: 'https://koinon.test/api/v1',
  accessToken: () => 'fresh',
  fetch: async (url, init) => {
   calls.push({url, ...init});
   if (calls.length % 2 === 1) return new Response(null, {status: 503});
   return init.method === 'DELETE' ? new Response(null, {status: 204}) :
    Response.json({updated_at: revision});
  },
 });
 const client = new KoinonClient({transport: {
  async request(...args) {
   try { return await http.request(...args); }
   catch (error) {
    if (error.status !== 503) throw error;
    return http.request(...args);
   }
  },
 }});
 const generated = new Set();
 for (const api of [client.structured.glossary, client.structured.agentGlossary]) {
  const create = {term: 'Renewal', definition: 'Original', synonyms: ['Renew']};
  const update = {definition: null, tags: []};
  const original = await api.create('north', 'workspace', create);
  assert.equal(original.updated_at, revision);
  await api.update('north', 'workspace', 'term/one', update, original.updated_at);
  await api.remove('north', 'workspace', 'term/one', original.updated_at);
  const keys = calls.slice(-6).map(call => call.headers.get('Idempotency-Key'));
  for (let i = 0; i < keys.length; i += 2) {
   assert.match(keys[i], /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/);
   assert.equal(keys[i], keys[i + 1]);
   generated.add(keys[i]);
  }
  await api.create('north', 'workspace', create, {idempotencyKey: keys[0]});
  await api.update('north', 'workspace', 'term/one', update, revision, {idempotencyKey: keys[2]});
  await api.remove('north', 'workspace', 'term/one', revision, {headers: {'idempotency-key': keys[4]}});
  assert.deepEqual(calls.slice(-6).map(call => call.headers.get('Idempotency-Key')), keys);
 }
 assert.throws(() => client.structured.glossary.remove('north', 'workspace', 'term/one', revision,
  {idempotencyKey: 'FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF'}), /canonical UUID/);
 assert.equal(generated.size, 6);
 assert.equal(calls.length, 24);
 calls.forEach((call, index) => {
  assert.equal(call.headers.get('X-Tenant-ID'), 'north');
  assert.equal(call.headers.get('X-Workspace-ID'), 'workspace');
  assert.equal(call.url.includes('/agent/glossary'), index >= 12);
  if (call.method !== 'POST') {
   assert.equal(call.headers.get('If-Match'), '"' + revision + '"');
   assert.match(call.url, /term%2Fone$/);
  }
  if (call.method === 'PUT') assert.deepEqual(JSON.parse(call.body), {definition: null, tags: []});
 });
});
