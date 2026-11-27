// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import {
  KoinonClient,
  KoinonError,
  type HttpMethod,
  type KoinonTransport,
  type RequestOptions,
  type SourceReference,
} from '@fireflyframework/koinon-sdk';
import { KoinonClientContext, KoinonFacade } from '@fireflyframework/koinon-angular';
import { KoinonAnswerAudit } from '../../../../chat/page/src/artifacts/answer-audit';

import { KoinonSharedConversation } from '../../../../chat/page/src/artifacts/shared-conversation';

const endpoint = '/tenants/north/evidence/recorded-document/read';
const revision = 'a'.repeat(64);
const reader = { provider: 'onedrive', connection_id: 'recipient-account' } as const;
const text = 'The service review owner is Ava Chen.';
const digest = 'b1a4d0793cc70b1c41102f5b0b6ed7cb66d29873fe1c175754af8a36287d8e9b';
const source: SourceReference = {
  id: 'recorded-source',
  asset_id: 'document',
  source_id: 'catalog-source',
  kind: 'document',
  title: 'Service review',
  source_version_id: 'used-version',
  extraction_id: 'used-extraction',
  source_part_id: 'used-part',
  source_part_sha256: digest,
  used_revision: 'source-part-sha256:' + digest,
  recorded_page: 3,
  page_basis: 'recorded_loader',
  quote: text,
  availability: 'changed',
};
const part = {
  document_id: 'document',
  catalog_source_id: 'catalog-source',
  native_source_id: 'native-source',
  source_version_id: 'used-version',
  extraction_id: 'used-extraction',
  source_part_id: 'used-part',
  kind: 'chunk',
  sha256: digest,
  text,
  recorded_page: 3,
  page_basis: 'recorded_loader',
  raw_sha256: 'a'.repeat(64),
  normalized_sha256: 'b'.repeat(64),
  input_sha256: 'b'.repeat(64),
};

function configure(read: () => Promise<unknown>, reference: SourceReference) {
  const requests: { path: string; method: HttpMethod; body?: unknown; signal?: AbortSignal }[] = [];
  const transport: KoinonTransport = {
    request: async <T>(method: HttpMethod, path: string, options?: RequestOptions) => {
      requests.push({ method, path, body: options?.body, signal: options?.signal });
      if (path === endpoint) return (await read()) as T;
      if (path.endsWith('/evidence/conversations'))
        return { revision, sources: [reference], complete: true, omissions: [] } as T;
      if (path.endsWith('/shares/shared-review'))
        return {
          share: { id: 'shared-review', title: 'Shared review', revision, status: 'active' },
          messages: ['question', 'answer'].map((id) => ({
            id,
            text: id,
            status: 'completed',
            role: 'assistant',
          })),
          sources: [reference],
          source_manifest_complete: true,
        } as T;
      return (
        path.endsWith('/audit')
          ? {
              run_id: 'run',
              provenance_status: 'recorded',
              source_provenance_complete: true,
              sources: [reference],
              native_reads: [],
              sql_attempts: [],
            }
          : { items: [], total: 0, page: 1, page_size: 25, pages: 0 }
      ) as T;
    },
    stream: () => {
      throw Error('Unexpected stream');
    },
  };
  const facade = {
    context: signal({ subject: 'owner' }),
    tenantId: signal('north'),
    workspaceId: signal('workspace'),
    projectId: signal('project'),
    authRequired: signal(false),
    permissions: signal(new Set(['evidence:read', 'catalog:read', 'shares:read'])),
    readerSources: signal<(typeof reader)[] | null>([reader]),
  };
  TestBed.configureTestingModule({
    imports: [KoinonAnswerAudit, KoinonSharedConversation],
    providers: [
      { provide: KoinonFacade, useValue: facade },
      {
        provide: KoinonClientContext,
        useValue: {
          revision: signal(0),
          get: () => new KoinonClient({ transport }),
        },
      },
    ],
  });
  return { facade, requests };
}

