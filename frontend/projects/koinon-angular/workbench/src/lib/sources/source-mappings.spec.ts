// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import { TestBed } from '@angular/core/testing';
import {
  KoinonClient,
  KoinonError,
  type HttpMethod,
  type RequestOptions,
  type KoinonTransport,
} from '@fireflyframework/koinon-sdk';
import { KoinonFacade, provideKoinonClient } from '@fireflyframework/koinon-angular/workbench/core';
import { KoinonSourceMappings } from './source-mappings';
import type { MappingPolicy, PolicyReceipt, ReviewPage, SourceMapping } from './mapping-contracts';
const policy: MappingPolicy = {
  connection_id: 'account',
  drive_id: 'drive',
  root_id: 'root',
  destination: { workspace_id: 'space', project_id: 'project', parent_id: 'folder' },
  recursive: true,
  removal_policy: 'pause_for_review',
  schema_version: 1,
  mode: 'document',
  hierarchy: 'preserve',
  excluded_ids: [],
  formats: ['.pdf'],
  schedule: { kind: 'manual' },
};
const receipt: PolicyReceipt = {
  operation_id: 'operation',
  receipt_id: 'receipt',
  action: 'review',
  mapping_id: 'mapping',
  policy_id: 'review',
  expected_policy_revision: null,
  result_policy_revision: 4,
  review_digest: 'digest',
  review_expires_at: '2099-01-01T00:00:00Z',
  disposition: 'reviewed',
};
const review: ReviewPage = {
  review_id: 'review',
  normalized_policy: policy,
  next_occurrence_at: null,
  policy_revision: 4,
  review_digest: 'digest',
  expires_at: '2099-01-01T00:00:00Z',
  items: [],
  next_cursor: null,
  enumeration_complete: true,
  total: null,
  observed_count: 0,
  known_bytes: 0,
  unknown_size_count: 0,
  can_apply: true,
  destination: { segments: [{ id: 'folder', kind: 'collection', name: 'Policies' }] },
};
const mapping: SourceMapping = {
  id: 'mapping',
  revision: 4,
  policy_revision: 4,
  latest_review_revision: 4,
  control_revision: 9,
  connection_id: 'account',
  policy,
  status: 'active',
  next_run_at: null,
  can_pause: true,
  can_resume: false,
  can_retire: true,
  can_sync: true,
  presentation: {
    source_root: { name: 'Policies', relative_path: [] },
    destination: { segments: [{ id: 'folder', kind: 'collection', name: 'Research' }] },
    unavailable_reason: null,
  },
};
function setup(
  handler: (method: HttpMethod, path: string, options?: RequestOptions) => Promise<unknown>,
) {
  const transport: KoinonTransport = {
    request: <T>(method: HttpMethod, path: string, options?: RequestOptions) =>
      handler(method, path, options) as Promise<T>,
    stream: () => {
      throw Error('Unexpected stream');
    },
  };
  TestBed.configureTestingModule({
    providers: [
      KoinonFacade,
      KoinonSourceMappings,
      ...provideKoinonClient(new KoinonClient({ transport }), transport),
    ],
  });
  const f = TestBed.inject(KoinonFacade);
  f.tenantId.set('tenant');
  f.context.set({ subject: 'reader', tenants: [], workspaces: [], memberships: [] });
  return { state: TestBed.inject(KoinonSourceMappings), f };
}
describe('source policy review and command authority', () => {
  it.each(['/mappings/mapping/apply', '/runs/run/cancel', '/runs/run/retry'])(
    'reads previous-client operation receipts for %s',
    async (path) => {
      const calls: (number | undefined)[] = [];
      let operationId = '';
      const action = path.split('/').at(-1)!;
      const { state } = setup(async (method, _path, options) => {
        if (method === 'POST') throw Error('Lost response');
        calls.push(options?.apiVersion);
        return {
          kind: action === 'apply' ? 'policy' : 'control',
          receipt: { ...receipt, operation_id: operationId, action },
        };
      });
      await state.prepare(policy);
      const saved = JSON.parse(sessionStorage.getItem('koinon-source-recovery')!);
      delete saved.apiVersion;
      operationId = saved.pending.operationId;
      saved.pending = {
        ...saved.pending,
        path,
        mappingId: 'mapping',
        kind: action === 'apply' ? 'apply' : 'control',
      };
      sessionStorage.setItem('koinon-source-recovery', JSON.stringify(saved));
      await state.restoreRecovery();
      expect(calls).toEqual([undefined]);
      expect(state.uncertain()).toBe(false);
    },
  );
  it('does not retain a rejected processing request as an unknown operation after reload', async () => {
    const calls: string[] = [];
    const { state } = setup(async (method) => {
      calls.push(method);
      throw new KoinonError(503, 'SOURCE_PROCESSING_UNAVAILABLE', 'Unavailable');
    });
    await state.prepare(policy);
    expect(state.uncertain()).toBe(false);
    expect(state.error()).toContain('Folder synchronization is not available');
    calls.length = 0;
    await state.restoreRecovery();
    expect(calls).toEqual([]);
  });
  it.each(['unknown-family', 'invalid-operation'])(
    'does not query or replay an unrecognized recovery record: %s',
    async (variant) => {
      const calls: string[] = [];
      const { state } = setup(async (method) => {
        calls.push(method);
        throw Error('Lost response');
      });
      await state.prepare(policy);
      const saved = JSON.parse(sessionStorage.getItem('koinon-source-recovery')!);
      if (variant === 'unknown-family') saved.apiVersion = 99;
      else {
        delete saved.apiVersion;
        saved.pending.operationId = '../other';
      }
      sessionStorage.setItem('koinon-source-recovery', JSON.stringify(saved));
      calls.length = 0;
      await state.restoreRecovery();
      expect(calls).toEqual([]);
      expect(state.canApprove()).toBe(false);
    },
  );
  it('keeps an unresolved previous-client operation blocked and queries only its original family', async () => {
    const versions: (number | undefined)[] = [];
    const { state } = setup(async (_method, _path, options) => {
      versions.push(options?.apiVersion);
      throw Error('Unavailable');
    });
    await state.prepare(policy);
    const saved = JSON.parse(sessionStorage.getItem('koinon-source-recovery')!);
    delete saved.apiVersion;
    sessionStorage.setItem('koinon-source-recovery', JSON.stringify(saved));
    versions.length = 0;
    await state.restoreRecovery();
    expect(state.uncertain()).toBe(true);
    await state.approve();
    await state.checkOperation();
    expect(versions).toEqual([undefined, undefined]);
  });
  it('recovers a prior-client receipt through v1 without replaying or approving it', async () => {
    const calls: { method: string; version: number | undefined }[] = [];
    const { state } = setup(async (method, path, options) => {
      calls.push({ method, version: options?.apiVersion ?? 1 });
      if (method === 'POST') throw Error('Lost response');
      if (path.includes('/operations/'))
        return { kind: 'policy', receipt: { ...receipt, operation_id: operationId } };
      return { items: [], next_cursor: null };
    });
    await state.prepare(policy);
    const saved = JSON.parse(sessionStorage.getItem('koinon-source-recovery')!);
    const operationId = saved.pending.operationId;
    delete saved.apiVersion;
    sessionStorage.setItem('koinon-source-recovery', JSON.stringify(saved));
    calls.length = 0;
    await state.restoreRecovery();
    expect(calls).toEqual([{ method: 'GET', version: 1 }]);
    expect(state.canApprove()).toBe(false);
    expect(state.notice()).toContain('previous client');
  });
  it.each(['access_denied', 'reconnect_required', 'unavailable'])(
    'rejects unavailable mapping presentation when opening settings: %s',
    async (reason) => {
      const { state } = setup(async () => ({
        ...mapping,
        presentation: { source_root: null, destination: null, unavailable_reason: reason },
      }));
      expect(await state.open('mapping')).toBeNull();
      expect(state.detail()).toBeNull();
      expect(state.error()).toBe('Source access could not be checked. Try again.');
    },
  );
  it('suspends status reads when the server retry deadline exceeds safe arithmetic', async () => {
    let reads = 0;
    const { state } = setup(async (_method, path) => {
      if (path.endsWith('/mappings/mapping')) return mapping;
      if (path.endsWith('/runs/run')) {
        reads++;
        if (reads === 2)
          throw new KoinonError(429, 'BUSY', 'busy', undefined, undefined, Number.MAX_SAFE_INTEGER);
        return { id: 'run', mapping_id: 'mapping', status: 'running' };
      }
      return { items: [], next_cursor: null };
    });
    await state.open('mapping');
    await state.openRun('run');
    await state.refreshRun(new AbortController().signal);
    const distantFuture = vi.spyOn(Date, 'now').mockReturnValue(Number.MAX_SAFE_INTEGER);
    try {
      await state.refreshRun(new AbortController().signal);
    } finally {
      distantFuture.mockRestore();
    }
    expect(reads).toBe(2);
  });
  it('honors a Retry-After longer than the browser timer range without issuing early reads', async () => {
    let reads = 0;
    const { state } = setup(async (_method, path) => {
      if (path.endsWith('/mappings/mapping')) return mapping;
      if (path.endsWith('/runs/run')) {
        reads++;
        if (reads === 2)
          throw new KoinonError(429, 'BUSY', 'busy', undefined, undefined, 2147483648);
        return { id: 'run', mapping_id: 'mapping', status: 'running' };
      }
      return { items: [], next_cursor: null };
    });
    await state.open('mapping');
    await state.openRun('run');
    let now = Date.now();
    const clock = vi.spyOn(Date, 'now').mockImplementation(() => now);
    try {
      await state.refreshRun(new AbortController().signal);
      expect(reads).toBe(2);
      now += 2147483647;
      await state.refreshRun(new AbortController().signal);
      await state.openRun('run');
      expect(reads).toBe(2);
      now++;
      await state.refreshRun(new AbortController().signal);
      expect(reads).toBe(3);
      expect(state.refreshError()).toBe('');
    } finally {
      clock.mockRestore();
    }
  });
  it('clears its refresh error on success without clearing an unrelated history error', async () => {
    let failing = false;
    const { state } = setup(async (_method, path) => {
      if (path.endsWith('/mappings/mapping')) return mapping;
      if (path.endsWith('/runs')) throw new KoinonError(500, 'FAILED', 'history unavailable');
      if (path.endsWith('/runs/run')) {
        if (failing) throw new KoinonError(503, 'FAILED', 'status unavailable');
        return { id: 'run', mapping_id: 'mapping', status: 'running' };
      }
      return { items: [], next_cursor: null };
    });
    await state.open('mapping');
    await state.openRun('run');
    await state.loadRuns();
    const unrelated = state.error();
    expect(unrelated).not.toBe('');
    failing = true;
    await state.refreshRun(new AbortController().signal);
    expect(state.refreshError()).not.toBe('');
    failing = false;
    const later = vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 30000);
    try {
      await state.refreshRun(new AbortController().signal);
    } finally {
      later.mockRestore();
    }
    expect(state.refreshError()).toBe('');
    expect(state.error()).toBe(unrelated);
  });
  it.each([
    ['access_denied', 'running'],
    ['reconnect_required', 'running'],
    ['unavailable', 'running'],
    ['access_denied', 'succeeded'],
    ['reconnect_required', 'succeeded'],
    ['unavailable', 'succeeded'],
  ])(
    'clears protected run data and controls when final mapping is %s after a %s read',
    async (reason, status) => {
      let refreshing = false;
      const writes: string[] = [];
      const { state } = setup(async (method, path) => {
        if (method === 'POST') writes.push(path);
        if (path.endsWith('/mappings/mapping'))
          return refreshing
            ? {
                ...mapping,
                presentation: { source_root: null, destination: null, unavailable_reason: reason },
              }
            : mapping;
        if (path.endsWith('/runs/run'))
          return {
            id: 'run',
            mapping_id: 'mapping',
            status: refreshing ? status : 'running',
            can_cancel: true,
            can_retry: true,
          };
        if (path.endsWith('/runs/run/items'))
          return { items: [{ id: 'private', name: 'Protected.pdf' }], next_cursor: null };
        if (path.endsWith('/runs'))
          return {
            items: [{ id: 'private-history', mapping_id: 'mapping', status: 'succeeded' }],
            next_cursor: null,
          };
        return { items: [mapping], next_cursor: null };
      });
      await state.load();
      await state.open('mapping');
      await state.loadRuns();
      await state.openRun('run');
      expect(state.runItems().items).toHaveLength(1);
      expect(state.runs().items).toHaveLength(1);
      refreshing = true;
      await state.refreshRun(new AbortController().signal);
      expect(state.detail()).toBeNull();
      expect(state.run()).toBeNull();
      expect(state.runItems().items).toEqual([]);
      expect(state.runs().items).toEqual([]);
      expect(state.page().items).toEqual([]);
      expect(await state.command('pause')).toBe(false);
      expect(await state.runCommand('retry')).toBe(false);
      expect(writes).toEqual([]);
    },
  );
  it.each(['context', 'hidden', 'unmounted'])(
    'drops a late automatic status result after the view becomes %s',
    async (reason) => {
      let resolveRun!: (value: unknown) => void;
      const requests: string[] = [];
      let refresh = false;
      const run = { id: 'run', mapping_id: 'mapping', status: 'running' };
      const { state, f } = setup(async (_method, path) => {
        requests.push(path);
        if (path.endsWith('/mappings/mapping')) return mapping;
        if (path.endsWith('/runs/run'))
          return refresh
            ? new Promise((resolve) => {
                resolveRun = resolve;
              })
            : run;
        return { items: [], next_cursor: null };
      });
      await state.open('mapping');
      await state.openRun('run');
      refresh = true;
      requests.length = 0;
      const controller = new AbortController();
      const pending = state.refreshRun(controller.signal);
      if (reason === 'context')
        f.context.set({ subject: 'other', tenants: [], workspaces: [], memberships: [] });
      if (reason === 'hidden') controller.abort();
      if (reason === 'unmounted') state.ngOnDestroy();
      resolveRun({ ...run, status: 'succeeded' });
      await pending;
      expect(requests).toHaveLength(1);
      expect(state.run()?.status).not.toBe('succeeded');
    },
  );
  it('clears rendered run data when automatic refresh loses authorization', async () => {
    let denied = false;
    const { state } = setup(async (_method, path) => {
      if (denied) throw Object.assign(new Error('forbidden'), { status: 403 });
      if (path.endsWith('/mappings/mapping')) return mapping;
      if (path.endsWith('/runs/run'))
        return { id: 'run', mapping_id: 'mapping', status: 'running' };
      return { items: [{ id: 'sensitive', name: 'Private.pdf' }], next_cursor: null };
    });
    await state.open('mapping');
    await state.openRun('run');
    expect(state.runItems().items).toHaveLength(1);
    denied = true;
    await state.refreshRun(new AbortController().signal);
    expect(state.run()).toBeNull();
    expect(state.runItems().items).toHaveLength(0);
    expect(state.detail()).toBeNull();
    expect(state.error()).toBe('Access changed. Check your account and try again.');
  });
  it('starts the accepted mapping once after an uninterrupted approval', async () => {
    const writes: string[] = [];
    const { state } = setup(async (method, path, options) => {
      if (method === 'POST') writes.push(path);
      if (path.endsWith('/mapping-reviews')) return receipt;
      if (path.endsWith('/items')) return review;
      if (method === 'POST' && path.endsWith('/mappings'))
        return {
          ...receipt,
          operation_id: (options!.body as Record<string, string>)['operation_id'],
          action: 'apply',
          disposition: 'accepted',
        };
      if (path.endsWith('/sync'))
        return {
          operation_id: (options!.body as Record<string, string>)['operation_id'],
          action: 'sync',
          run_id: null,
          disposition: 'queued',
          control_revision: 10,
        };
      return mapping;
    });
    await state.prepare(policy);
    expect(await state.approve()).toBe(true);
    expect(writes.map((path) => path.split('/').at(-1))).toEqual([
      'mapping-reviews',
      'mappings',
      'sync',
    ]);
    expect(state.notice()).toBe('Synchronization request accepted.');
  });
  it.each(['operation_id', 'mapping_id', 'policy_id', 'review_digest', 'disposition'])(
    'does not start from an apply receipt with mismatched %s',
    async (field) => {
      const writes: string[] = [];
      const { state } = setup(async (method, path, options) => {
        if (method === 'POST') writes.push(path);
        if (path.endsWith('/mapping-reviews')) return receipt;
        if (path.endsWith('/items')) return review;
        if (method === 'POST')
          return {
            ...receipt,
            operation_id: (options!.body as Record<string, string>)['operation_id'],
            action: 'apply',
            disposition: 'accepted',
            [field]: 'mismatched',
          };
        return mapping;
      });
      await state.prepare(policy);
      expect(await state.approve()).toBe(false);
      expect(state.uncertain()).toBe(true);
      expect(writes.some((path) => path.endsWith('/sync'))).toBe(false);
    },
  );
  it('recovers an unknown approval without starting until an explicit command', async () => {
    const writes: string[] = [];
    let operationId = '';
    const { state } = setup(async (method, path, options) => {
      if (method === 'POST') writes.push(path);
      if (path.endsWith('/mapping-reviews')) return receipt;
      if (path.endsWith('/items')) return review;
      if (method === 'POST' && path.endsWith('/mappings')) {
        operationId = (options!.body as Record<string, string>)['operation_id'];
        throw Error('response lost');
      }
      if (path.includes('/operations/'))
        return {
          kind: 'policy',
          receipt: {
            ...receipt,
            operation_id: operationId,
            action: 'apply',
            disposition: 'accepted',
          },
        };
      if (path.endsWith('/sync')) return { run_id: null };
      return mapping;
    });
    await state.prepare(policy);
    expect(await state.approve()).toBe(false);
    expect(await state.checkOperation()).toBe(true);
    expect(writes).toHaveLength(2);
    expect(state.notice()).toBe('Rules approved. Start a sync when you are ready.');
    await state.command('sync');
    expect(writes.filter((path) => path.endsWith('/sync'))).toHaveLength(1);
  });
  it.each(['expired-review', 'changed-context', 'revoked-account'])(
    'does not chain a start after approval when the refreshed context is %s',
    async (outcome) => {
      const writes: string[] = [];
      const { state, f } = setup(async (method, path, options) => {
        if (method === 'POST') writes.push(path);
        if (path.endsWith('/mapping-reviews')) return receipt;
        if (path.endsWith('/items')) return review;
        if (method === 'POST')
          return {
            ...receipt,
            operation_id: (options!.body as Record<string, string>)['operation_id'],
            action: 'apply',
            disposition: 'accepted',
          };
        if (outcome === 'expired-review') state.clock.set(Date.parse('2100-01-01T00:00:00Z'));
        if (outcome === 'changed-context')
          f.context.set({
            subject: 'another-reader',
            tenants: [],
            workspaces: [],
            memberships: [],
          });
        return { ...mapping, can_sync: outcome !== 'revoked-account' };
      });
      await state.prepare(policy);
      await state.approve();
      expect(writes.filter((path) => path.endsWith('/sync'))).toHaveLength(0);
    },
  );
  it('recovers an unknown start without issuing a second start', async () => {
    const writes: string[] = [];
    let operationId = '';
    const { state } = setup(async (method, path, options) => {
      if (method === 'POST') writes.push(path);
      if (path.endsWith('/mapping-reviews')) return receipt;
      if (path.endsWith('/items')) return review;
      if (path.endsWith('/sync')) {
        operationId = (options!.body as Record<string, string>)['operation_id'];
        throw Error('start response lost');
      }
      if (method === 'POST')
        return {
          ...receipt,
          operation_id: (options!.body as Record<string, string>)['operation_id'],
          action: 'apply',
          disposition: 'accepted',
        };
      if (path.includes('/operations/'))
        return {
          kind: 'control',
          receipt: { operation_id: operationId, action: 'sync', run_id: null },
        };
      return mapping;
    });
    await state.prepare(policy);
    await state.approve();
    expect(state.uncertain()).toBe(true);
    expect(writes.filter((path) => path.endsWith('/sync'))).toHaveLength(1);
    await state.checkOperation();
    expect(state.uncertain()).toBe(false);
    expect(writes.filter((path) => path.endsWith('/sync'))).toHaveLength(1);
  });
  it('keeps accepted policy visible while a separate exact review expires', async () => {
    const { state } = setup(async (method, path) =>
      method === 'POST' ? receipt : path.endsWith('/items') ? review : mapping,
    );
    await state.open('mapping');
    await state.prepare({ ...policy, hierarchy: 'flatten' });
    expect(state.detail()?.policy.hierarchy).toBe('preserve');
    expect(state.canApprove()).toBe(true);
    state.clock.set(Date.parse('2100-01-01T00:00:00Z'));
    expect(state.canApprove()).toBe(false);
    expect(await state.approve()).toBe(false);
  });
  it('cancels reviewed edits locally without applying, abandoning, or losing accepted rules', async () => {
    const writes: string[] = [];
    const { state } = setup(async (method, path) => {
      if (method === 'POST') writes.push(path);
      return method === 'POST' ? receipt : path.endsWith('/items') ? review : mapping;
    });
    await state.open('mapping');
    await state.prepare({ ...policy, hierarchy: 'flatten' });
    expect(state.canApprove()).toBe(true);
    const beforeCancel = [...writes];
    expect(state.leaveSetup()).toBe(true);
    expect(state.detail()?.policy).toEqual(policy);
    expect(state.review()).toBeNull();
    expect(state.preparedPolicy()).toBeNull();
    expect(state.canApprove()).toBe(false);
    expect(await state.approve()).toBe(false);
    expect(writes).toEqual(beforeCancel);
    expect(beforeCancel).toEqual(['/tenants/tenant/content-sources/mappings/mapping/reviews']);
  });
  it('never approves an incomplete manifest even if the response claims it can apply', async () => {
    const { state } = setup(async (_method, path) =>
      path.endsWith('/items') ? { ...review, enumeration_complete: false } : receipt,
    );
    await state.prepare(policy);
    expect(state.canApprove()).toBe(false);
    expect(await state.approve()).toBe(false);
  });
  it('recovers a lost verification start by its original key and rejects a different operation identity', async () => {
    const objectId = '4b1bba82-ad57-4ba0-a0de-52a642958956';
    const writes: Record<string, unknown>[] = [];
    const validationReads: string[] = [];
    const folder: MappingPolicy = {
      connection_id: policy.connection_id,
      drive_id: policy.drive_id,
      root_id: policy.root_id,
      destination: policy.destination,
      recursive: policy.recursive,
      hierarchy: policy.hierarchy,
      removal_policy: policy.removal_policy,
      excluded_ids: policy.excluded_ids,
      schedule: policy.schedule,
      schema_version: 2,
      source_kind: 'folder',
      processing_policy: {
        kind: 'by_file_type',
        routing_revision: 'routing',
        included_formats: ['.pdf'],
      },
    };
    const { state } = setup(async (method, path, options) => {
      if (path.endsWith('/mappings/mapping'))
        return { ...mapping, status: 'paused', compatibility: 'legacy_single_mode' };
      if (method === 'GET' && path.includes('/mapping-validations')) validationReads.push(path);
      if (path.includes('/mapping-validations'))
        return {
          state: 'complete',
          validation_id: 'validation',
          enumeration_complete: true,
          manifest_sha256: 'manifest',
          expires_at: '2099-01-01T00:00:00Z',
        };
      if (method === 'POST' && path.endsWith('/upgrade-operations')) {
        writes.push(options!.body as Record<string, unknown>);
        if (writes.length === 1) throw Error('Lost start response');
        return { operation_id: objectId, state: 'enumerating' };
      }
      if (method === 'GET' && path.endsWith(objectId))
        return { operation_id: crypto.randomUUID(), state: 'ready' };
      throw Error('Unexpected request');
    });
    await state.open('mapping');
    await state.beginPreparation(folder);
    expect(await state.startVerification()).toBe(false);
    await state.restoreRecovery();
    expect(writes).toHaveLength(1);
    expect(validationReads).toEqual([]);
    expect(await state.verificationRequest('start')).toBe(true);
    expect(writes[1]).toEqual(writes[0]);
    expect(await state.verificationRequest('status')).toBe(false);
    expect(state.verification()).toBeNull();
    expect(await state.reviewPreparation()).toBe(false);
    expect(state.canApprove()).toBe(false);
  });
  it('reads a lost preparation continuation before an explicit resume and never approves a partial scan', async () => {
    const writes: string[] = [];
    let revision = 1;
    const validation = () => ({
      validation_id: 'validation',
      revision,
      state: revision === 3 ? 'complete' : 'scanning',
      enumeration_complete: revision === 3,
      manifest_sha256: revision === 3 ? 'manifest' : null,
      continuation_token: revision === 3 ? null : 'token-' + revision,
      expires_at: '2099-01-01T00:00:00Z',
      observed_count: null,
      total: null,
    });
    const { state } = setup(async (method, path) => {
      if (method === 'POST') writes.push(path);
      if (path.endsWith('/continue')) {
        revision++;
        if (revision === 2) throw Error('lost response');
      }
      return validation();
    });
    await state.beginPreparation(policy);
    expect(state.preparation()?.state).toBe('scanning');
    expect(state.canApprove()).toBe(false);
    expect(await state.resumePreparation()).toBe(false);
    expect(state.preparationUncertain()).toBe(true);
    expect(await state.resumePreparation()).toBe(false);
    await state.checkPreparation();
    expect(state.preparation()?.revision).toBe(2);
    expect(writes).toHaveLength(2);
    expect(state.canResumePreparation()).toBe(true);
    await state.resumePreparation();
    expect(state.preparationComplete()).toBe(true);
    expect(state.canApprove()).toBe(false);
    expect(writes).toHaveLength(3);
  });
  it('keeps an uncertain preparation identity when another creation is requested', async () => {
    const writes: string[] = [];
    const { state } = setup(async (method, path) => {
      if (method === 'POST') {
        writes.push(path);
        throw Error('lost creation response');
      }
      return {
        validation_id: 'same-validation',
        revision: 1,
        state: 'scanning',
        continuation_token: 'token',
        enumeration_complete: false,
        expires_at: '2099-01-01T00:00:00Z',
      };
    });
    await state.beginPreparation(policy);
    await state.beginPreparation({ ...policy, root_id: 'different' });
    expect(state.preparationUncertain()).toBe(true);
    expect(writes).toHaveLength(1);
    await state.checkOperation();
    expect(state.preparation()?.validation_id).toBe('same-validation');
    expect(state.preparedPolicy()?.root_id).toBe('root');
  });
  it('abandons preparation without activating its reviewed policy', async () => {
    const writes: string[] = [];
    const { state } = setup(async (method, path) => {
      if (method === 'POST') writes.push(path);
      return {
        validation_id: 'validation',
        revision: path.endsWith('/abandon') ? 2 : 1,
        state: path.endsWith('/abandon') ? 'cleaning' : 'complete',
        enumeration_complete: true,
        manifest_sha256: 'manifest',
        expires_at: '2099-01-01T00:00:00Z',
      };
    });
    await state.beginPreparation(policy);
    expect(state.preparationComplete()).toBe(true);
    await state.abandonPreparation();
    expect(state.preparation()?.state).toBe('cleaning');
    expect(state.preparationComplete()).toBe(false);
    expect(state.canApprove()).toBe(false);
    expect(writes.map((path) => path.split('/').at(-1))).toEqual([
      'mapping-validations',
      'abandon',
    ]);
  });
  it('honors server denial and invalidates a review when the policy changes', async () => {
    const { state } = setup(async (_method, path) =>
      path.endsWith('/items') ? { ...review, can_apply: false } : receipt,
    );
    await state.prepare(policy);
    expect(state.canApprove()).toBe(false);
    expect(state.review()?.total).toBeNull();
    state.invalidateReview();
    expect(state.review()).toBeNull();
    expect(state.reviewReceipt()).toBeNull();
  });
  it('observes the exact control receipt after a lost response without replaying the command', async () => {
    const bodies: Record<string, unknown>[] = [];
    const { state } = setup(async (method, path, options) => {
      if (method === 'GET')
        return path.includes('/operations/')
          ? {
              kind: 'control',
              receipt: {
                action: 'pause',
                operation_id: bodies[0]['operation_id'],
                control_revision: 10,
                disposition: 'paused',
              },
            }
          : mapping;
      bodies.push(options?.body as Record<string, unknown>);
      throw Error('lost response');
    });
    await state.open('mapping');
    expect(await state.command('pause')).toBe(false);
    expect(state.uncertain()).toBe(true);
    expect(await state.command('pause')).toBe(false);
    expect(await state.checkOperation()).toBe(true);
    expect(bodies).toHaveLength(1);
    expect(bodies[0]['expected_revision']).toBe(9);
  });
  it('recovers a lost initial review through a read-only receipt and rejects a mismatched receipt', async () => {
    let operationId = '',
      valid = false;
    const posts: string[] = [],
      reads: string[] = [];
    const { state } = setup(async (method, path, options) => {
      if (method === 'POST') {
        posts.push(path);
        operationId = (options?.body as Record<string, string>)['operation_id'];
        throw Error('lost review response');
      }
      reads.push(path);
      if (path.includes('/operations/'))
        return {
          kind: 'policy',
          receipt: { ...receipt, operation_id: valid ? operationId : 'another-operation' },
        };
      return review;
    });
    expect(await state.prepare(policy)).toBe(false);
    expect(await state.checkOperation()).toBe(false);
    expect(state.uncertain()).toBe(true);
    expect(state.review()).toBeNull();
    valid = true;
    expect(await state.checkOperation()).toBe(true);
    expect(state.canApprove()).toBe(true);
    expect(posts).toHaveLength(1);
    expect(reads[0]).toBe('/tenants/tenant/content-sources/operations/' + operationId);
  });
  it('recovers an existing mapping review through that mapping operation scope', async () => {
    let operationId = '';
    const reads: string[] = [];
    const { state } = setup(async (method, path, options) => {
      if (method === 'POST') {
        operationId = (options?.body as Record<string, string>)['operation_id'];
        throw Error('lost review response');
      }
      reads.push(path);
      if (path.includes('/operations/'))
        return { kind: 'policy', receipt: { ...receipt, operation_id: operationId } };
      return path.endsWith('/items') ? review : mapping;
    });
    await state.open('mapping');
    await state.prepare(policy);
    await state.checkOperation();
    expect(reads).toContain(
      '/tenants/tenant/content-sources/mappings/mapping/operations/' + operationId,
    );
    expect(state.canApprove()).toBe(true);
  });
  it('rejects a pending review response after the screen is closed in the same session', async () => {
    let finish!: (value: unknown) => void;
    const { state } = setup(async (method) =>
      method === 'POST'
        ? new Promise((resolve) => {
            finish = resolve;
          })
        : review,
    );
    const pending = state.prepare(policy);
    state.close();
    await state.load();
    finish(receipt);
    expect(await pending).toBe(false);
    expect(state.reviewReceipt()).toBeNull();
    expect(state.review()).toBeNull();
  });
  it.each(['other-mapping', 'forbidden'])(
    'does not report apply readiness after a %s refresh',
    async (outcome) => {
      let applied = false,
        finish!: (value: unknown) => void,
        reject!: (error: Error) => void;
      const { state } = setup(async (method, path, options) => {
        if (method === 'POST' && path.endsWith('/mapping-reviews')) return receipt;
        if (method === 'POST') {
          applied = true;
          return {
            ...receipt,
            operation_id: (options!.body as Record<string, string>)['operation_id'],
            action: 'apply',
            disposition: 'accepted',
          };
        }
        if (path.endsWith('/items')) return review;
        if (applied && path.endsWith('/mapping'))
          return new Promise((resolve, fail) => {
            finish = resolve;
            reject = fail;
          });
        return { ...mapping, id: 'other' };
      });
      await state.prepare(policy);
      const approval = state.approve();
      await Promise.resolve();
      await Promise.resolve();
      if (outcome === 'other-mapping') {
        state.close();
        await state.open('other');
        finish(mapping);
      } else reject(Object.assign(new Error('forbidden'), { status: 403 }));
      expect(await approval).toBe(false);
      expect(state.notice()).not.toContain('approved');
      expect(state.detail()?.id).toBe(outcome === 'other-mapping' ? 'other' : undefined);
    },
  );
  it('does not revive protected review data or replay approval after session renewal', async () => {
    let resolve!: (value: unknown) => void;
    let posts = 0;
    const { state, f } = setup(async (method, path) => {
      if (method === 'POST') {
        posts++;
        return receipt;
      }
      if (path.endsWith('/items'))
        return new Promise((done) => {
          resolve = done;
        });
      return mapping;
    });
    const pending = state.prepare(policy);
    await Promise.resolve();
    await Promise.resolve();
    f.authRequired.set(true);
    TestBed.tick();
    f.authRequired.set(false);
    TestBed.tick();
    resolve(review);
    await pending;
    expect(state.review()).toBeNull();
    expect(state.canApprove()).toBe(false);
    expect(state.uncertain()).toBe(false);
    expect(posts).toBe(1);
  });
});

