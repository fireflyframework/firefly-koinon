// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import type { Type } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import {
  KoinonClient,
  KoinonError,
  type HttpMethod,
  type KoinonTransport,
  type RequestOptions,
} from '@fireflyframework/koinon-sdk';
import {
  KoinonFacade,
  KoinonI18n,
  provideKoinonClient,
} from '@fireflyframework/koinon-angular/workbench/core';
import { KoinonReaderSourceSelector } from './reader-source-selector';
import { KoinonConnectedSources } from './connected-sources';
import { KoinonSynchronizationPage } from './synchronization-page';
import { KoinonSourceBrowser } from './source-browser';
const account = {
  id: 'account',
  provider: 'google_drive',
  status: 'connected',
  revision: 1,
  account: { provider: 'google_drive', subject: 'private-subject', tenant_id: 'private-tenant' },
  display_name: 'Research account',
  display_address: 'person@example.test',
  display_address_verified: true,
};
const capabilities = {
  accounts_available: true,
  inbound_only: true,
  synchronization_available: false,
  folder_creation_available: true,
  folder_processing: {
    routing_revision: 'routing-1',
    routes: [{ format: '.pdf', mode: 'document', processor_revision: 'processor-1' }],
    processing: [],
    exports: [],
  },
  providers: [
    {
      provider: 'google_drive',
      display_name: 'Google Drive',
      consent_available: false,
      unavailable_reason: 'not_configured',
    },
  ],
  modes: ['document'],
  formats: [{ extension: '.pdf', mode: 'document' }],
  schedule: {
    min_interval_seconds: 900,
    max_interval_seconds: 604800,
    calendar_timezones: 'iana',
    max_calendar_weekdays: 7,
  },
};
async function mount<T>(
  component: Type<T>,
  handler?: (method: HttpMethod, path: string, options?: RequestOptions) => Promise<unknown>,
) {
  const transport: KoinonTransport = {
    request: <R>(method: HttpMethod, path: string, options?: RequestOptions) =>
      (handler
        ? handler(method, path, options)
        : Promise.resolve(
            path.endsWith('reader-selection')
              ? { revision: 0, connections: [] }
              : path.endsWith('capabilities')
                ? capabilities
                : { items: [account], next_cursor: null, synchronization_available: false },
          )) as Promise<R>,
    stream: () => {
      throw Error('Unexpected stream');
    },
  };
  await TestBed.configureTestingModule({
    imports: [component],
    providers: [KoinonFacade, ...provideKoinonClient(new KoinonClient({ transport }), transport)],
  }).compileComponents();
  const f = TestBed.inject(KoinonFacade);
  f.tenantId.set('tenant');
  f.context.set({ subject: 'reader', tenants: [], workspaces: [], memberships: [] });
  const fixture = TestBed.createComponent(component);
  fixture.detectChanges();
  await fixture.whenStable();
  return { fixture, f, root: fixture.nativeElement as HTMLElement };
}
describe('source interface behavior', () => {
  beforeEach(() => sessionStorage.clear());
  it('replaces model setup guidance with outage guidance when a review is rechecked', async () => {
    const policy = {
      schema_version: 1 as const,
      mode: 'document' as const,
      formats: ['.pdf'],
      connection_id: 'account',
      drive_id: 'drive',
      root_id: 'root',
      recursive: true,
      hierarchy: 'preserve' as const,
      excluded_ids: [],
      removal_policy: 'pause_for_review' as const,
      schedule: { kind: 'manual' as const },
      destination: { workspace_id: 'workspace', project_id: 'project', parent_id: 'folder' },
    };
    let reason = 'not_configured';
    const { fixture, root } = await mount(KoinonSynchronizationPage, async (_method, path) => {
      if (path.endsWith('/capabilities'))
        return { ...capabilities, synchronization_available: true };
      if (path.endsWith('/mapping-reviews'))
        return {
          mapping_id: 'mapping',
          policy_id: 'review',
          result_policy_revision: 1,
          review_digest: 'digest',
          review_expires_at: '2099-01-01T00:00:00Z',
        };
      if (path.endsWith('/mapping-reviews/review/items'))
        return {
          review_id: 'review',
          policy_revision: 1,
          review_digest: 'digest',
          expires_at: '2099-01-01T00:00:00Z',
          normalized_policy: policy,
          enumeration_complete: true,
          can_apply: false,
          items: [],
          next_cursor: null,
          destination: { segments: [] },
          processing_unavailable_reason: reason,
          missing_processing_roles: ['documents.embedding'],
        };
      return { items: [], next_cursor: null };
    });
    await fixture.componentInstance.state.prepare(policy);
    fixture.componentInstance.show('review');
    fixture.detectChanges();
    expect(root.textContent).toContain('This workspace needs an embedding model for documents');
    expect(root.textContent).toContain('Ask an administrator to set up model assignments');
    expect(
      [...root.querySelectorAll('button')].map((button) => button.textContent.trim()),
    ).not.toContain('Open model assignments');
    reason = 'unavailable';
    const retry = [...root.querySelectorAll('button')].find(
      (button) => button.textContent.trim() === 'Try again',
    )!;
    retry.click();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(root.textContent).toContain('Processing for this folder is temporarily unavailable.');
    expect(root.textContent).not.toContain('embedding model');
  });
  it('rechecks a paused folder before showing the processing upgrade and preserves an active or single-file mapping', async () => {
    let status = 'paused',
      compatibility = 'legacy_single_mode';
    const policy = {
      schema_version: 1,
      mode: 'document',
      formats: ['.pdf'],
      excluded_ids: [],
      connection_id: 'account',
      drive_id: 'drive',
      root_id: 'root',
      recursive: true,
      hierarchy: 'preserve',
      removal_policy: 'pause_for_review',
      schedule: { kind: 'manual' },
      destination: { workspace_id: 'space', project_id: 'project', parent_id: 'folder' },
    };
    const writes: string[] = [];
    const { fixture, root } = await mount(KoinonSynchronizationPage, async (method, path) => {
      if (method !== 'GET') writes.push(path);
      if (path.endsWith('/capabilities'))
        return { ...capabilities, synchronization_available: true };
      if (path.endsWith('/mappings/mapping'))
        return {
          id: 'mapping',
          revision: 3,
          policy_revision: 3,
          latest_review_revision: 3,
          control_revision: 5,
          connection_id: 'account',
          policy,
          status,
          compatibility,
          can_resume: status === 'paused',
          can_sync: false,
          can_pause: status === 'active',
          can_retire: true,
          presentation: {
            source_root: { name: 'Research', relative_path: [] },
            destination: { segments: [] },
            unavailable_reason: null,
          },
        };
      return { items: path.endsWith('/connections') ? [account] : [], next_cursor: null };
    });
    const page = fixture.componentInstance;
    const update = () =>
      Array.from(root.querySelectorAll('button')).find(
        (b) => b.textContent.trim() === 'Review file processing',
      );
    page.open('mapping');
    await fixture.whenStable();
    fixture.detectChanges();
    expect(update()).toBeDefined();
    status = 'active';
    update()!.click();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(page.screen()).toBe('detail');
    expect(update()).toBeUndefined();
    status = 'paused';
    compatibility = 'legacy_file';
    page.open('mapping');
    await fixture.whenStable();
    fixture.detectChanges();
    expect(update()).toBeUndefined();
    expect(writes).toEqual([]);
  });
  it('keeps new folder setup unavailable when no folder processors are configured', async () => {
    const { fixture, root } = await mount(KoinonSynchronizationPage, async (_method, path) =>
      path.endsWith('capabilities')
        ? {
            ...capabilities,
            synchronization_available: true,
            folder_creation_available: false,
            folder_processing: null,
          }
        : { items: path.endsWith('/connections') ? [account] : [], next_cursor: null },
    );
    fixture.componentInstance.begin();
    fixture.detectChanges();
    expect(fixture.componentInstance.screen()).toBe('list');
    expect(root.textContent).toContain('Folder synchronization is not available');
  });
  it('keeps a selected folder when a file is inspected and clears exclusions on root replacement', async () => {
    const { fixture } = await mount(KoinonSourceBrowser);
    fixture.componentRef.setInput('connection', account);
    fixture.detectChanges();
    await fixture.whenStable();
    const browser = fixture.componentInstance;
    const folder = {
      item_id: 'folder',
      name: 'Team',
      kind: 'folder' as const,
      version: '1',
      mime_type: 'folder',
      size_bytes: null,
      parents: [],
      can_download: null,
      modified_at: null,
    };
    const file = { ...folder, item_id: 'file', name: 'Guide.pdf', kind: 'file' as const };
    browser.select(folder);
    browser.exclude(file, true);
    browser.select(file);
    expect(browser.selected()?.item_id).toBe('folder');
    expect(browser.excluded().map((item) => item.item_id)).toEqual(['file']);
    browser.select({ ...folder, item_id: 'another', name: 'Other team' });
    expect(browser.selected()?.item_id).toBe('another');
    expect(browser.excluded()).toEqual([]);
  });
  it('leaves setup with only actor-bound safe inputs and opaque selection identifiers', async () => {
    const { fixture, root } = await mount(KoinonSynchronizationPage, async (_method, path) =>
      path.endsWith('capabilities')
        ? { ...capabilities, synchronization_available: true }
        : { items: path.endsWith('/connections') ? [account] : [], next_cursor: null },
    );
    const page = fixture.componentInstance;
    page.begin();
    page.connectionId.set('account');
    fixture.detectChanges();
    await fixture.whenStable();
    page.scheduleKind.set('weekly');
    page.timezone.set('Europe/Madrid');
    page.localTime.set('09:30');
    page.weekdays.set([1, 3]);
    page.destination.set({ workspace_id: 'space', project_id: 'project', parent_id: 'folder' });
    page.destinationName.set('PRIVATE_DESTINATION');
    page.source.set({
      driveId: 'drive',
      root: {
        item_id: 'root',
        name: 'PRIVATE_ROOT',
        kind: 'folder',
        version: 'current',
        size_bytes: null,
        mime_type: 'folder',
        parents: [],
        can_download: null,
        modified_at: null,
      },
      excluded: [],
    });
    let draft: unknown;
    const legacyRequests: unknown[] = [];
    page.accountsRequested.subscribe((value) => legacyRequests.push(value));
    page.setupAccountsRequested.subscribe((value) => (draft = value));
    fixture.detectChanges();
    [...root.querySelectorAll<HTMLButtonElement>('button')]
      .find((button) => button.textContent?.trim() === 'Connected sources')!
      .click();
    expect(draft).toMatchObject({
      authority: page.state.identity(),
      screen: 'content',
      selection: { driveId: 'drive', rootId: 'root', excludedIds: [] },
      inputs: {
        connectionId: 'account',
        scheduleKind: 'weekly',
        timezone: 'Europe/Madrid',
        localTime: '09:30',
        weekdays: [1, 3],
      },
    });
    expect(JSON.stringify(draft)).not.toContain('PRIVATE_');
    expect(JSON.stringify(draft)).not.toContain('person@example.test');
    expect(legacyRequests).toEqual([undefined]);
  });
  it('makes receipt lookup the only primary action after an unknown start', async () => {
    const { fixture, root } = await mount(KoinonSynchronizationPage, async (method, path) => {
      if (method === 'POST') throw new Error('response lost');
      if (path.endsWith('capabilities'))
        return { ...capabilities, synchronization_available: true };
      if (path.endsWith('/connections')) return { items: [account], next_cursor: null };
      if (path.endsWith('/mappings/mapping'))
        return {
          id: 'mapping',
          status: 'active',
          control_revision: 9,
          can_sync: true,
          policy: {
            mode: 'document',
            hierarchy: 'preserve',
            recursive: true,
            formats: ['.pdf'],
            schedule: { kind: 'manual' },
            removal_policy: 'pause_for_review',
          },
          presentation: {
            source_root: { name: 'Policies' },
            destination: { segments: [] },
            unavailable_reason: null,
          },
        };
      return { items: [], next_cursor: null };
    });
    fixture.componentInstance.open('mapping');
    await fixture.whenStable();
    await fixture.componentInstance.state.command('sync');
    fixture.detectChanges();
    const primary = [...root.querySelectorAll<HTMLButtonElement>('button.primary')];
    expect(primary.map((button) => button.textContent?.trim())).toEqual(['Check request']);
    expect(primary[0].disabled).toBe(false);
  });
  it.each([false, true])(
    'restores only safe setup inputs after an account detour; changed organization=%s',
    async (changedOrganization) => {
      const writes: string[] = [];
      const { fixture, f } = await mount(KoinonSynchronizationPage, async (method, path) => {
        if (method !== 'GET') writes.push(path);
        return path.endsWith('capabilities')
          ? { ...capabilities, synchronization_available: true }
          : { items: path.endsWith('/connections') ? [account] : [], next_cursor: null };
      });
      const page = fixture.componentInstance;
      page.begin();
      page.connectionId.set('account');
      page.scheduleKind.set('weekly');
      page.timezone.set('Europe/Madrid');
      page.localTime.set('09:30');
      page.weekdays.set([1, 3]);
      page.source.set({
        driveId: 'drive',
        root: {
          item_id: 'root',
          name: 'PRIVATE_ROOT',
          kind: 'folder',
          version: 'current',
          size_bytes: null,
          mime_type: 'folder',
          parents: [],
          can_download: null,
          modified_at: null,
        },
        excluded: [],
      });
      let draft: unknown;
      page.setupAccountsRequested.subscribe((value) => (draft = value));
      page.openAccounts();
      fixture.destroy();
      if (changedOrganization) f.tenantId.set('another-tenant');
      const returned = TestBed.createComponent(KoinonSynchronizationPage);
      returned.componentRef.setInput('returnDraft', draft);
      returned.detectChanges();
      await returned.whenStable();
      expect(returned.componentInstance.screen()).toBe(changedOrganization ? 'list' : 'content');
      expect(returned.componentInstance.scheduleKind()).toBe(
        changedOrganization ? 'manual' : 'weekly',
      );
      expect(returned.componentInstance.sourceRecheck()).toBe(!changedOrganization);
      expect(returned.componentInstance.source()).toBeNull();
      expect(returned.componentInstance.state.canApprove()).toBe(false);
      expect(returned.nativeElement.textContent).not.toContain('PRIVATE_ROOT');
      expect(writes).toEqual([]);
    },
  );
  it('does not describe an access-denied synchronization list as an empty list', async () => {
    const { root } = await mount(KoinonSynchronizationPage, async (_method, path) => {
      if (path.endsWith('capabilities'))
        return { ...capabilities, synchronization_available: true };
      if (path.endsWith('/connections')) return { items: [account], next_cursor: null };
      throw Object.assign(new Error('forbidden'), { status: 403 });
    });
    expect(root.textContent).toContain('Access changed. Check your account and try again.');
    expect(root.textContent).not.toContain('No synchronizations yet.');
    const buttons = [...root.querySelectorAll<HTMLButtonElement>('button')];
    expect(
      buttons
        .find((button) => button.textContent?.trim() === 'Try again')
        ?.classList.contains('primary'),
    ).toBe(true);
    expect(
      buttons
        .find((button) => button.textContent?.trim() === 'New synchronization')
        ?.classList.contains('primary'),
    ).toBe(false);
  });
  it('drops returned setup when destination authorization discovers an expired session', async () => {
    const { fixture, f } = await mount(KoinonSynchronizationPage, async (_method, path) => {
      if (path.endsWith('/read')) throw Object.assign(new Error('expired'), { status: 401 });
      return path.endsWith('capabilities')
        ? { ...capabilities, synchronization_available: true }
        : { items: path.endsWith('/connections') ? [account] : [], next_cursor: null };
    });
    fixture.componentInstance.begin();
    fixture.componentInstance.destination.set({
      workspace_id: 'space',
      project_id: 'project',
      parent_id: 'folder',
    });
    let draft: unknown;
    fixture.componentInstance.setupAccountsRequested.subscribe((value) => (draft = value));
    fixture.componentInstance.openAccounts();
    fixture.destroy();
    const returned = TestBed.createComponent(KoinonSynchronizationPage);
    returned.componentRef.setInput('returnDraft', draft);
    returned.detectChanges();
    await returned.whenStable();
    expect(f.authRequired()).toBe(true);
    expect(returned.componentInstance.destination()).toBeNull();
    expect(returned.nativeElement.textContent).not.toContain('Research account');
  });
  it('edits the current synchronization with freshly checked names and retained rules, then cancels without writes', async () => {
    const policy = {
      connection_id: 'account',
      drive_id: 'drive',
      root_id: 'root',
      destination: { workspace_id: 'space', project_id: 'project', parent_id: 'folder' },
      schema_version: 1,
      mode: 'document',
      hierarchy: 'preserve',
      recursive: true,
      formats: ['.pdf'],
      excluded_ids: [],
      removal_policy: 'pause_for_review',
      schedule: { kind: 'calendar', timezone: 'Europe/Madrid', time: '09:30', weekdays: [1, 3] },
    };
    let mappingReads = 0;
    const writes: string[] = [];
    const { fixture, root } = await mount(KoinonSynchronizationPage, async (method, path) => {
      if (method !== 'GET') writes.push(path);
      if (path.endsWith('capabilities'))
        return { ...capabilities, synchronization_available: true };
      if (path.endsWith('/connections')) return { items: [account], next_cursor: null };
      if (path.endsWith('/mappings/mapping')) {
        mappingReads++;
        return {
          id: 'mapping',
          revision: 4,
          policy_revision: 4,
          latest_review_revision: 4,
          control_revision: 9,
          connection_id: 'account',
          status: 'active',
          policy,
          operational: {
            observed_at: '2026-11-13T08:00:00Z',
            policy_revision: 4,
            current_run: null,
            latest_run: null,
            last_complete_check: {
              run_id: 'check',
              policy_revision: 4,
              checked_at: '2026-11-12T08:00:00Z',
              kind: 'changes',
            },
            last_successful_sync: {
              run_id: 'done',
              policy_revision: 4,
              finished_at: '2026-11-11T08:00:00Z',
              outcome: 'no_changes',
            },
            next_check_at: null,
            schedule_state: 'manual',
            dispatch_retry_not_before: null,
            status_reason: null,
          },
          presentation: {
            source_root: {
              name: mappingReads === 1 ? 'Old folder name' : 'Current folder name',
              relative_path: [],
            },
            destination: {
              segments: [{ id: 'folder', kind: 'collection', name: 'Current destination' }],
            },
            unavailable_reason: null,
          },
        };
      }
      return { items: [], next_cursor: null };
    });
    fixture.componentInstance.open('mapping');
    await fixture.whenStable();
    fixture.detectChanges();
    expect(root.textContent).toContain('Last complete source check');
    expect(root.textContent).toContain('Last successful synchronization');
    expect(root.textContent).toContain('No changes found');
    expect(root.querySelector('time[datetime="2026-11-12T08:00:00Z"]')).not.toBeNull();
    fixture.componentInstance.edit();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(mappingReads).toBe(2);
    expect(root.querySelector('h1')?.textContent).toContain('Edit synchronization');
    expect(root.textContent).toContain('Current folder name');
    expect(root.textContent).not.toContain('Old folder name');
    expect(root.querySelector<HTMLSelectElement>('select')?.value).toBe('account');
    expect(
      [...root.querySelectorAll('button')].some(
        (button) => button.textContent?.trim() === 'Change source',
      ),
    ).toBe(false);
    expect(fixture.componentInstance.destination()).toEqual(policy.destination);
    expect(fixture.componentInstance.scheduleKind()).toBe('weekly');
    expect(fixture.componentInstance.weekdays()).toEqual([1, 3]);
    fixture.componentInstance.localTime.set('11:00');
    fixture.componentInstance.changed();
    const cancel = [...root.querySelectorAll<HTMLButtonElement>('button')].find(
      (button) => button.textContent?.trim() === 'Cancel changes',
    );
    expect(cancel).toBeDefined();
    cancel!.click();
    await fixture.whenStable();
    expect(fixture.componentInstance.screen()).toBe('detail');
    expect(fixture.componentInstance.state.detail()?.policy.schedule).toEqual(policy.schedule);
    expect(mappingReads).toBe(2);
    expect(writes).toEqual([]);
  });
  it('keeps a prepared edit bound to its freshly authorized root through account return and backward navigation', async () => {
    const accepted = {
      schema_version: 1,
      connection_id: 'account',
      drive_id: 'immutable-drive',
      root_id: 'immutable-root',
      destination: { workspace_id: 'space', project_id: 'project', parent_id: 'folder' },
      mode: 'document',
      hierarchy: 'preserve',
      recursive: true,
      formats: ['.pdf'],
      excluded_ids: ['excluded'],
      removal_policy: 'pause_for_review',
      schedule: { kind: 'calendar', timezone: 'Europe/Madrid', time: '09:30', weekdays: [1, 3] },
    };
    const writes: { path: string; body: unknown }[] = [];
    let mappingReads = 0;
    const { fixture, f } = await mount(KoinonSynchronizationPage, async (method, path, options) => {
      if (method !== 'GET' && !path.endsWith('/read')) writes.push({ path, body: options?.body });
      if (path.endsWith('capabilities'))
        return { ...capabilities, synchronization_available: true };
      if (path.endsWith('/connections')) return { items: [account], next_cursor: null };
      if (path.endsWith('/mappings/mapping')) {
        mappingReads++;
        return {
          id: 'mapping',
          policy_revision: 4,
          latest_review_revision: 4,
          control_revision: 9,
          connection_id: 'account',
          policy: accepted,
          status: 'active',
          presentation: {
            source_root: {
              name: mappingReads < 3 ? 'Previous source label' : 'Fresh source label',
              relative_path: [],
            },
            destination: {
              segments: [{ id: 'folder', kind: 'collection', name: 'Fresh destination' }],
            },
            unavailable_reason: null,
          },
        };
      }
      if (path.endsWith('/mapping-validations') || path.endsWith('/mapping-validations/validation'))
        return {
          validation_id: 'validation',
          revision: 1,
          state: 'complete',
          expires_at: '2099-01-01T00:00:00Z',
          enumeration_complete: true,
          manifest_sha256: 'manifest',
          continuation_token: null,
        };
      if (path.endsWith('/read'))
        return {
          id: 'folder',
          kind: 'collection',
          status: 'ready',
          workspace_id: 'space',
          project_id: 'project',
          name: 'Fresh destination',
        };
      return { items: [], next_cursor: null };
    });
    f.context.set({
      subject: 'reader',
      tenants: [
        { id: 'tenant', name: 'Tenant', roles: [], permissions: ['catalog:write', 'ingest:write'] },
      ],
      workspaces: [],
      memberships: [],
    });
    await fixture.whenStable();
    const page = fixture.componentInstance;
    page.open('mapping');
    await fixture.whenStable();
    page.edit();
    await fixture.whenStable();
    page.localTime.set('11:15');
    page.hierarchy.set('flatten');
    page.changed();
    page.prepareReview();
    await fixture.whenStable();
    expect(page.state.preparationComplete()).toBe(true);
    expect(writes).toHaveLength(1);
    expect(writes[0].body).toMatchObject({
      mapping_id: 'mapping',
      connection_id: 'account',
      drive_id: 'immutable-drive',
      root_id: 'immutable-root',
      hierarchy: 'flatten',
      schedule: { time: '11:15' },
    });
    let draft: unknown;
    page.setupAccountsRequested.subscribe((value) => (draft = value));
    page.openAccounts();
    fixture.destroy();
    const returned = TestBed.createComponent(KoinonSynchronizationPage);
    returned.componentRef.setInput('returnDraft', draft);
    returned.detectChanges();
    await returned.whenStable();
    const current = returned.componentInstance,
      root = returned.nativeElement as HTMLElement;
    expect(current.screen()).toBe('review');
    expect(current.state.preparationComplete()).toBe(true);
    current.back();
    returned.detectChanges();
    expect(current.localTime()).toBe('11:15');
    expect(current.hierarchy()).toBe('flatten');
    current.back();
    returned.detectChanges();
    expect(root.textContent).toContain('Fresh destination');
    current.back();
    returned.detectChanges();
    expect(root.textContent).toContain('Fresh source label');
    expect(root.textContent).not.toContain('Previous source label');
    expect(root.querySelector('ffk-source-browser')).toBeNull();
    expect(current.retainedPolicy()).toMatchObject({
      connection_id: 'account',
      drive_id: 'immutable-drive',
      root_id: 'immutable-root',
    });
    current.chooseAccount('replacement-account');
    expect(current.connectionId()).toBe('account');
    current.next();
    current.next();
    current.prepareReview();
    await returned.whenStable();
    expect(current.screen()).toBe('review');
    expect(writes).toHaveLength(1);
    current.cancelEdit();
    returned.detectChanges();
    expect(current.screen()).toBe('detail');
    expect(current.state.detail()?.policy).toEqual(accepted);
    expect(current.state.preparation()).toBeNull();
    expect(writes).toHaveLength(1);
  });
  it('backs off failed status reads, honors server delay, and clears only refresh failure after recovery', async () => {
    let reads = 0;
    const { fixture, root } = await mount(KoinonSynchronizationPage, async (_method, path) => {
      if (path.endsWith('capabilities'))
        return { ...capabilities, synchronization_available: true };
      if (path.endsWith('/connections')) return { items: [account], next_cursor: null };
      if (path.endsWith('/mappings/mapping'))
        return {
          id: 'mapping',
          status: 'active',
          connection_id: 'account',
          control_revision: 1,
          presentation: {
            source_root: { name: 'Policies' },
            destination: { segments: [] },
            unavailable_reason: null,
          },
          policy: {
            hierarchy: 'preserve',
            mode: 'document',
            formats: ['.pdf'],
            recursive: true,
            removal_policy: 'pause_for_review',
            schedule: { kind: 'manual' },
          },
        };
      if (path.endsWith('/runs/run')) {
        reads++;
        if (reads === 2)
          throw Object.assign(new Error('busy'), { status: 429, retryAfterMs: 120000 });
        if (reads === 3 || reads === 4)
          throw Object.assign(new Error('unavailable'), { status: 503 });
        return {
          id: 'run',
          mapping_id: 'mapping',
          status: 'running',
          enumeration_complete: true,
          created_at: '2026-11-01T10:00:00Z',
          finished_at: null,
        };
      }
      return { items: [], next_cursor: null };
    });
    fixture.componentInstance.open('mapping');
    await fixture.whenStable();
    vi.useFakeTimers({
      toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'],
    });
    try {
      await fixture.componentInstance.state.openRun('run');
      fixture.detectChanges();
      await vi.advanceTimersByTimeAsync(15000);
      fixture.detectChanges();
      expect(reads).toBe(2);
      const manualCheck = [...root.querySelectorAll<HTMLButtonElement>('button')].find((button) =>
        button.textContent?.includes('Check status'),
      )!;
      expect(manualCheck.disabled).toBe(true);
      await vi.advanceTimersByTimeAsync(119999);
      fixture.detectChanges();
      expect(reads).toBe(2);
      await vi.advanceTimersByTimeAsync(1);
      fixture.detectChanges();
      expect(reads).toBe(3);
      await vi.advanceTimersByTimeAsync(59999);
      fixture.detectChanges();
      expect(reads).toBe(3);
      await vi.advanceTimersByTimeAsync(1);
      fixture.detectChanges();
      expect(reads).toBe(4);
      await vi.advanceTimersByTimeAsync(60000);
      fixture.detectChanges();
      expect(reads).toBe(5);
      await vi.advanceTimersByTimeAsync(15000);
      fixture.detectChanges();
      expect(reads).toBe(6);
      expect(manualCheck.disabled).toBe(false);
      expect(root.textContent).not.toContain('Could not load synchronizations. Try again.');
    } finally {
      fixture.destroy();
      vi.useRealTimers();
    }
  });
  it('marks retained status stale on refresh failure and clears that message after an authorized success', async () => {
    let failed = false;
    const { fixture, root } = await mount(KoinonSynchronizationPage, async (_method, path) => {
      if (path.endsWith('capabilities'))
        return { ...capabilities, synchronization_available: true };
      if (path.endsWith('/connections')) return { items: [account], next_cursor: null };
      if (path.endsWith('/mappings/mapping'))
        return {
          id: 'mapping',
          status: 'active',
          connection_id: 'account',
          control_revision: 1,
          presentation: {
            source_root: { name: 'Policies' },
            destination: { segments: [] },
            unavailable_reason: null,
          },
          policy: {
            hierarchy: 'preserve',
            mode: 'document',
            formats: ['.pdf'],
            recursive: true,
            removal_policy: 'pause_for_review',
            schedule: { kind: 'manual' },
          },
        };
      if (path.endsWith('/runs/run')) {
        if (failed) throw Object.assign(new Error('unavailable'), { status: 503 });
        return {
          id: 'run',
          mapping_id: 'mapping',
          status: 'running',
          enumeration_complete: true,
          created_at: '2026-11-01T10:00:00Z',
          finished_at: null,
        };
      }
      return { items: [], next_cursor: null };
    });
    fixture.componentInstance.open('mapping');
    await fixture.whenStable();
    await fixture.componentInstance.state.openRun('run');
    failed = true;
    await fixture.componentInstance.state.refreshRun(new AbortController().signal);
    fixture.detectChanges();
    expect(root.textContent).toContain(
      'Status could not be refreshed. Showing the last checked status.',
    );
    failed = false;
    const later = vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 30000);
    try {
      await fixture.componentInstance.state.refreshRun(new AbortController().signal);
    } finally {
      later.mockRestore();
    }
    fixture.detectChanges();
    expect(root.textContent).not.toContain(
      'Status could not be refreshed. Showing the last checked status.',
    );
    expect(root.textContent).not.toContain('Could not load synchronizations. Try again.');
    expect(root.textContent).toContain('Status last checked');
  });
  it('refreshes active run status without moving focus and stops when hidden, finished, or destroyed', async () => {
    let runReads = 0;
    let finished = false;
    const { fixture, root } = await mount(KoinonSynchronizationPage, async (_method, path) => {
      if (path.endsWith('capabilities'))
        return { ...capabilities, synchronization_available: true };
      if (path.endsWith('/connections')) return { items: [account], next_cursor: null };
      if (path.endsWith('/mappings/mapping'))
        return {
          id: 'mapping',
          status: 'active',
          connection_id: 'account',
          control_revision: 1,
          presentation: { source_root: { name: 'Policies' }, destination: { segments: [] } },
          policy: {
            hierarchy: 'preserve',
            mode: 'document',
            formats: ['.pdf'],
            recursive: true,
            removal_policy: 'pause_for_review',
            schedule: { kind: 'manual' },
          },
        };
      if (path.endsWith('/runs/run')) {
        runReads++;
        return {
          id: 'run',
          mapping_id: 'mapping',
          status: finished ? 'succeeded' : 'running',
          enumeration_complete: finished,
          created_at: '2026-11-01T10:00:00Z',
          finished_at: finished ? '2026-11-01T10:05:00Z' : null,
        };
      }
      return { items: [], next_cursor: null };
    });
    fixture.componentInstance.open('mapping');
    await fixture.whenStable();
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] });
    const visible = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
    try {
      await fixture.componentInstance.state.openRun('run');
      fixture.detectChanges();
      const button = [...root.querySelectorAll<HTMLButtonElement>('button')].find((row) =>
        row.textContent?.includes('Check status'),
      )!;
      expect(root.textContent).toMatch(/Folder synchronization\s*:\s*Active/);
      expect(root.textContent).toContain('Source check history is unavailable.');
      expect(root.querySelector('[aria-label="Run details"] h3')?.textContent).toMatch(
        /Run status\s*:\s*Running/,
      );
      button.focus();
      await vi.advanceTimersByTimeAsync(15000);
      fixture.detectChanges();
      expect(runReads).toBe(2);
      expect(document.activeElement).toBe(button);
      expect(root.contains(button)).toBe(true);
      visible.mockReturnValue('hidden');
      document.dispatchEvent(new Event('visibilitychange'));
      fixture.detectChanges();
      await vi.advanceTimersByTimeAsync(30000);
      expect(runReads).toBe(2);
      visible.mockReturnValue('visible');
      document.dispatchEvent(new Event('visibilitychange'));
      fixture.detectChanges();
      finished = true;
      await vi.advanceTimersByTimeAsync(15000);
      fixture.detectChanges();
      expect(runReads).toBe(3);
      expect(root.textContent).toContain('Completed');
      await vi.advanceTimersByTimeAsync(30000);
      expect(runReads).toBe(3);
      finished = false;
      await fixture.componentInstance.state.openRun('run');
      fixture.detectChanges();
      expect(runReads).toBe(4);
      fixture.destroy();
      await vi.advanceTimersByTimeAsync(30000);
      expect(runReads).toBe(4);
    } finally {
      visible.mockRestore();
      vi.useRealTimers();
    }
  });
  it('explains intake capacity in run history and updates the selected run in both languages', async () => {
    const run = (id: string, counters?: Record<string, number>) => ({
      id,
      mapping_id: 'mapping',
      status: 'running',
      created_at: '2026-11-01T10:00:00Z',
      enumeration_complete: true,
      counters,
    });
    const history = [
      run('retained', { BULK_RETAINED_ITEM_LIMIT: 1, capacity_used: 17, capacity_limit: 20 }),
      run('history-without-counts', { BULK_HISTORY_LIMIT: 1 }),
      run('active', { BULK_BATCH_LIMIT: 1, capacity_used: 0, capacity_limit: 2 }),
      run('older'),
      run('storage', { BULK_QUOTA_EXCEEDED: 1, capacity_used: 2, capacity_limit: 3 }),
      run('batch-history', { BULK_HISTORY_LIMIT: 1, capacity_used: 7, capacity_limit: 10 }),
    ];
    let retained = history[0];
    const { fixture, root } = await mount(KoinonSynchronizationPage, async (_method, path) => {
      if (path.endsWith('capabilities'))
        return { ...capabilities, synchronization_available: true };
      if (path.endsWith('/mappings/mapping'))
        return {
          id: 'mapping',
          connection_id: 'account',
          status: 'active',
          presentation: { source_root: { name: 'Policies' }, destination: { segments: [] } },
          policy: {
            hierarchy: 'preserve',
            mode: 'document',
            formats: ['.pdf'],
            schedule: { kind: 'manual' },
          },
        };
      if (path.endsWith('/mappings/mapping/runs')) return { items: history, next_cursor: null };
      if (path.endsWith('/runs/retained')) return retained;
      if (path.endsWith('/runs/older')) return history[3];
      return { items: path.endsWith('/connections') ? [account] : [], next_cursor: null };
    });
    fixture.componentInstance.open('mapping');
    await fixture.whenStable();
    fixture.detectChanges();
    const rows = Array.from(root.querySelectorAll<HTMLButtonElement>('button'))
      .filter((button) => button.textContent.trim() === 'View run')
      .map((button) => button.closest('.source-row')!);
    expect(rows[0].textContent).toContain(
      'Ask an administrator to review the retained item limit.',
    );
    expect(rows[0].textContent).toContain('Retained files: 17 of 20');
    expect(rows[1].textContent).toContain(
      'Batch history is full. Ask an administrator to review the recorded batches.',
    );
    expect(rows[1].textContent).not.toMatch(/undefined|NaN| of /);
    expect(rows[2].textContent).toContain('Wait for active imports to finish');
    expect(rows[2].textContent).toContain('Active batches: 0 of 2');
    expect(rows[3].textContent).not.toMatch(/limit|Wait for|undefined/i);
    expect(rows[4].textContent).toContain('Storage used: 2 of 3 bytes');
    expect(rows[5].textContent).toContain('Batch history slots used: 7 of 10');
    rows[0].querySelector('button')!.click();
    await fixture.whenStable();
    fixture.detectChanges();
    const detail = root.querySelector('section[aria-label="Run details"]')!;
    expect(detail.querySelector('[role="status"]')?.textContent).toContain('17 of 20');
    TestBed.inject(KoinonI18n).apply({
      locale: 'es-ES',
      time_zone: 'UTC',
      response_language: 'es',
    });
    fixture.detectChanges();
    expect(detail.textContent).toContain(
      'Pide a un administrador que revise el límite de elementos conservados.',
    );
    expect(detail.textContent).toContain('Archivos conservados: 17 de 20');
    expect(rows[2].textContent).toContain('Lotes activos: 0 de 2');
    expect(rows[4].textContent).toContain('Almacenamiento utilizado: 2 de 3 bytes');
    expect(rows[5].textContent).toContain('Plazas ocupadas en el historial de lotes: 7 de 10');
    expect(rows[1].textContent).toContain(
      'El historial de lotes está lleno. Pide a un administrador que revise los lotes registrados.',
    );
    expect(rows[1].textContent).not.toContain('Plazas ocupadas');
    expect(rows[2].textContent).toContain('Espera a que terminen las importaciones activas');
    expect(root.textContent).not.toContain('BULK_');
    retained = run('retained', {});
    await fixture.componentInstance.state.openRun('retained');
    await fixture.componentInstance.state.openRun('older');
    fixture.detectChanges();
    expect(rows[0].textContent).not.toContain('límite');
  });
  it('shows authorized run reasons and finish time before history and clears them on access loss', async () => {
    const { fixture, root, f } = await mount(KoinonSynchronizationPage, async (_method, path) => {
      if (path.endsWith('capabilities'))
        return { ...capabilities, synchronization_available: true };
      if (path.endsWith('/connections')) return { items: [account], next_cursor: null };
      if (path.endsWith('/mappings/mapping'))
        return {
          id: 'mapping',
          status: 'active',
          connection_id: 'account',
          control_revision: 1,
          presentation: { source_root: { name: 'Policies' }, destination: { segments: [] } },
          policy: {
            hierarchy: 'preserve',
            mode: 'document',
            formats: ['.pdf'],
            recursive: true,
            removal_policy: 'pause_for_review',
            schedule: { kind: 'manual' },
          },
        };
      if (path.endsWith('/runs/run'))
        return {
          id: 'run',
          mapping_id: 'mapping',
          status: 'partial',
          enumeration_complete: true,
          created_at: '2026-11-01T10:00:00Z',
          finished_at: '2026-11-01T10:05:00Z',
          can_retry: true,
        };
      if (path.endsWith('/runs/run/items'))
        return {
          items: [
            {
              id: 'failed',
              name: 'Report.pdf',
              relative_path: [],
              status: 'failed',
              error_code: 'SOURCE_PROCESSING_FAILED',
              remote_version: 'pending-report',
              last_publication: {
                remote_version: 'published-report',
                published_at: '2026-10-31T11:04:00Z',
                searchable: true,
              },
              updated_at: '2026-11-01T10:04:00Z',
            },
            {
              id: 'unknown',
              name: 'Pending.pdf',
              relative_path: [],
              status: 'indeterminate',
              error_code: 'PRIVATE_INTERNAL_VALUE',
              updated_at: '2026-11-01T10:04:00Z',
            },
            {
              id: 'no-tables',
              name: 'List.xlsx',
              relative_path: [],
              status: 'indeterminate',
              error_code: 'SOURCE_NO_TABLES',
              last_publication: {
                remote_version: 'published-table',
                published_at: '2026-10-30T11:04:00Z',
                searchable: false,
              },
              updated_at: '2026-11-01T10:04:00Z',
            },
          ],
          next_cursor: null,
        };
      return { items: [], next_cursor: null };
    });
    fixture.componentInstance.open('mapping');
    await fixture.whenStable();
    await fixture.componentInstance.state.openRun('run');
    fixture.detectChanges();
    const run = root.querySelector<HTMLElement>('section[aria-label="Run details"]')!;
    expect(run.textContent).toContain('Processing failed. Retry eligible items when available.');
    expect(run.textContent).toContain(
      'The previous result is still being checked. Do not start another import.',
    );
    expect(run.textContent).not.toContain('Local changes were preserved');
    expect(run.textContent).not.toContain('PRIVATE_INTERNAL_VALUE');
    expect(run.textContent).toContain(
      'No tables were recognized. Check headers and table layout; Excel needs at least two populated header cells.',
    );
    expect(run.querySelector('time[datetime="2026-11-01T10:05:00Z"]')).not.toBeNull();
    const rows = Array.from(run.querySelectorAll<HTMLElement>('.source-row'));
    expect(rows[0].textContent).toContain('Last published');
    expect(rows[0].textContent).toContain('Published version available in search');
    expect(rows[0].querySelector('time[datetime="2026-10-31T11:04:00Z"]')).not.toBeNull();
    expect(rows[0].querySelector('details')?.textContent).toContain('published-report');
    expect(rows[0].querySelector('details')?.textContent).not.toContain('pending-report');
    expect(rows[1].querySelector('details')).toBeNull();
    expect(rows[2].textContent).toContain('Published version unavailable in search');
    const history = [...root.querySelectorAll('h3')].find((heading) =>
      heading.textContent?.includes('Run history'),
    )!;
    expect(run.compareDocumentPosition(history) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    TestBed.inject(KoinonI18n).apply({
      locale: 'es-ES',
      time_zone: 'UTC',
      response_language: 'es',
    });
    fixture.detectChanges();
    expect(run.textContent).toContain(
      'No se han reconocido tablas. Revisa los encabezados y la disposición de los datos; en Excel se necesitan al menos dos celdas de encabezado con contenido.',
    );
    expect(run.textContent).toContain(
      'Se sigue comprobando el resultado anterior. No inicies otra importación.',
    );
    expect(rows[0].textContent).toContain('Última publicación');
    expect(rows[0].textContent).toContain('Versión publicada disponible en las búsquedas');
    expect(rows[2].textContent).toContain(
      'La versión publicada no está disponible en las búsquedas',
    );
    f.authRequired.set(true);
    fixture.detectChanges();
    expect(root.textContent).not.toContain('Report.pdf');
    expect(root.textContent).not.toContain('published-report');
    expect(root.textContent).not.toContain('List.xlsx');
  });
  it.each([
    {
      reason: 'SOURCE_INVALID_SELECTION',
      folder: [
        'Choose a source folder your connected account can access.',
        'Elige una carpeta de origen a la que tenga acceso tu cuenta conectada.',
      ],
      retained: [
        'Check that your connected account can still access the original source.',
        'Comprueba que tu cuenta conectada siga teniendo acceso al origen original.',
      ],
    },
    {
      reason: 'SOURCE_SCAN_LIMIT_EXCEEDED',
      folder: [
        'This folder exceeds the preparation limit. Choose a smaller subfolder.',
        'Esta carpeta supera el límite de preparación. Elige una subcarpeta más pequeña.',
      ],
      retained: [
        'This selection exceeds the preparation limit. Ask an administrator to review the limit.',
        'Esta selección supera el límite de preparación. Pide a un administrador que revise el límite.',
      ],
    },
  ])(
    'shows actionable recovery for a new folder and a retained file when preparation reports $reason',
    async ({ reason, folder, retained }) => {
      const destination = { workspace_id: 'space', project_id: 'project', parent_id: 'folder' };
      const { fixture, root } = await mount(KoinonSynchronizationPage, async (_method, path) => {
        if (path.endsWith('/capabilities'))
          return { ...capabilities, synchronization_available: true };
        if (path.endsWith('/mappings/mapping'))
          return {
            id: 'mapping',
            compatibility: 'legacy_file',
            latest_review_revision: 1,
            policy: {
              schema_version: 1,
              connection_id: 'account',
              drive_id: 'drive',
              root_id: 'file',
              mode: 'document',
              formats: ['.pdf'],
              recursive: false,
              hierarchy: 'preserve',
              excluded_ids: [],
              destination,
              removal_policy: 'pause_for_review',
              schedule: { kind: 'manual' },
            },
            presentation: {
              source_root: { name: 'Report.pdf', relative_path: [] },
              destination: { segments: [] },
            },
          };
        if (path.endsWith('/mapping-validations'))
          return {
            validation_id: 'validation',
            revision: 1,
            state: 'blocked',
            reason_code: reason,
            expires_at: '2099-01-01T00:00:00Z',
            enumeration_complete: false,
            continuation_token: null,
          };
        return { items: path.endsWith('/connections') ? [account] : [], next_cursor: null };
      });
      const page = fixture.componentInstance;
      const checkGuidance = async (messages: string[]) => {
        page.prepareReview();
        await fixture.whenStable();
        for (const [index, locale] of ['en-US', 'es-ES'].entries()) {
          TestBed.inject(KoinonI18n).apply({
            locale,
            time_zone: 'UTC',
            response_language: index ? 'es' : 'en',
          });
          fixture.detectChanges();
          expect(root.querySelector('.wizard-main')?.textContent).toContain(messages[index]);
        }
      };
      page.begin();
      page.chooseAccount('account');
      page.chooseSource({
        driveId: 'drive',
        root: {
          item_id: 'root',
          name: 'Reports',
          kind: 'folder',
          version: 'v1',
          size_bytes: null,
          mime_type: 'folder',
          parents: [],
          can_download: null,
          modified_at: null,
        },
        excluded: [],
      });
      page.destination.set(destination);
      await checkGuidance(folder);
      page.open('mapping');
      await fixture.whenStable();
      page.edit();
      await fixture.whenStable();
      await checkGuidance(retained);
    },
  );
  it('disambiguates wizard accounts and explains installation processing separately from preparation limits', async () => {
    const { fixture, root } = await mount(KoinonSynchronizationPage, async (_method, path) =>
      path.endsWith('capabilities')
        ? {
            ...capabilities,
            synchronization_available: true,
            validation_limits: {
              max_scan_items: 4321,
              max_active_per_owner: 3,
              max_lifetime_seconds: 600,
            },
          }
        : { items: path.endsWith('/connections') ? [account] : [], next_cursor: null },
    );
    fixture.componentInstance.begin();
    fixture.detectChanges();
    const option = root.querySelector('option[value="account"]')!;
    expect(option.textContent).toContain('Google Drive');
    expect(option.textContent).toContain('person@example.test');
    expect(root.textContent).toContain(
      'Uses this installation’s processing settings. Your administrator manages extraction, models, and indexing.',
    );
    expect(root.textContent).toContain('Preparation limits');
    expect(root.textContent).toContain('4321');
    expect(root.textContent).not.toContain('private-subject');
    expect(root.textContent).not.toContain('private-tenant');
  });
  it.each(['2026-11-16T08:30:00Z', '2026-03-23T08:30:00Z', '2026-03-30T07:30:00Z'])(
    'renders review and detail occurrences in the schedule timezone across DST: %s',
    async (nextOccurrence) => {
      const policy = {
        connection_id: 'account',
        drive_id: 'drive',
        root_id: 'root',
        destination: { workspace_id: 'space', project_id: 'project', parent_id: 'folder' },
        schema_version: 1 as const,
        mode: 'dataset' as const,
        hierarchy: 'flatten' as const,
        recursive: false,
        formats: ['.csv'],
        excluded_ids: [],
        removal_policy: 'retire' as const,
        schedule: {
          kind: 'calendar' as const,
          timezone: 'Europe/Madrid',
          time: '09:30',
          weekdays: [1],
        },
      };
      const { fixture, root } = await mount(KoinonSynchronizationPage, async (_method, path) => {
        if (path.endsWith('capabilities'))
          return { ...capabilities, synchronization_available: true };
        if (path.endsWith('/mapping-reviews'))
          return {
            mapping_id: 'mapping',
            policy_id: 'review',
            result_policy_revision: 4,
            review_digest: 'digest',
            review_expires_at: '2099-01-01T00:00:00Z',
          };
        if (path.endsWith('/mapping-reviews/review/items'))
          return {
            review_id: 'review',
            policy_revision: 4,
            review_digest: 'digest',
            expires_at: '2099-01-01T00:00:00Z',
            normalized_policy: policy,
            next_occurrence_at: nextOccurrence,
            enumeration_complete: true,
            can_apply: true,
            items: [],
            next_cursor: null,
            destination: { segments: [] },
          };
        if (path.endsWith('/mappings/mapping'))
          return {
            id: 'mapping',
            connection_id: 'account',
            status: 'active',
            policy,
            next_run_at: nextOccurrence,
            presentation: {
              source_root: { name: 'Team', relative_path: [] },
              destination: { segments: [] },
              unavailable_reason: null,
            },
          };
        return { items: [], next_cursor: null };
      });
      TestBed.inject(KoinonI18n).apply({
        locale: 'en-GB',
        time_zone: 'America/Los_Angeles',
        response_language: 'en',
      });
      await fixture.componentInstance.state.prepare(policy);
      fixture.componentInstance.show('review');
      fixture.detectChanges();
      const summary = root.querySelector('.review-rules')!;
      expect(summary.textContent).toContain('Legacy table synchronization');
      expect(summary.closest('details')).toBeNull();
      expect(summary.textContent).toContain('Put files in one folder');
      expect(summary.textContent).toContain('Europe/Madrid');
      expect(summary.textContent).toContain('.csv');
      expect(summary.querySelector('time')?.getAttribute('datetime')).toBe(nextOccurrence);
      expect(summary.querySelector('time')?.textContent).toMatch(/\b0?9:30\b/);
      expect(summary.querySelector('time')?.textContent).toContain('Europe/Madrid');
      fixture.componentInstance.open('mapping');
      await fixture.whenStable();
      fixture.detectChanges();
      const nextCheck = root.querySelector(`time[datetime="${nextOccurrence}"]`);
      expect(nextCheck?.textContent).toMatch(/\b0?9:30\b/);
      expect(nextCheck?.textContent).toContain('Europe/Madrid');
    },
  );
  it('applies local-only without saving preferences or starting a request', async () => {
    const writes: string[] = [];
    const { fixture, root } = await mount(KoinonReaderSourceSelector, async (method, path) => {
      if (method !== 'GET') writes.push(path);
      return path.endsWith('reader-selection')
        ? { revision: 1, connections: [] }
        : { items: [account], next_cursor: null };
    });
    const choices: unknown[] = [];
    fixture.componentInstance.selectionChange.subscribe((value) => choices.push(value));
    const details = root.querySelector('details')!;
    details.open = true;
    details.dispatchEvent(new Event('toggle'));
    await fixture.whenStable();
    fixture.detectChanges();
    const local = root.querySelector<HTMLInputElement>('input[value=local]')!;
    local.click();
    fixture.detectChanges();
    [...root.querySelectorAll('button')]
      .find((button) => button.textContent?.trim() === 'Apply')!
      .click();
    expect(choices).toEqual([[]]);
    expect(writes).toEqual([]);
    expect(root.textContent).not.toContain('private-subject');
  });
  it('refreshes the account list after a read failure without starting sign-in', async () => {
    const requests: string[] = [];
    let listAvailable = false;
    const { fixture, root } = await mount(KoinonConnectedSources, async (method, path) => {
      requests.push(method + ' ' + path.split('/').at(-1));
      if (path.endsWith('/capabilities')) return capabilities;
      if (!listAvailable) throw new Error('unavailable');
      return { items: [account], next_cursor: null };
    });
    const refresh = root.querySelector('[role="alert"] + button') as HTMLButtonElement;
    expect(refresh.textContent.trim()).toBe('Refresh accounts');
    TestBed.inject(KoinonI18n).apply({
      locale: 'es-ES',
      time_zone: 'UTC',
      response_language: 'es',
    });
    fixture.detectChanges();
    expect(refresh.textContent.trim()).toBe('Actualizar cuentas');
    listAvailable = true;
    requests.length = 0;
    refresh.click();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(requests.sort()).toEqual(['GET capabilities', 'GET connections']);
    expect(root.textContent).toContain('Research account');
    expect(root.querySelector('[role="alert"]')).toBeNull();
  });
  it('renders authorized labels and clears account identities on permission loss', async () => {
    const { fixture, root, f } = await mount(KoinonConnectedSources);
    expect(root.textContent).toContain('Research account');
    expect(root.textContent).toContain('person@example.test');
    expect(root.textContent).not.toContain('private-subject');
    expect(root.textContent).not.toContain('private-tenant');
    f.authRequired.set(true);
    fixture.detectChanges();
    expect(root.textContent).not.toContain('Research account');
    expect(root.textContent).not.toContain('person@example.test');
  });
  it('displays server-disabled synchronization without enabling creation', async () => {
    const { root } = await mount(KoinonSynchronizationPage);
    expect(root.textContent).toContain('Synchronization is not available in this installation.');
    expect(
      [...root.querySelectorAll('button')].some(
        (button) => button.textContent?.trim() === 'New synchronization',
      ),
    ).toBe(false);
    expect(root.textContent).toContain('Connected sources');
  });
  it.each(['begin', 'pending', 'connected', 'disconnected', 'other error'] as const)(
    'guides recovery from a source authorization timeout during %s',
    async (stage) => {
      const requests: string[] = [];
      const { fixture, root } = await mount(KoinonConnectedSources, async (method, path) => {
        if (path.endsWith('/capabilities')) {
          return {
            ...capabilities,
            providers: [{ ...capabilities.providers[0], consent_available: true }],
          };
        }
        if (method === 'POST') {
          requests.push('authorize');
          throw new KoinonError(
            503,
            stage === 'other error' ? 'SOURCE_UNAVAILABLE' : 'SOURCE_AUTHORIZATION_TIMEOUT',
            'Private error detail',
          );
        }
        if (path.endsWith('/account')) {
          requests.push('read');
          return { ...account, status: stage === 'other error' ? 'pending' : stage };
        }
        return { items: [], next_cursor: null };
      });
      const state = fixture.componentInstance.state;
      if (stage === 'begin') {
        await state.begin('google_drive');
      } else {
        await state.complete(
          {
            challenge_id: 'challenge',
            connection_id: 'account',
            callback_uri: '/callback',
            authorization_url: '/authorize',
            expires_at: '2099-01-01T00:00:00Z',
          },
          'state',
          'code',
        );
      }
      fixture.detectChanges();
      expect(requests).toEqual(stage === 'begin' ? ['authorize'] : ['authorize', 'read']);
      if (stage === 'connected') {
        expect(root.querySelector('[role="alert"]')).toBeNull();
        expect(root.textContent).toContain('Account connected.');
        return;
      }
      const alert = () => root.querySelector('[role="alert"]')?.textContent?.trim();
      if (stage === 'disconnected' || stage === 'other error') {
        expect(alert()).toBe('Account connection could not be verified. Try again.');
        return;
      }
      expect(alert()).toBe('The connection timed out. Choose Connect account to sign in again.');
      TestBed.inject(KoinonI18n).apply({
        locale: 'es-ES',
        time_zone: 'UTC',
        response_language: 'es',
      });
      fixture.detectChanges();
      expect(alert()).toBe(
        'Se agotó el tiempo de espera de la conexión. Elige Conectar cuenta para volver a iniciar sesión.',
      );
    },
  );
  it('does not attach a late consent response after the member cancels', async () => {
    const { fixture } = await mount(KoinonConnectedSources);
    let finish!: (value: import('./source-contracts').SourceAuthorization | null) => void;
    const begin = vi.spyOn(fixture.componentInstance.state, 'begin').mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const replace = vi.fn(),
      close = vi.fn();
    const popup = { opener: window, location: { replace }, close };
    vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window);
    fixture.componentInstance.connect('google_drive');
    fixture.componentInstance.cancelConsent();
    finish({
      connection_id: 'account',
      challenge_id: 'challenge',
      callback_uri: window.location.origin + '/callback',
      authorization_url: window.location.origin + '/consent?state=expected',
      expires_at: '2099-01-01T00:00:00Z',
    });
    await fixture.whenStable();
    expect(begin).toHaveBeenCalledTimes(1);
    expect(replace).not.toHaveBeenCalled();
    expect(fixture.componentInstance.authorization()).toBeNull();
    expect(close).toHaveBeenCalled();
  });
  it('loads Spanish source labels with the lazy feature', async () => {
    const { fixture, root } = await mount(KoinonConnectedSources);
    TestBed.inject(KoinonI18n).apply({
      locale: 'es-ES',
      time_zone: 'UTC',
      response_language: 'es',
    });
    fixture.detectChanges();
    expect(root.textContent).toContain('Koinon no modifica tus archivos originales');
    expect(root.textContent).toContain('Desconectar cuenta');
  });
});