async function setup(
  read: () => Promise<unknown> = async () => part,
  reference = source,
  runId: string | null = 'run',
) {
  const { facade, requests } = configure(read, reference);
  const fixture = TestBed.createComponent(KoinonAnswerAudit);
  fixture.componentRef.setInput('threadId', 'thread');
  fixture.componentRef.setInput('message', {
    id: 'answer',
    role: 'assistant',
    text: 'Ava owns the review.',
    status: 'completed',
    created_at: '2026-10-30T10:00:00Z',
    run_id: runId,
    citations: [],
    artifacts: [],
  });
  fixture.componentRef.setInput('open', true);
  fixture.detectChanges();
  await fixture.whenStable();
  fixture.componentInstance.tab.set('sources');
  fixture.detectChanges();
  await fixture.whenStable();
  const navigate = vi.fn();
  fixture.componentInstance.resourceRequested.subscribe(navigate);
  const open = [...fixture.nativeElement.querySelectorAll('button')].find(
    (button) => button.textContent?.trim() === 'Open source',
  ) as HTMLButtonElement;
  expect(open).toBeTruthy();
  open.click();
  fixture.detectChanges();
  return { fixture, facade, requests, navigate };
}

it('opens the exact historical document part without navigating to the current source', async () => {
  const { fixture, requests, navigate } = await setup();
  await fixture.whenStable();
  fixture.detectChanges();
  expect(navigate).not.toHaveBeenCalled();
  expect(requests.filter((request) => request.path === endpoint)).toMatchObject([
    {
      method: 'POST',
      body: {
        source_reference_id: source.id,
        context: { kind: 'run', run_id: 'run', message_id: 'answer' },
      },
    },
  ]);
  expect(requests.some((request) => request.path.includes('/documents/'))).toBe(false);
  const panel = fixture.nativeElement.querySelector('ffk-recorded-document-source');
  expect(panel?.textContent).toContain('Source used in this answer');
  expect(panel?.textContent).toContain(text);
  expect(panel?.textContent).toContain('used-version');
  expect(panel?.textContent).toContain('Source has changed');
});

it('rejects text changes even when the response keeps the saved quote and digest', async () => {
  const { fixture, navigate } = await setup(async () => ({
    ...part,
    text: text + ' Unrecorded addition.',
  }));
  await fixture.whenStable();
  fixture.detectChanges();
  expect(navigate).not.toHaveBeenCalled();
  const panel = fixture.nativeElement.querySelector('ffk-recorded-document-source');
  expect(panel?.textContent).toContain('The source does not match the recorded answer.');
  expect(panel?.querySelector('.recorded-content')).toBeNull();
});

for (const mismatch of [
  'document_id',
  'catalog_source_id',
  'source_version_id',
  'extraction_id',
  'source_part_id',
  'sha256',
  'recorded_page',
]) {
  it(`rejects an exact-part response with a different ${mismatch}`, async () => {
    const { fixture } = await setup(async () => ({
      ...part,
      [mismatch]: mismatch === 'recorded_page' ? 9 : 'different-value',
    }));
    await fixture.whenStable();
    fixture.detectChanges();
    const panel = fixture.nativeElement.querySelector('ffk-recorded-document-source');
    expect(panel?.textContent).toContain('The source does not match the recorded answer.');
    expect(panel?.querySelector('.recorded-content')).toBeNull();
  });
}

it('does not fall back to the current document for an incomplete immutable identity', async () => {
  const { fixture, requests, navigate } = await setup(async () => part, {
    ...source,
    extraction_id: undefined,
  });
  await fixture.whenStable();
  fixture.detectChanges();
  expect(navigate).not.toHaveBeenCalled();
  expect(
    requests.filter((request) => request.path === endpoint || request.path.includes('/documents/')),
  ).toHaveLength(0);
  expect(
    fixture.nativeElement.querySelector('ffk-recorded-document-source')?.textContent,
  ).toContain('The recorded source identity is incomplete.');
});

