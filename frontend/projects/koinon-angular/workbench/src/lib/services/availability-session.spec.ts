// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
import { signal } from '@angular/core';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { KoinonTransport, RequestOptions } from '@fireflyframework/koinon-sdk';
import type { AssetAvailability } from '@fireflyframework/koinon-sdk/availability';
import type { KoinonFacade } from '../koinon-facade';
import type { KoinonClientContext } from './client-context';
import { AvailabilitySession } from './availability-session';
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });
const value: AssetAvailability = {
  phase: 'complete',
  revision: { source_version_id: 'v1' },
  read: { state: 'ready', reason: 'CURRENT_TEXT_RECORDED' },
  search: { state: 'pending', reason: 'ACTIVE_INDEX_INCOMPLETE' },
  query: { state: 'not_applicable', reason: 'DOCUMENT' },
};
function fixture(transport: KoinonTransport) {
  const pair = signal<KoinonTransport | null>(transport);
  const revision = signal(0);
  const context = signal({ subject: 'actor-a' });
  const scope = {
    context,
    tenantId: signal('tenant'),
    workspaceId: signal('workspace'),
    projectId: signal('project'),
    parentId: signal('folder'),
    readerSources: signal<null|[]>(null),
    readerRevision: signal(0),
    permissions: signal(new Set(['catalog:read'])),
    authRequired: signal(false),
  };
  const client = { revision, getTransport: () => pair() };
  return {
    scope,
    pair,
    revision,
    state: new AvailabilitySession(
      scope as unknown as KoinonFacade,
      client as unknown as KoinonClientContext,
    ),
  };
}
describe('bounded current-actor availability', () => {
  it('continues automatic observation beyond a minute and while search is still pending', async () => {
    vi.useFakeTimers();
    const request = vi.fn(async () => ({ observed_at: '2026-11-03T00:00:00Z', items: { one: value } }));
    const { state } = fixture({ request } as unknown as KoinonTransport);
    state.sync();
    const stop = state.watch('one');
    await vi.advanceTimersByTimeAsync(70000);
    expect(request.mock.calls.length).toBeGreaterThan(12);
    stop();
    const calls = request.mock.calls.length;
    await vi.advanceTimersByTimeAsync(60000);
    expect(request).toHaveBeenCalledTimes(calls);
  });
  it('retains last observations as stale and automatically recovers after read failure', async () => {
    vi.useFakeTimers();
    let fail = false;
    const request = vi.fn(async () => {
      if (fail) throw Error('503');
      return { observed_at: '2026-11-03T00:00:00Z', items: { one: value } };
    });
    const { state } = fixture({ request } as unknown as KoinonTransport);
    state.sync();
    const stop = state.watch('one');
    await vi.advanceTimersByTimeAsync(0);
    fail = true;
    await vi.advanceTimersByTimeAsync(5000);
    expect(state.get('one')?.read?.state).toBe('ready');
    expect(state.stale()).toBe(true);
    fail = false;
    await vi.advanceTimersByTimeAsync(29999);
    expect(request).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(request).toHaveBeenCalledTimes(3);
    expect(state.stale()).toBe(false);
    stop();
  });
  it('backs off hidden views and rechecks account authority on focus', async () => {
    vi.useFakeTimers();
    const visible = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    const request = vi.fn(async () => ({ observed_at: 'now', items: { one: value } }));
    const { state, scope, pair } = fixture({ request } as unknown as KoinonTransport);
    state.sync();
    const stop = state.watch('one');
    await vi.advanceTimersByTimeAsync(29999);
    expect(request).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(request).toHaveBeenCalledTimes(2);
    scope.context.set({ subject: 'actor-b' });
    pair.set(null);
    visible.mockReturnValue('visible');
    window.dispatchEvent(new Event('focus'));
    await vi.advanceTimersByTimeAsync(60000);
    expect(state.get('one')).toBeUndefined();
    expect(request).toHaveBeenCalledTimes(2);
    stop();
  });
  it('does not overlap a new visible row request with an in-flight observation', async () => {
    let finish!: (v: unknown) => void;
    const request = vi.fn(() => new Promise((resolve) => { finish = resolve; }));
    const { state } = fixture({ request } as unknown as KoinonTransport);
    state.sync();
    const one = state.watch('one');
    await vi.waitFor(() => expect(request).toHaveBeenCalledOnce());
    const two = state.watch('two');
    await Promise.resolve();
    expect(request).toHaveBeenCalledOnce();
    finish({ observed_at: 'now', items: { one: value } });
    await vi.waitFor(() => expect(request).toHaveBeenCalledTimes(2));
    finish({ observed_at: 'later', items: { one: value, two: value } });
    await vi.waitFor(() => expect(state.get('two')).toBeDefined());
    one(); two();
  });
  it('batches visible rows and never equates text availability with search readiness', async () => {
    const request = vi.fn<
      (method: string, path: string, options: RequestOptions) => Promise<unknown>
    >(async () => ({
      observed_at: '2026-11-01T00:00:00Z',
      items: { one: value, two: value },
    }));
    const { state } = fixture({ request } as unknown as KoinonTransport);
    state.sync();
    const one = state.watch('one');
    const two = state.watch('two');
    await vi.waitFor(() => expect(request).toHaveBeenCalledOnce());
    expect(request.mock.calls[0]![2].body).toEqual({
      asset_ids: ['one', 'two'],
      workspace_id: 'workspace',
      reader_source_connections:null,
    });
    await vi.waitFor(() => expect(state.get('one')?.search?.state).toBe('pending'));
    one();
    two();
    expect(state.get('one')).toBeUndefined();
  });
  it('discards actor A after B is bound without a paired transport, then accepts only B', async () => {
    let finish!: (value: unknown) => void;
    const request = vi.fn<
      (method: string, path: string, options: RequestOptions) => Promise<unknown>
    >(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const { state, pair, revision, scope } = fixture({ request } as unknown as KoinonTransport);
    state.sync();
    const stop = state.watch('one');
    await vi.waitFor(() => expect(request).toHaveBeenCalledOnce());
    const signal = request.mock.calls[0]![2].signal!;
    scope.context.set({ subject: 'actor-b' });
    pair.set(null);
    revision.update((x) => x + 1);
    expect(state.get('one')).toBeUndefined();
    state.sync();
    expect(signal.aborted).toBe(true);
    finish({ observed_at: '2026-11-01T00:00:00Z', items: { one: value } });
    await Promise.resolve();
    expect(state.get('one')).toBeUndefined();
    expect(request).toHaveBeenCalledOnce();
    const b = vi.fn<(method: string, path: string, options: RequestOptions) => Promise<unknown>>(
      async () => ({
        observed_at: '2026-11-01T01:00:00Z',
        items: { one: { ...value, revision: { source_version_id: 'b' } } },
      }),
    );
    pair.set({ request: b } as unknown as KoinonTransport);
    revision.update((x) => x + 1);
    state.sync();
    await vi.waitFor(() => expect(state.get('one')?.revision?.source_version_id).toBe('b'));
    stop();
  });
  it('clears an observation when current authority context is replaced even for the same subject', async () => {
    const request = vi.fn<
      (method: string, path: string, options: RequestOptions) => Promise<unknown>
    >(async () => ({
      observed_at: '2026-11-01T00:00:00Z',
      items: { one: value },
    }));
    const { state, scope } = fixture({ request } as unknown as KoinonTransport);
    state.sync();
    const stop = state.watch('one');
    await vi.waitFor(() => expect(state.get('one')).toBeDefined());
    scope.context.set({ subject: 'actor-a' });
    expect(state.get('one')).toBeUndefined();
    stop();
  });
});

it('uses local-only availability and immediately hides observations when reader choice changes', async () => {
  vi.useFakeTimers();
  const request = vi.fn<
    (method: string, path: string, options: RequestOptions) => Promise<unknown>
  >().mockResolvedValue({ observed_at: 'now', items: { one: value } });
  const { state, scope } = fixture({ request } as unknown as KoinonTransport);
  scope.readerSources.set([]);
  state.sync();
  const stop = state.watch('one');
  await vi.advanceTimersByTimeAsync(0);
  expect(state.get('one')).toBeDefined();
  expect(request.mock.calls[0][2].body).toMatchObject({ reader_source_connections: [] });
  scope.readerSources.set(null);
  expect(state.get('one')).toBeUndefined();
  stop();
});