describe('table correspondence authority', () => {
  const folderMapping: SourceMapping = {
    ...mapping,
    policy: {
      ...policy,
      schema_version: 2,
      source_kind: 'folder',
      processing_policy: {
        kind: 'by_file_type',
        routing_revision: 'routing',
        included_formats: ['.xlsx'],
        available_formats: ['.xlsx'],
        processing_revision: 'processing',
        processor_revisions: { dataset: 'processor' },
      },
    },
  };
  const item = {
    id: 'work',
    object_id: 'object',
    generation: 2,
    remote_version: 'v2',
    kind: 'file' as const,
    name: 'Budget.xlsx',
    relative_path: ['Budget.xlsx'],
    status: 'conflict' as const,
    error_code: 'SOURCE_MEMBER_REVIEW_REQUIRED',
    source_id: 'source',
    asset_id: 'dataset',
    attempt_id: null,
    updated_at: '2026-11-14T00:00:00Z',
    resolved_mode: 'dataset' as const,
  };
  const preview = {
    object_id: 'object',
    remote_version: 'v2',
    mapping_revision: 4,
    processing_revision: 'processing',
    content_sha256: 'content',
    baseline_sha256: 'baseline',
    new_locator_set_sha256: 'locators',
    parser_fingerprint: 'parser',
    previous_members: [
      { table_id: 'table', catalog_table_id: 'catalog', locator: 'root', name: 'Previous' },
    ],
    new_members: [{ locator: 'root', name: 'Incoming', ambiguous: false }],
  };
  const resolution = {
    object_id: 'object',
    remote_version: 'v2',
    content_sha256: 'content',
    baseline_sha256: 'baseline',
    new_locator_set_sha256: 'locators',
    replacements: [{ new_locator: 'root', previous_table_id: 'table' }],
    removed_table_ids: [],
  };
  it.each([
    'processing_revision',
    'content_sha256',
    'baseline_sha256',
    'new_locator_set_sha256',
    'parser_fingerprint',
    'mapping_revision',
    'remote_version',
  ] as const)(
    'discards choices when refreshed %s changed, without reviewing or applying a policy',
    async (field) => {
      let previews = 0;
      const calls: string[] = [];
      const { state } = setup(async (_method, path) => {
        calls.push(path);
        if (path.endsWith('/replacement-preview'))
          return ++previews === 1
            ? preview
            : { ...preview, [field]: field === 'mapping_revision' ? 5 : 'changed' };
        return folderMapping;
      });
      await state.open('mapping');
      await state.reviewTables(item);
      expect(state.replacement()?.previous_members[0].name).toBe('Previous');
      expect(await state.reviewReplacement(resolution)).toBe(false);
      expect(state.replacement()).toBeNull();
      expect(state.error()).toContain('Table details changed');
      expect(calls.filter((path) => path.endsWith('/reviews') || path.endsWith('/apply'))).toEqual(
        [],
      );
    },
  );
  it('rechecks exact file evidence before creating the existing policy review with supported bindings', async () => {
    const posts: { path: string; body: unknown }[] = [];
    let reviewedPolicy: unknown;
    const { state } = setup(async (method, path, options) => {
      if (method === 'POST') posts.push({ path, body: options?.body });
      if (path.endsWith('/replacement-preview')) return preview;
      if (path.endsWith('/reviews')) {
        reviewedPolicy = options?.body;
        return receipt;
      }
      if (path.endsWith('/items')) return { ...review, normalized_policy: reviewedPolicy };
      return folderMapping;
    });
    await state.open('mapping');
    await state.reviewTables(item);
    expect(await state.reviewReplacement(resolution)).toBe(true);
    expect(posts.map((call) => call.path.split('/').at(-1))).toEqual([
      'replacement-preview',
      'replacement-preview',
      'reviews',
    ]);
    expect(posts[2].body).toMatchObject({
      schema_version: 2,
      root_id: 'root',
      expected_revision: 4,
      replacement_resolutions: [resolution],
    });
    expect((posts[2].body as { processing_policy: unknown }).processing_policy).toEqual({
      kind: 'by_file_type',
      routing_revision: 'routing',
      included_formats: ['.xlsx'],
    });
    expect(state.review()?.normalized_policy.replacement_resolutions).toEqual([resolution]);
  });
  it.each(['organization', 'denied'] as const)(
    'clears protected preview after %s change',
    async (variant) => {
      let deny = false;
      const { state, f } = setup(async (_method, path) => {
        if (path.endsWith('/replacement-preview')) {
          if (deny) throw new KoinonError(403, 'DENIED', 'Denied');
          return preview;
        }
        return folderMapping;
      });
      await state.open('mapping');
      await state.reviewTables(item);
      if (variant === 'organization')
        f.context.set({ subject: 'other', tenants: [], workspaces: [], memberships: [] });
      else {
        deny = true;
        await state.reviewReplacement(resolution);
      }
      expect(state.replacement()).toBeNull();
      expect(state.replacementFile()).toBeNull();
    },
  );
  it('ignores a pending preview after an account or context switch', async () => {
    let finish!: (value: unknown) => void;
    const { state, f } = setup(async (_method, path) =>
      path.endsWith('/replacement-preview')
        ? new Promise((resolve) => {
            finish = resolve;
          })
        : folderMapping,
    );
    await state.open('mapping');
    const pending = state.reviewTables(item);
    f.context.set({ subject: 'other', tenants: [], workspaces: [], memberships: [] });
    finish(preview);
    expect(await pending).toBe(false);
    expect(state.replacement()).toBeNull();
  });
  it('keeps the selected review and stops further approval when the processor goes offline during apply', async () => {
    let applyCount = 0;
    const { state } = setup(async (_method, path) => {
      if (path.endsWith('/reviews')) return receipt;
      if (path.endsWith('/items')) return { ...review, normalized_policy: folderMapping.policy };
      if (path.endsWith('/apply')) {
        applyCount++;
        throw new KoinonError(503, 'SOURCE_PROCESSING_UNAVAILABLE', 'Unavailable');
      }
      return folderMapping;
    });
    await state.open('mapping');
    await state.prepare(folderMapping.policy);
    expect(state.canApprove()).toBe(true);
    expect(await state.approve()).toBe(false);
    expect(state.uncertain()).toBe(false);
    expect(state.review()?.review_id).toBe(receipt.policy_id);
    expect(state.canApprove()).toBe(false);
    expect(await state.approve()).toBe(false);
    expect(applyCount).toBe(1);
    await state.loadReview();
    expect(state.canApprove()).toBe(true);
    expect(applyCount).toBe(1);
  });
  it('uses the selected folder review when other processing is unavailable and rejects an expired review', async () => {
    let reviewedPolicy: unknown;
    const { state } = setup(async (_method, path, options) => {
      if (path.endsWith('/replacement-preview')) return preview;
      if (path.endsWith('/reviews')) {
        reviewedPolicy = options?.body;
        return receipt;
      }
      if (path.endsWith('/items')) return { ...review, normalized_policy: reviewedPolicy };
      if (path.endsWith('/capabilities')) return { folder_creation_available: false };
      return folderMapping;
    });
    await state.open('mapping');
    await state.loadCapabilities();
    await state.reviewTables(item);
    await state.reviewReplacement(resolution);
    expect(state.canApprove()).toBe(true);
    state.clock.set(Date.parse('2100-01-01T00:00:00Z'));
    TestBed.tick();
    expect(state.canApprove()).toBe(false);
    expect(state.replacement()).toBeNull();
    expect(state.replacementAccepted()).toBe(false);
  });
});