it('shows an unpaginated historical fragment without inventing a page number', async () => {
  const { fixture } = await setup(async () => ({ ...part, recorded_page: null }), {
    ...source,
    recorded_page: null,
  });
  await fixture.whenStable();
  fixture.detectChanges();
  const panel = fixture.nativeElement.querySelector('ffk-recorded-document-source');
  expect(panel?.querySelector('.recorded-content')?.textContent).toContain(text);
  expect(panel?.querySelector('.location')).toBeNull();
});

it('does not navigate to a current document when only an immutable revision claim remains', async () => {
  const { fixture, requests, navigate } = await setup(async () => part, {
    ...source,
    source_version_id: undefined,
    extraction_id: undefined,
    source_part_id: undefined,
    source_part_sha256: undefined,
    recorded_page: undefined,
    page_basis: undefined,
  });
  await fixture.whenStable();
  fixture.detectChanges();
  expect(navigate).not.toHaveBeenCalled();
  expect(
    requests.filter((request) => request.path === endpoint || request.path.includes('/documents/')),
  ).toHaveLength(0);
  expect(
    fixture.nativeElement.querySelector('ffk-recorded-document-source')?.textContent,
  ).toContain('The recorded source identity is incomplete.');
});

it('returns to the selected audit source without opening a current document or repeating the read', async () => {
  const { fixture, requests, navigate } = await setup();
  await fixture.whenStable();
  fixture.detectChanges();
  const back = [
    ...fixture.nativeElement.querySelectorAll('ffk-recorded-document-source button'),
  ].find((button) => button.textContent?.trim() === 'Back to sources') as HTMLButtonElement;
  back.click();
  fixture.detectChanges();
  await fixture.whenStable();
  expect(fixture.componentInstance.tab()).toBe('sources');
  expect(fixture.componentInstance.sourceId()).toBe(source.id);
  expect(
    fixture.nativeElement.querySelector('ffk-recorded-document-source .recorded-content'),
  ).toBeNull();
  expect(navigate).not.toHaveBeenCalled();
  expect(requests.filter((request) => request.path === endpoint)).toHaveLength(1);
});

it('discards a late historical read when the signed-in context changes', async () => {
  let release!: (value: unknown) => void;
  const pending = new Promise((resolve) => {
    release = resolve;
  });
  const { fixture, facade, requests } = await setup(() => pending);
  await Promise.resolve();
  fixture.detectChanges();
  const pendingPanel = fixture.nativeElement.querySelector('ffk-recorded-document-source');
  const showedPending = !!pendingPanel?.querySelector('ffk-skeleton');
  const pendingText = pendingPanel?.textContent;
  const read = requests.find((request) => request.path === endpoint);
  expect(read).toBeTruthy();
  facade.context.set({ subject: 'other-owner' });
  fixture.detectChanges();
  release(part);
  await fixture.whenStable();
  fixture.detectChanges();
  expect(showedPending).toBe(true);
  expect(pendingText).not.toContain(text);
  expect(read?.signal?.aborted).toBe(true);
  expect(
    fixture.nativeElement.querySelector('ffk-recorded-document-source .recorded-content'),
  ).toBeNull();
});

it('binds an answer without a run to the reviewed manifest revision and exact message selection', async () => {
  const { fixture, requests } = await setup(async () => part, source, null);
  await fixture.whenStable();
  fixture.detectChanges();
  expect(requests.filter((request) => request.path === endpoint)).toMatchObject([
    {
      method: 'POST',
      body: {
        source_reference_id: source.id,
        context: {
          kind: 'conversation',
          thread_id: 'thread',
          message_ids: ['answer'],
          expected_manifest_revision: revision,
        },
      },
    },
  ]);
  expect(fixture.nativeElement.querySelector('.recorded-content')?.textContent).toContain(text);
});

