// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {KoinonClient} from '../dist/index.js';
const fixtures=JSON.parse(readFileSync(new URL('../../contract/fixtures.json',import.meta.url))).fixtures;

test('organization knowledge API is deferred and uses complete tenant-only revision payloads',async()=>{
 assert.equal(typeof Object.getOwnPropertyDescriptor(KoinonClient.prototype,'organizationKnowledge')?.get,'function');
 const calls=[],policy=fixtures.OrganizationKnowledgeSettings;
 const client=new KoinonClient({transport:{request:async(method,path,options)=>{calls.push({method,path,options});return policy;}}});
 assert.equal(Object.hasOwn(client,'organizationKnowledge'),false);
 const options={headers:{'X-Test':'request-option'}};
 const current=await client.organizationKnowledge.get('north/one',options);
 assert.equal(current.capabilities.documents.rlm_model_role,'documents.rlm');
 assert.equal(current.capabilities.documents.rlm_recorded_views_required,true);
 assert.equal(current.capabilities.documents.rlm_recorded_views_reason,'RLM_DOCUMENT_VIEWS_REQUIRED');
 const input={expected_revision:current.revision,documents:{...current.documents,answer_mode:'rlm'},structured:current.structured};
 await client.organizationKnowledge.update('north/one',input,options);
 assert.deepEqual(calls.map(({method,path})=>[method,path]),[['GET','/tenants/north%2Fone/knowledge/settings'],['PUT','/tenants/north%2Fone/knowledge/settings']]);
 assert.deepEqual(calls[1].options.body,input);
 assert.equal(calls[0].options.query,undefined);
 assert.deepEqual(calls[0].options.headers,options.headers);
 assert.deepEqual(calls[1].options.headers,options.headers);
});

test('applied search, query, and audit snapshots preserve the captured policy',async()=>{
 const snapshot=fixtures.OrganizationKnowledgeSnapshot;
 const client=new KoinonClient({transport:{request:async()=>({knowledge_settings_snapshot:snapshot})}});
 for(const response of [await client.search('north',{question:'question'}),await client.query('north',{dataset_id:'dataset',question:'question'}),await client.chat.audit('north','run')]){
  assert.deepEqual(response.knowledge_settings_snapshot,snapshot);
 }
 const old=new KoinonClient({transport:{request:async()=>({run_id:'old',provenance_status:'not_recorded'})}});
 assert.equal((await old.chat.audit('north','old')).knowledge_settings_snapshot,undefined);
});

test('mode preparation preserves tenant encoding, stable request keys and revision actions',async()=>{
 const calls=[];
 const client=new KoinonClient({transport:{request:async(method,path,options)=>{calls.push({method,path,options});return (path.endsWith('/targets')||path.endsWith('/recoveries'))?{items:[],next_cursor:'next'}:{};}}});
 const input=fixtures.OrganizationKnowledgeSettingsInput,revision={expected_revision:2};
 await client.knowledgeModes.create('north/one',input,'stable',{headers:{'X-Test':'retained'}});
 await client.knowledgeModes.current('north/one');
 await client.knowledgeModes.get('north/one','transition/one');
 const page=await client.knowledgeModes.targets('north/one','transition/one',{after:'cursor/one',limit:25});
 await client.knowledgeModes.cancel('north/one','transition/one',revision);
 await client.knowledgeModes.retry('north/one','transition/one',revision);
 const recovery=await client.knowledgeModes.recoveries('north/one','transition/one',{after:'attempt/one',limit:25});
 assert.equal(recovery.next_cursor,'next');
 assert.equal(page.next_cursor,'next');
 assert.deepEqual(calls.map(call=>call.method),['POST','GET','GET','GET','POST','POST','GET']);
 assert.deepEqual(calls[0].options.headers,{'X-Test':'retained','Idempotency-Key':'stable'});
 assert.equal(calls[2].path,'/tenants/north%2Fone/knowledge/settings/transitions/transition%2Fone');
 assert.deepEqual(calls[3].options.query,{after:'cursor/one',limit:25});
 assert.deepEqual(calls[5].options.body,revision);
});

test('workspace query access preserves workspace scope and optimistic concurrency', async () => {
 const calls = [];
 const client = new KoinonClient({transport: {request: async (method, path, options) => {
  calls.push({method, path, options});
  return {tenant_id: 'north/one', workspace_id: 'research/one', allow_direct_sql: method === 'PUT', revision: calls.length};
 }}});
 const options = {headers: {'X-Test': 'request-option'}};
 const current = await client.workspaceQueryAccess.get('north/one', 'research/one', options);
 const input = {allow_direct_sql: true, expected_revision: current.revision};
 const updated = await client.workspaceQueryAccess.update('north/one', 'research/one', input, options);
 const path = '/tenants/north%2Fone/workspaces/research%2Fone/knowledge/query-access';
 assert.deepEqual(calls, [
  {method: 'GET', path, options},
  {method: 'PUT', path, options: {...options, body: input}},
 ]);
 assert.equal(updated.allow_direct_sql, true);
});
