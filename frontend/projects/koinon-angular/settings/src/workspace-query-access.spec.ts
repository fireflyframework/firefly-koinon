// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import { TestBed } from '@angular/core/testing';
import { KoinonFacade, provideKoinonClient } from '@fireflyframework/koinon-angular';
import {
  KoinonClient,
  type CatalogEntry,
  type HttpMethod,
  type KoinonTransport,
  type RequestOptions,
} from '@fireflyframework/koinon-sdk';
import { KoinonWorkspaceQueryAccess } from './workspace-query-access';

function mount(request: KoinonTransport['request']) {
  const transport: KoinonTransport = {
    request,
    stream: () => {
      throw Error('Unexpected stream');
    },
  };
  TestBed.configureTestingModule({
    imports: [KoinonWorkspaceQueryAccess],
    providers: [KoinonFacade, ...provideKoinonClient(new KoinonClient({ transport }), transport)],
  });
  const f = TestBed.inject(KoinonFacade);
  const workspace = (id: string): CatalogEntry => ({
    id,
    tenant_id: 'org',
    workspace_id: id,
    kind: 'workspace',
    name: id,
    status: 'ready',
    parent_id: null,
    project_id: null,
    description: '',
    created_at: '',
    metadata: {},
  });
  f.tenantId.set('org');
  f.workspaceId.set('first');
  f.context.set({
    subject: 'admin',
    tenants: [{ id: 'org', name: 'Team', roles: ['admin'], permissions: ['settings:write'] }],
    memberships: [],
    workspaces: [
      workspace('first'),
      workspace('second'),
      workspace('viewer'),
      { ...workspace('archived'), status: 'archived' },
      { ...workspace('foreign'), tenant_id: 'other' },
      { ...workspace('alias'), workspace_id: 'second' },
    ],
    workspace_permissions: Object.fromEntries(
      ['first', 'second', 'viewer', 'archived', 'foreign', 'alias'].map((id) => [
        id,
        id === 'viewer' ? ['query:execute'] : ['settings:write'],
      ]),
    ),
  });
  const fixture = TestBed.createComponent(KoinonWorkspaceQueryAccess);
  fixture.detectChanges();
  return { fixture, f, panel: fixture.componentInstance };
}
const value = (workspace_id: string, allow_direct_sql = false, revision = 0) => ({
  tenant_id: 'org',
  workspace_id,
  allow_direct_sql,
  revision,
});

it('uses authoritative workspace permissions and discards a pending save after a workspace switch', async () => {
  let finish!: (v: unknown) => void;
  const writes: [string, unknown][] = [];
  const { fixture, f, panel } = mount(
    async <T>(method: HttpMethod, path: string, options?: RequestOptions) => {
      const workspace = path.split('/').at(-3)!;
      if (method === 'PUT') {
        writes.push([workspace, options?.body]);
        return await new Promise<T>((resolve) => {
          finish = resolve as typeof finish;
        });
      }
      return value(workspace) as T;
    },
  );
  await fixture.whenStable();
  expect(panel.workspaces().map((row) => row.id)).toEqual(['first', 'second']);
  panel.draft.set(true);
  const saving = panel.save();
  f.workspaceId.set('second');
  expect(panel.policy()).toBeNull();
  await panel.save();
  fixture.detectChanges();
  await fixture.whenStable();
  finish(value('first', true, 1));
  await saving;
  expect(panel.policy()).toEqual(value('second'));
  expect(panel.notice()).toBe('');
  expect(writes).toEqual([['first', { allow_direct_sql: true, expected_revision: 0 }]]);
});

it('revokes an open draft before any write and rejects a late read after that change', async () => {
  let finish!: (v: unknown) => void;
  let first = true;
  const writes: string[] = [];
  const { fixture, f, panel } = mount(async <T>(method: HttpMethod, path: string) => {
    if (method === 'PUT') writes.push(path);
    if (first) {
      first = false;
      return value('first', true, 7) as T;
    }
    return await new Promise<T>((resolve) => {
      finish = resolve as typeof finish;
    });
  });
  await fixture.whenStable();
  panel.draft.set(false);
  const current = f.context()!;
  f.context.set({ ...current, workspace_permissions: {} });
  expect(panel.policy()).toBeNull();
  await panel.save();
  expect(writes).toEqual([]);
  f.context.set(current);
  fixture.detectChanges();
  f.authRequired.set(true);
  finish(value('first', true, 8));
  fixture.detectChanges();
  await fixture.whenStable();
  expect(panel.workspaces()).toEqual([]);
  expect(fixture.nativeElement.querySelector('input')).toBeNull();
});

it('withholds editing after a successful HTTP response names a different workspace', async () => {
  const { fixture, panel } = mount(async <T>() => value('other', true, 8) as T);
  await fixture.whenStable();
  expect(panel.policy()).toBeNull();
  expect(fixture.nativeElement.querySelector('[role=alert]')?.textContent).toContain('Reload');
  expect(fixture.nativeElement.querySelector('input')).toBeNull();
});