async function openShared(read: () => Promise<unknown>) {
  const { facade, requests } = configure(read, source);
  const fixture = TestBed.createComponent(KoinonSharedConversation);
  fixture.componentRef.setInput('shareId', 'shared-review');
  fixture.detectChanges();
  await fixture.whenStable();
  for (const label of ['View sources', 'Open source']) {
    fixture.detectChanges();
    const button = [...fixture.nativeElement.querySelectorAll('button')].find(
      (button) => button.textContent.trim() === label,
    );
    expect(button).toBeTruthy();
    button.click();
    fixture.detectChanges();
  }
  return { fixture, requests, facade };
}

it('opens the reviewed share with its full message selection and the recipient’s reader connection', async () => {
  const { fixture, requests } = await openShared(async () => part);
  await fixture.whenStable();
  fixture.detectChanges();
  expect(requests.map(({ method, path, body }) => ({ method, path, body }))).toEqual([
    { method: 'GET', path: '/tenants/north/shares/shared-review', body: undefined },
    {
      method: 'POST',
      path: endpoint,
      body: {
        source_reference_id: source.id,
        context: {
          kind: 'share',
          share_id: 'shared-review',
          message_ids: ['question', 'answer'],
          expected_revision: revision,
          reader_source_connections: [reader],
        },
      },
    },
  ]);
  expect(fixture.nativeElement.querySelector('.recorded-content')?.textContent).toContain(text);
});

for (const [status, code, message] of [
  [403, 'EVIDENCE_UNAVAILABLE', 'Your current access does not allow opening this source.'],
  [410, 'SHARE_EXPIRED', 'This share has expired.'],
  [410, 'SHARE_REVOKED', 'This share was revoked.'],
] as const) {
  it('displays the shared source denial for ' + code + ' without reading the catalog', async () => {
    const { fixture, requests } = await openShared(async () => {
      throw new KoinonError(status, code, 'Unavailable');
    });
    await fixture.whenStable();
    fixture.detectChanges();
    expect(
      fixture.nativeElement.querySelector('ffk-recorded-document-source [role=alert]')?.textContent,
    ).toContain(message);
    expect(fixture.nativeElement.querySelector('.recorded-content')).toBeNull();
    expect(fixture.nativeElement.querySelector('ffk-recorded-document-source')?.textContent).not.toContain(text);
    expect(requests.some((request) => request.path.includes('/documents/'))).toBe(false);
  });
}

it('removes content authorized for a previous share reader selection and rechecks the new selection', async () => {
  let reads = 0;
  const { fixture, facade, requests } = await openShared(async () => {
    if (++reads === 1) return part;
    throw new KoinonError(403, 'EVIDENCE_UNAVAILABLE', 'Unavailable');
  });
  await fixture.whenStable();
  fixture.detectChanges();
  expect(fixture.nativeElement.querySelector('.recorded-content')?.textContent).toContain(text);
  facade.readerSources.set([]);
  fixture.detectChanges();
  await fixture.whenStable();
  fixture.detectChanges();
  expect(requests.filter((request) => request.path === endpoint)).toHaveLength(2);
  expect(requests.at(-1)?.body).toMatchObject({ context: { reader_source_connections: [] } });
  expect(fixture.nativeElement.querySelector('.recorded-content')).toBeNull();
  expect(
    fixture.nativeElement.querySelector('ffk-recorded-document-source [role=alert]')?.textContent,
  ).toContain('Your current access does not allow opening this source.');
});

it('keeps ordinary catalog references on the resource navigation path', async () => {
  const ordinary: SourceReference = {
    id: 'ordinary',
    asset_id: 'document',
    kind: 'document',
    title: 'Document',
  };
  const { fixture, navigate, requests } = await setup(async () => part, ordinary);
  await fixture.whenStable();
  expect(navigate).toHaveBeenCalledExactlyOnceWith('document');
  expect(requests.some((request) => request.path === endpoint)).toBe(false);
});
