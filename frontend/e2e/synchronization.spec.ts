// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import { expect, test, type Page, type Response } from '@playwright/test';
import { mkdir, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { context, mockService } from './fixtures';

const capabilities = {
  accounts_available: true,
  inbound_only: true,
  synchronization_available: true,
  folder_creation_available: true,
  folder_processing: {
    routing_revision: 'routing-1',
    routes: [
      { format: '.pdf', mode: 'document', processor_revision: 'document-1' },
      { format: '.docx', mode: 'document', processor_revision: 'document-1' },
      { format: '.xlsx', mode: 'dataset', processor_revision: 'table-1' },
    ],
    processing: [],
    exports: [],
  },
  providers: [
    {
      provider: 'google_drive',
      display_name: 'Google Drive',
      consent_available: true,
      unavailable_reason: null,
    },
  ],
  modes: ['document', 'dataset'],
  formats: [
    { extension: '.pdf', mode: 'document' },
    { extension: '.csv', mode: 'dataset' },
  ],
  schedule: {
    min_interval_seconds: 900,
    max_interval_seconds: 604800,
    calendar_timezones: 'iana',
    max_calendar_weekdays: 7,
  },
};
const account = {
  id: 'account',
  provider: 'google_drive',
  status: 'connected',
  revision: 1,
  account: {
    provider: 'google_drive',
    subject: 'PRIVATE_PROVIDER_SUBJECT',
    tenant_id: 'PRIVATE_PROVIDER_TENANT',
  },
  display_name: 'Research and governance — international operations',
  display_address: 'research.operations@example.test',
  display_address_verified: true,
  synchronization_available: true,
};
const root = {
  item_id: 'root',
  name: 'Policies for international research operations',
  kind: 'folder',
  version: 'current',
  size_bytes: null,
  mime_type: 'folder',
  parents: [],
  can_download: null,
  modified_at: null,
};
const file = {
  ...root,
  item_id: 'file',
  name: 'Cross-border research and governance handbook.pdf',
  kind: 'file',
  size_bytes: null,
  mime_type: 'application/pdf',
};
const workbook = {
  ...file,
  item_id: 'workbook',
  name: 'Quarterly operations.xlsx',
  mime_type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  size_bytes: 512,
};
const document = {
  ...file,
  item_id: 'document',
  name: 'Operating procedure.docx',
  mime_type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  size_bytes: 256,
};
const receipt = {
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
const destination = {
  segments: [{ id: 'collection-one', kind: 'collection', name: 'Reference library' }],
};
const reviewedFolderPolicy = {
  schema_version: 2,
  source_kind: 'folder',
  connection_id: 'account',
  drive_id: 'drive',
  root_id: 'root',
  destination: {
    workspace_id: 'workspace-one',
    project_id: 'project-one',
    parent_id: 'collection-one',
  },
  recursive: true,
  hierarchy: 'preserve',
  excluded_ids: [],
  removal_policy: 'pause_for_review',
  schedule: { kind: 'manual' },
  processing_policy: {
    kind: 'by_file_type',
    routing_revision: 'routing-1',
    included_formats: ['.pdf', '.docx', '.xlsx'],
  },
};
async function service(page: Page, locale = 'en-US', existingFolder = false) {
  const selectedProcessing: {
    available: boolean;
    reason: 'not_configured' | 'unavailable';
    missingRoles?: string[];
  } = { available: true, reason: 'unavailable' };
  await mockService(page);
  await page.route('**/bff/api/v1/branding/defaults', (route) => route.fulfill({ json: {} }));
  await page.route('**/bff/api/v1/tenants/*/branding', (route) =>
    route.fulfill({
      json: { tenant_id: 'tenant-one', schema_version: 1, revision: 0, branding: {} },
    }),
  );
  await page.route('**/bff/api/v1/notifications/unread-count', (route) =>
    route.fulfill({ json: { unread: 0 } }),
  );
  await page.route('**/organization/people/me/presentation', (route) =>
    route.fulfill({
      json: {
        tenant_id: 'tenant-one',
        subject: 'synthetic.reviewer',
        status: 'not_configured',
        display_name: 'Alex Rivera',
      },
    }),
  );
  await page.route('**/bff/api/v1/profile', (route) =>
    route.fulfill({
      json: {
        subject: 'synthetic.reviewer',
        display_name: 'Alex Rivera',
        locale,
        time_zone: 'UTC',
        response_language: locale.startsWith('es') ? 'es' : 'en',
        avatar_url: null,
        avatar_version: null,
      },
    }),
  );
  const writes: { path: string; body: Record<string, unknown> }[] = [];
  let policy: Record<string, unknown> | null = null;
  let validationId = 'validation';
  let active = false;
  const upgradePath = '/mappings/mapping/upgrade-operations';
  const upgradeId = '495cfe91-b8cd-4892-ab4e-74a3db377706';
  const operation = { state: 'enumerating', verified: 0 };
  let started = false;
  let resumed = false;
  const priorRun = {
    id: 'previous-run',
    mapping_id: 'mapping',
    policy_revision: 3,
    control_revision: 8,
    status: 'succeeded',
    stopping: false,
    retry_of_run_id: null,
    counters: { published: 1 },
    enumeration_complete: true,
    created_at: '2026-11-10T00:00:00Z',
    finished_at: '2026-11-10T00:01:00Z',
    can_cancel: false,
    can_retry: false,
  };
  const legacyPolicy = {
    schema_version: 1,
    mode: 'document',
    formats: ['.pdf'],
    connection_id: 'account',
    drive_id: 'drive',
    root_id: 'root',
    destination: reviewedFolderPolicy.destination,
    recursive: true,
    hierarchy: 'preserve',
    excluded_ids: [],
    removal_policy: 'pause_for_review',
    schedule: { kind: 'manual' },
  };
  await page.route('**/content-sources/**', async (route) => {
    const request = route.request(),
      path = new URL(request.url()).pathname.split('/content-sources')[1];
    if (request.method() === 'POST') writes.push({ path, body: request.postDataJSON() });
    if (path === '/capabilities') return route.fulfill({ json: capabilities });
    if (path === '/connections')
      return route.fulfill({
        json: { items: [account], next_cursor: null, synchronization_available: true },
      });
    if (path === '/reader-selection')
      return route.fulfill({ json: { revision: 1, connections: [] } });
    if (path.endsWith('/drives'))
      return route.fulfill({
        json: {
          items: [{ id: 'drive', name: 'Research shared drive', kind: 'drive' }],
          next_cursor: null,
        },
      });
    if (path.endsWith('/children'))
      return route.fulfill({
        json: { folder: root, items: [file, document, workbook], next_cursor: null },
      });
    if (path === '/mapping-validations' || path.startsWith('/mapping-validations/')) {
      const complete = path !== '/mapping-validations';
      if (!complete && writes.filter((entry) => entry.path === path).length > 1)
        validationId = 'renewed-validation';
      return route.fulfill({
        json: {
          validation_id: validationId,
          revision: complete ? 2 : 1,
          state: complete ? 'complete' : 'scanning',
          expires_at: '2099-01-01T00:00:00Z',
          continuation_token: complete ? null : 'continuation',
          enumeration_complete: complete,
          observed_count: null,
          total: null,
          manifest_sha256: complete ? 'manifest' : null,
          reason_code: null,
        },
      });
    }
    if (path === '/mappings/mapping/runs') {
      const runs = existingFolder ? [priorRun] : [];
      if (existingFolder && started)
        runs.unshift({ ...priorRun, id: 'run', status: 'running', policy_revision: 4 });
      return route.fulfill({ json: { items: runs, next_cursor: null } });
    }
    if (path === '/runs/run')
      return route.fulfill({
        json: {
          id: 'run',
          mapping_id: 'mapping',
          policy_revision: 4,
          control_revision: 10,
          status: 'running',
          stopping: false,
          retry_of_run_id: null,
          counters: {},
          enumeration_complete: false,
          created_at: '2026-11-11T00:00:00Z',
          finished_at: null,
          can_cancel: true,
          can_retry: false,
        },
      });
    if (path === '/runs/run/items')
      return route.fulfill({
        json: {
          items: [
            {
              id: 'work',
              object_id: 'object',
              generation: 1,
              remote_version: 'current',
              kind: 'file',
              name: file.name,
              relative_path: [file.name],
              status: 'processing',
              error_code: null,
              source_id: null,
              asset_id: null,
              attempt_id: 'attempt',
              updated_at: '2026-11-11T00:00:00Z',
            },
          ],
          next_cursor: null,
        },
      });
    if (path === upgradePath + '/' + upgradeId + '/items') {
      const query = new URL(request.url()).searchParams;
      if (query.get('limit') !== '25') return route.fulfill({ status: 400, json: {} });
      return route.fulfill({
        json:
          query.get('cursor') === 'opaque-cursor'
            ? { items: [{ object_id: null, state: 'access_required' }], next_cursor: null }
            : {
                items: [{ object_id: 'visible-file-reference', state: 'verified' }],
                next_cursor: 'opaque-cursor',
              },
      });
    }
    if (
      path === upgradePath ||
      path === upgradePath + '/' + upgradeId ||
      path === upgradePath + '/' + upgradeId + '/renew' ||
      path === upgradePath + '/' + upgradeId + '/cancel'
    ) {
      if (path.endsWith('/cancel')) operation.state = 'canceled';
      return route.fulfill({
        status: path === upgradePath ? 202 : 200,
        json: {
          operation_id: upgradeId,
          ...operation,
          total: 3,
          failed: 0,
          sealed: operation.state !== 'enumerating',
          updated_at: '2026-11-20T12:00:00Z',
          expires_at: '2099-01-01T00:00:00Z',
        },
      });
    }
    if (
      path === '/mapping-reviews' ||
      path === '/mappings/mapping/reviews' ||
      path === upgradePath + '/' + upgradeId + '/review'
    ) {
      policy = request.postDataJSON();
      return route.fulfill({ json: receipt });
    }
    if (path === '/mapping-reviews/review/items')
      return route.fulfill({
        json: {
          review_id: 'review',
          normalized_policy: policy,
          source_root: { ...root, relative_path: ['Research shared drive', root.name] },
          next_occurrence_at: '2026-11-16T08:30:00Z',
          policy_revision: 4,
          review_digest: 'digest',
          expires_at: '2099-01-01T00:00:00Z',
          items: [
            {
              ...file,
              filename: file.name,
              ancestry: [],
              relative_path: [file.name],
              action: 'create',
              reason: null,
              resolved_mode: 'document',
              resolved_format: '.pdf',
              destination_relative_path: ['Policies', file.name],
              collision: 'none',
            },
            ...[document, workbook].map((item) => ({
              ...item,
              filename: item.name,
              ancestry: [],
              relative_path: [item.name],
              action: 'create',
              reason: null,
              destination_relative_path: ['Policies', item.name],
              collision: 'none',
              resolved_mode:
                item.kind === 'file' && item.item_id === 'workbook' ? 'dataset' : 'document',
              resolved_format: item.item_id === 'workbook' ? '.xlsx' : '.docx',
            })),
          ],
          next_cursor: null,
          enumeration_complete: true,
          validation_id: 'validation',
          root_kind: 'folder',
          total: null,
          observed_count: null,
          known_bytes: null,
          unknown_size_count: null,
          can_apply: selectedProcessing.available,
          processing_unavailable_reason: selectedProcessing.available
            ? null
            : selectedProcessing.reason,
          missing_processing_roles: selectedProcessing.missingRoles,
          destination,
        },
      });
    if (
      (path === '/mappings' ||
        path === '/mappings/mapping/apply' ||
        path === upgradePath + '/' + upgradeId + '/apply') &&
      request.method() === 'POST'
    ) {
      active = true;
      return route.fulfill({
        json: {
          ...receipt,
          operation_id: request.postDataJSON().operation_id,
          action: 'apply',
          disposition: 'accepted',
        },
      });
    }
    if (path === '/mappings')
      return route.fulfill({
        json: {
          items: existingFolder
            ? [
                {
                  id: 'mapping',
                  status: 'paused',
                  presentation: { source_root: root, destination },
                },
              ]
            : [],
          next_cursor: null,
        },
      });
    if (path === '/mappings/mapping/resume') {
      resumed = true;
      return route.fulfill({
        json: {
          operation_id: request.postDataJSON().operation_id,
          receipt_id: 'resume',
          action: 'resume',
          control_revision: 10,
          run_id: null,
          disposition: 'accepted',
        },
      });
    }
    if (path === '/mappings/mapping/sync') {
      started = true;
      return route.fulfill({
        json: {
          operation_id: request.postDataJSON().operation_id,
          receipt_id: 'control',
          action: 'sync',
          control_revision: 10,
          run_id: 'run',
          disposition: 'queued',
        },
      });
    }
    if (path === '/mappings/mapping')
      return route.fulfill({
        json: {
          id: 'mapping',
          revision: 4,
          schema_version: existingFolder && !active ? 1 : 2,
          ...(existingFolder && !active ? { compatibility: 'legacy_single_mode' } : {}),
          policy_revision: active ? 4 : existingFolder ? 3 : null,
          latest_review_revision: existingFolder && !active ? 3 : 4,
          control_revision: started ? 10 : 9,
          connection_id: 'account',
          policy: existingFolder && !active ? legacyPolicy : policy,
          status: existingFolder && !resumed ? 'paused' : 'active',
          next_run_at: null,
          can_pause: !existingFolder || resumed,
          can_resume: existingFolder && !resumed,
          can_retire: true,
          can_sync: active && !started && (!existingFolder || resumed),
          presentation: {
            source_root: { name: root.name, relative_path: [] },
            destination,
            unavailable_reason: null,
          },
        },
      });
    return route.fulfill({
      status: 404,
      json: { detail: 'No controlled source fixture matches this operation.' },
    });
  });
  return { writes, selectedProcessing, operation, upgradePath: upgradePath + '/' + upgradeId };
}
async function capture(page: Page, name: string) {
  const directory = process.env['KOINON_E2E_CAPTURE_DIR'];
  if (!directory) return;
  await mkdir(directory, { recursive: true });
  await page.screenshot({ path: resolve(directory, name + '.png'), fullPage: true });
  const main = page.locator('ffk-shell main');
  const previous = await main.evaluate((element) => {
    const top = element.scrollTop;
    element.scrollTop = element.scrollHeight;
    return top;
  });
  await page.screenshot({ path: resolve(directory, name + '-end.png'), fullPage: true });
  await main.evaluate((element, top) => {
    element.scrollTop = top;
  }, previous);
}
for (const width of [1440, 390, 320])
  for (const theme of ['light', 'dark'] as const) {
    test(`source accounts and exact policy review at ${width}px ${theme}`, async ({ page }) => {
      const es = theme === 'dark',
        locale = es ? 'es-ES' : 'en-US';
      const t = (en: string, spanish: string) => (es ? spanish : en);
      const errors: string[] = [];
      page.on('pageerror', (error) => errors.push(error.message));
      page.on('console', (message) => {
        if (message.type() === 'error') errors.push(message.text());
      });
      await page.setViewportSize({ width, height: 1000 });
      await page.addInitScript((theme) => localStorage.setItem('koinon-theme', theme), theme);
      const api = await service(page, locale);
      await page.goto('/account/connected-sources');
      await expect(
        page.getByRole('heading', {
          name: t('Connected sources', 'Fuentes conectadas'),
          exact: true,
        }),
      ).toBeVisible();
      await expect(page.getByText(account.display_address, { exact: true })).toBeVisible();
      await expect
        .soft(page.getByRole('button', { name: /Account menu|Menú de cuenta/ }))
        .toHaveAccessibleName(t('Account menu · AR', 'Menú de cuenta · AR'));
      await expect(page.locator('body')).not.toContainText('PRIVATE_PROVIDER');
      await capture(page, `accounts-${width}-${theme}`);
      await page.goto('/library');
      if (width <= 390)
        await page
          .getByText(t('Library actions', 'Acciones de la biblioteca'), { exact: true })
          .click();
      await page
        .getByRole('button', { name: t('Synchronization', 'Sincronización'), exact: true })
        .click();
      await expect(page).toHaveURL(/\/library\/synchronization$/);
      await page
        .getByRole('button', {
          name: t('New synchronization', 'Nueva sincronización'),
          exact: true,
        })
        .click();
      await page
        .getByRole('combobox', { name: t('Connected account', 'Cuenta conectada'), exact: true })
        .selectOption('account');
      await page.getByRole('button', { name: 'Research shared drive', exact: true }).click();
      await page
        .getByRole('button', { name: t('Use this folder', 'Usar esta carpeta'), exact: true })
        .click();
      const selectedFolder = page.getByRole('button', {
        name: t('Source folder selected', 'Carpeta de origen seleccionada'),
        exact: true,
      });
      await expect(selectedFolder).toBeDisabled();
      await expect(selectedFolder).toBeFocused();
      await capture(page, `content-${width}-${theme}`);
      await expect(
        page.getByRole('combobox', { name: t('Import as', 'Importar como'), exact: true }),
      ).toHaveCount(0);
      await expect(page.getByRole('button', { name: new RegExp('Select:.*\\.pdf') })).toHaveCount(
        0,
      );
      await page.getByRole('button', { name: t('Continue', 'Continuar'), exact: true }).click();
      const workspace = page.getByRole('treeitem', { name: 'Research operations', exact: true });
      const expandTarget = page.getByRole('button', {
        name: t('Expand Research operations', 'Expandir Research operations'),
        exact: true,
      });
      const expander = await expandTarget.boundingBox();
      expect(Math.min(expander!.width, expander!.height)).toBeGreaterThanOrEqual(24);
      await workspace.focus();
      await page.keyboard.press('ArrowRight');
      const project = page.getByRole('treeitem', { name: 'Operations intelligence', exact: true });
      await project.focus();
      await page.keyboard.press('ArrowRight');
      const folder = page.getByRole('treeitem', { name: 'Reference library', exact: true });
      await folder.focus();
      await page.keyboard.press('Enter');
      await expect(
        page.getByText(t('Selected destination', 'Destino seleccionado'), { exact: true }),
      ).toBeVisible();
      await capture(page, `structure-${width}-${theme}`);
      await page.getByRole('button', { name: t('Continue', 'Continuar'), exact: true }).click();
      await page
        .getByRole('combobox', { name: t('Schedule', 'Programación'), exact: true })
        .selectOption('weekly');
      await page.getByLabel(t('Time zone', 'Zona horaria'), { exact: true }).fill('Europe/Madrid');
      await page.getByLabel(t('Local time', 'Hora local'), { exact: true }).fill('09:30');
      await capture(page, `updates-${width}-${theme}`);
      await page
        .getByRole('button', {
          name: t('Review synchronization', 'Revisar sincronización'),
          exact: true,
        })
        .click();
      await expect(
        page.getByText(t('Preparation complete', 'Preparación completa'), { exact: true }),
      ).toBeVisible();
      await capture(page, `preparation-${width}-${theme}`);
      await page
        .getByRole('button', {
          name: t('Review prepared selection', 'Revisar selección preparada'),
          exact: true,
        })
        .click();
      await expect(
        page.getByText(t('Size unknown', 'Tamaño desconocido'), { exact: true }),
      ).toBeVisible();
      const approve = page.getByRole('button', {
        name: t('Approve and start sync', 'Aprobar e iniciar sincronización'),
        exact: true,
      });
      const reviewed = page.getByRole('region', {
        name: t('Reviewed synchronization', 'Sincronización revisada'),
        exact: true,
      });
      await expect(reviewed).toContainText(root.name);
      await expect(reviewed).toContainText('Reference library');
      await expect(reviewed).toContainText('.pdf, .docx, .xlsx');
      await expect(reviewed.locator('time')).toContainText('9:30');
      await expect(reviewed.locator('time')).toContainText('Europe/Madrid');
      await expect(reviewed.locator('details')).toHaveCount(0);
      await expect(page.locator('.preview')).toContainText(workbook.name);
      await expect(page.locator('.preview')).toContainText(t('Tables', 'Tablas'));
      await page.locator('ffk-shell main').evaluate((element) => {
        element.scrollTop = 0;
      });
      await capture(page, `folder-pair-${width}-${theme}`);
      const reviewCaptureDirectory = process.env['KOINON_E2E_CAPTURE_DIR'];
      if (reviewCaptureDirectory) {
        const scrollPane = page.locator('ffk-shell main');
        await scrollPane.evaluate((element) => {
          element.scrollTop = (element.scrollHeight - element.clientHeight) / 2;
        });
        await page.screenshot({
          path: resolve(reviewCaptureDirectory, `review-middle-${width}-${theme}.png`),
          fullPage: true,
        });
        await scrollPane.evaluate((element) => {
          element.scrollTop = 0;
        });
        // Diagnostic overview of all scroll content; viewport captures remain the layout proof.
        await page.screenshot({
          path: resolve(reviewCaptureDirectory, `review-full-content-${width}-${theme}.png`),
          fullPage: true,
          style:
            'ffk-shell .shell { height: auto !important; overflow: visible !important; } ffk-shell .main, ffk-shell main { height: auto !important; max-height: none !important; overflow: visible !important; }',
        });
      }
      await page.mouse.move(0, 0);
      const actionBackground = await approve.evaluate(
        (element) => getComputedStyle(element).backgroundColor,
      );
      await approve.hover();
      await expect(approve).toHaveCSS('background-color', actionBackground);
      await approve.focus();
      await expect(approve).toBeFocused();
      if (width <= 390) {
        const main = page.locator('ffk-shell main');
        await main.evaluate((element) => {
          element.scrollTop = element.scrollHeight;
        });
        await expect
          .poll(() =>
            main.evaluate(
              (element) => element.scrollHeight - element.clientHeight - element.scrollTop,
            ),
          )
          .toBeLessThanOrEqual(1);
        await page.evaluate(
          () =>
            new Promise<void>((resolve) =>
              requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
            ),
        );
        await expect(approve).toBeFocused();
        const geometry = await page.locator('ffk-synchronization-page').evaluate((element) => {
          const approve = element.querySelector<HTMLElement>('.wizard-main button.primary')!;
          const back = element.querySelector<HTMLElement>('.wizard-main > .actions button')!;
          const future = approve.previousElementSibling!;
          const root = element.getRootNode() as ShadowRoot;
          const main = root.querySelector('ffk-shell main')!;
          const footer = root.querySelector('ffk-shell footer')!;
          const rect = (node: Element) => {
            const box = node.getBoundingClientRect();
            return { top: box.top, bottom: box.bottom, height: box.height };
          };
          return {
            main: rect(main),
            footer: rect(footer),
            future: rect(future),
            approve: rect(approve),
            back: rect(back),
            approvePosition: getComputedStyle(approve).position,
            actionsPosition: getComputedStyle(back.parentElement!).position,
          };
        });
        expect(geometry.future.bottom).toBeLessThanOrEqual(geometry.approve.top);
        expect(geometry.approve.bottom).toBeLessThanOrEqual(geometry.back.top);
        expect(geometry.approve.top).toBeGreaterThanOrEqual(geometry.main.top);
        expect(geometry.back.bottom).toBeLessThanOrEqual(geometry.main.bottom);
        expect(geometry.back.bottom).toBeLessThanOrEqual(geometry.footer.top);
        await page.keyboard.press('Tab');
        await expect(
          page.getByRole('button', { name: t('Back', 'Atrás'), exact: true }),
        ).toBeFocused();
        await page.keyboard.press('Shift+Tab');
        await expect(approve).toBeFocused();
        const directory = process.env['KOINON_E2E_CAPTURE_DIR'];
        if (directory) {
          await mkdir(directory, { recursive: true });
          await writeFile(
            resolve(directory, `review-geometry-${width}-${theme}.json`),
            JSON.stringify(geometry, null, 2),
          );
        }
        console.log(`review geometry ${width} ${theme}: ${JSON.stringify(geometry)}`);
      }
      await expect(page.locator('ffk-synchronization-page')).not.toContainText(
        t('Items reviewed:', 'Elementos revisados:'),
      );
      await expect(page.locator('ffk-synchronization-page')).not.toContainText(
        t('Known size:', 'Tamaño conocido:'),
      );
      await capture(page, `review-${width}-${theme}`);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      if (width === 1440) {
        await page.evaluate(() => (document.documentElement.style.zoom = '2'));
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
          true,
        );
        await capture(page, `review-${width}-${theme}-zoom200`);
        await page.evaluate(() => (document.documentElement.style.zoom = '1'));
      }
      await approve.click();
      await expect
        .poll(() => api.writes.map((row) => row.path))
        .toEqual([
          '/mapping-validations',
          '/mapping-validations/validation/continue',
          '/mapping-reviews',
          '/mappings',
          '/mappings/mapping/sync',
        ]);
      expect(api.writes[0].body).toMatchObject({
        schema_version: 2,
        source_kind: 'folder',
        processing_policy: {
          kind: 'by_file_type',
          routing_revision: 'routing-1',
          included_formats: ['.pdf', '.docx', '.xlsx'],
        },
        root_id: 'root',
        destination: { parent_id: 'collection-one' },
        schedule: { kind: 'calendar', timezone: 'Europe/Madrid', time: '09:30', weekdays: [1] },
      });
      expect(api.writes[3].body).toMatchObject({
        expected_revision: 4,
        review_id: 'review',
        review_digest: 'digest',
      });
      expect(api.writes[4].body).toMatchObject({ expected_revision: 9 });
      await expect(
        page.getByText(
          t(
            'You can use files in answers once they are marked searchable.',
            'Solo podrás consultar los archivos cuando aparezcan como disponibles para búsquedas.',
          ),
          { exact: true },
        ),
      ).toBeVisible();
      await capture(page, `run-${width}-${theme}`);
      await page.reload();
      expect(api.writes).toHaveLength(5);
      expect(errors).toEqual([]);
    });
  }
for (const width of [390, 1440]) {
  for (const theme of ['light', 'dark'] as const) {
    test(`paused folder upgrades processing and resumes explicitly at ${width}px ${theme}`, async ({
      page,
    }) => {
      const es = theme === 'dark';
      const t = (en: string, spanish: string) => (es ? spanish : en);
      const button = (en: string, spanish: string) =>
        page.getByRole('button', { name: t(en, spanish), exact: true });
      const errors: string[] = [];
      page.on('pageerror', (error) => errors.push(error.message));
      page.on('console', (message) => {
        if (message.type() === 'error') errors.push(message.text());
      });
      await page.setViewportSize({ width, height: 900 });
      await page.addInitScript((theme) => localStorage.setItem('koinon-theme', theme), theme);
      const { writes, operation, upgradePath } = await service(page, es ? 'es-ES' : 'en-US', true);
      await page.goto('/library/synchronization');
      await button('View synchronization', 'Ver sincronización').click();
      await expect(button('View run', 'Ver ejecución')).toHaveCount(1);
      const upgrade = button('Review file processing', 'Revisar el procesamiento de archivos');
      await upgrade.focus();
      await page.keyboard.press('Enter');
      await expect(page.getByRole('checkbox', { name: /\.xlsx/ })).toBeChecked();
      await expect(page.getByRole('checkbox', { name: /\.pdf/ })).toBeChecked();
      expect(writes).toEqual([]);
      await button('Continue', 'Continuar').click();
      await expect(page.getByRole('tree')).toHaveCount(0);
      await expect(page.locator('.wizard-main')).toContainText('Reference library');
      await expect(
        page
          .locator('.wizard-main details summary')
          .filter({ hasText: t('Create folder', 'Crear carpeta') }),
      ).toHaveCount(0);
      await button('Continue', 'Continuar').click();
      await button('Review synchronization', 'Revisar sincronización').click();
      await button('Verify existing imports', 'Verificar importaciones anteriores').click();
      await expect(
        page.getByRole('status').filter({
          hasText: t('Finding existing imports…', 'Buscando importaciones anteriores…'),
        }),
      ).toBeVisible();
      await capture(page, `verification-${width}-${theme}`);
      const writesBeforeReload = writes.length;
      operation.state = 'verifying';
      operation.verified = 1;
      await page.reload();
      await expect(page.getByRole('progressbar')).toHaveAttribute('value', '1');
      expect(writes).toHaveLength(writesBeforeReload);
      await page
        .getByText(t('Verification by file', 'Verificación por archivo'), { exact: true })
        .click();
      await button('Show file status', 'Consultar el estado de los archivos').click();
      await expect(page.getByText(/visible-file-reference/)).toBeVisible();
      await button('Next page of files', 'Página siguiente de archivos').click();
      await expect(
        page.getByText(t('File details unavailable', 'Detalles del archivo no disponibles'), {
          exact: true,
        }),
      ).toBeVisible();
      await expect(page.getByText(/visible-file-reference/)).toHaveCount(0);
      await expect(button('Next page of files', 'Página siguiente de archivos')).toHaveCount(0);
      expect(await page.evaluate(() => JSON.stringify(sessionStorage))).not.toMatch(
        /opaque-cursor|visible-file-reference/,
      );
      await capture(page, `verification-files-${width}-${theme}`);
      if (width === 390 && !es) {
        await button('Back to synchronizations', 'Volver a las sincronizaciones').click();
        await button('View synchronization', 'Ver sincronización').click();
        await expect(page.getByRole('progressbar')).toHaveAttribute('value', '1');
        expect(writes).toHaveLength(writesBeforeReload);
      }
      operation.state = 'ready';
      operation.verified = 3;
      await button('Check verification', 'Consultar verificación').click();
      await button('Review prepared selection', 'Revisar selección preparada').click();
      const approve = button(
        'Apply changes and keep paused',
        'Aplicar los cambios y mantener en pausa',
      );
      await expect(approve).toBeEnabled();
      expect(writes.map((row) => row.path)).toEqual([
        '/mapping-validations',
        '/mapping-validations/validation/continue',
        '/mappings/mapping/upgrade-operations',
        upgradePath + '/review',
      ]);
      expect(writes[0].body).toMatchObject({
        mapping_id: 'mapping',
        expected_revision: 3,
        root_id: 'root',
        schema_version: 2,
        processing_policy: reviewedFolderPolicy.processing_policy,
      });
      await approve.click();
      await expect(button('Resume synchronization', 'Reanudar sincronización')).toBeEnabled();
      await expect(
        page.getByText(
          t(
            'Processing updated. Resume the synchronization when you are ready.',
            'Procesamiento actualizado. Reanuda la sincronización cuando quieras.',
          ),
          { exact: true },
        ),
      ).toBeVisible();
      expect(writes.at(-1)?.path).toBe(upgradePath + '/apply');
      await button('Resume synchronization', 'Reanudar sincronización').click();
      await expect(button('Sync now', 'Sincronizar ahora')).toBeEnabled();
      await button('Sync now', 'Sincronizar ahora').click();
      await expect(
        page.getByRole('heading', { name: t('Run history', 'Historial de ejecuciones') }),
      ).toBeVisible();
      await button('Refresh runs', 'Actualizar ejecuciones').click();
      await expect(button('View run', 'Ver ejecución')).toHaveCount(2);
      await expect(page.getByText(file.name, { exact: true }).first()).toBeVisible();
      expect(writes.slice(-2).map((row) => row.path)).toEqual([
        '/mappings/mapping/resume',
        '/mappings/mapping/sync',
      ]);
      expect(errors).toEqual([]);
    });
  }
}
test('a consultant can renew a paused-folder verification and cancel it without activating the folder', async ({
  page,
}) => {
  const { writes, upgradePath } = await service(page, 'en-US', true);
  await page.goto('/library/synchronization');
  const button = (name: string) => page.getByRole('button', { name, exact: true });
  for (const name of [
    'View synchronization',
    'Review file processing',
    'Continue',
    'Continue',
    'Review synchronization',
    'Verify existing imports',
    'Prepare folder again',
    'Renew verification',
  ])
    await button(name).click();
  await expect(button('Cancel verification')).toBeEnabled();
  expect(writes.at(-1)).toMatchObject({
    path: upgradePath + '/renew',
    body: {
      validation_id: 'renewed-validation',
      expected_revision: 3,
      root_id: 'root',
    },
  });
  await button('Cancel verification').click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('button', { name: 'Cancel', exact: true })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(button('Cancel verification')).toBeFocused();
  await page.keyboard.press('Enter');
  await dialog.getByRole('button', { name: 'Cancel verification', exact: true }).click();
  await expect(
    page.getByRole('status').filter({ hasText: 'Verification canceled.' }),
  ).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Existing imports', exact: true })).toBeFocused();
  await button('View synchronization').click();
  await expect(button('Resume synchronization')).toBeEnabled();
  expect(writes.map((entry) => entry.path).slice(-2)).toEqual([
    upgradePath + '/renew',
    upgradePath + '/cancel',
  ]);
});
for (const [state, message] of [
  ['expired', 'Verification expired. Prepare the folder again.'],
  [
    'needs_review',
    'The existing imports have changed or need attention. Check the imported files before preparing again.',
  ],
  [
    'access_required',
    'Access to existing imports is required. Restore access before preparing again.',
  ],
]) {
  test(`a ${state} folder verification explains the recovery without applying changes`, async ({
    page,
  }) => {
    const { operation, writes } = await service(page, 'en-US', true);
    operation.state = state;
    await page.goto('/library/synchronization');
    const button = (name: string) => page.getByRole('button', { name, exact: true });
    for (const name of [
      'View synchronization',
      'Review file processing',
      'Continue',
      'Continue',
      'Review synchronization',
      'Verify existing imports',
    ])
      await button(name).click();
    await expect(page.getByRole('status').filter({ hasText: message })).toBeVisible();
    await expect(button('Review prepared selection')).toHaveCount(0);
    await expect(button('Apply changes and keep paused')).toHaveCount(0);
    const before = writes.length;
    await button('Prepare folder again').click();
    await expect(button('Verify existing imports')).toBeEnabled();
    expect(writes.slice(before).map((request) => request.path)).toEqual([
      '/mapping-validations',
      '/mapping-validations/renewed-validation/continue',
    ]);
  });
}
test('unverified existing imports keep a folder paused and explain the next action', async ({
  page,
}) => {
  const { writes } = await service(page, 'en-US', true);
  await page.route('**/content-sources/mappings/mapping/upgrade-operations', (route) =>
    route.fulfill({
      status: 409,
      json: {
        code: 'SOURCE_PUBLICATION_REVIEW_REQUIRED',
        detail: 'Existing import review required.',
      },
    }),
  );
  await page.goto('/library/synchronization');
  const click = (name: string) => page.getByRole('button', { name, exact: true }).click();
  for (const name of [
    'View synchronization',
    'Review file processing',
    'Continue',
    'Continue',
    'Review synchronization',
    'Verify existing imports',
  ])
    await click(name);
  await expect(
    page.getByText(
      'Some existing imports could not be verified. Keep this synchronization paused and ask your administrator to check the imported files.',
      { exact: true },
    ),
  ).toBeVisible();
  await expect(page.getByRole('button', { name: 'Apply changes and keep paused' })).toHaveCount(0);
  expect(
    writes.some(
      (row) =>
        row.path.endsWith('/apply') || row.path.endsWith('/resume') || row.path.endsWith('/sync'),
    ),
  ).toBe(false);
});
test('unavailable folder processing keeps setup disabled without suggesting a failed synchronization', async ({
  page,
}) => {
  const api = await service(page);
  await page.route('**/content-sources/capabilities', (route) =>
    route.fulfill({
      json: { ...capabilities, folder_creation_available: false, folder_processing: null },
    }),
  );
  await page.goto('/library/synchronization');
  await expect(
    page.getByRole('button', { name: 'New synchronization', exact: true }),
  ).toBeDisabled();
  await expect(page.getByRole('status')).toContainText('Folder synchronization is not available');
  expect(api.writes).toEqual([]);
  await capture(page, 'folder-processing-unavailable');
});

for (const width of [390, 1440]) {
  for (const theme of ['light', 'dark'] as const) {
    test(`folder review is available during a processing outage at ${width} in ${theme}`, async ({
      page,
    }) => {
      const es = theme === 'dark';
      const locale = es ? 'es-ES' : 'en-US';
      await page.addInitScript((theme) => localStorage.setItem('koinon-theme', theme), theme);
      await page.setViewportSize({ width, height: 900 });
      const errors: string[] = [];
      page.on('pageerror', (error) => errors.push(error.message));
      page.on('console', (message) => {
        if (message.type() === 'error') errors.push(message.text());
      });
      const { writes, selectedProcessing } = await service(page, locale);
      selectedProcessing.available = false;
      await page.route('**/content-sources/capabilities', (route) =>
        route.fulfill({ json: { ...capabilities, folder_creation_available: false } }),
      );

      await prepareSourceReview(page, es);
      const approve = page.getByRole('button', {
        name: es ? 'Aprobar e iniciar sincronización' : 'Approve and start sync',
        exact: true,
      });
      await expect(approve).toBeDisabled();
      await expect(
        page.getByRole('status').filter({
          hasText: es
            ? 'Puedes revisar los archivos. El procesamiento de esta carpeta no está disponible en este momento.'
            : 'You can review the files. Processing for this folder is temporarily unavailable.',
        }),
      ).toBeVisible();
      await expect(page.getByText(file.name, { exact: true }).first()).toBeVisible();
      const retry = page.getByRole('button', {
        name: es ? 'Reintentar' : 'Try again',
        exact: true,
      });
      await retry.focus();
      await expect(retry).toBeFocused();
      const writesBeforeRetry = [...writes];
      selectedProcessing.available = true;
      await page.keyboard.press('Enter');
      await expect(approve).toBeEnabled();
      expect(writes).toEqual(writesBeforeRetry);
      expect(writes.map(({ path }) => path)).not.toContain('/mappings');
      expect(writes.some(({ path }) => path.endsWith('/apply') || path.endsWith('/sync'))).toBe(
        false,
      );
      expect(errors).toEqual([]);
    });
  }
}

for (const scenario of [
  {
    roles: ['documents.embedding'],
    es: false,
    admin: true,
    text: 'This workspace needs an embedding model for documents before synchronization can start.',
  },
  {
    roles: ['structured.embedding'],
    es: true,
    admin: false,
    text: 'Este espacio de trabajo necesita un modelo de embeddings para tablas antes de iniciar la sincronización.',
  },
  {
    roles: ['structured.embedding', 'documents.embedding'],
    es: true,
    admin: true,
    text: 'Este espacio de trabajo necesita modelos de embeddings para documentos y tablas antes de iniciar la sincronización.',
  },
  {
    roles: undefined,
    es: false,
    admin: true,
    text: 'Folder synchronization is not available. Contact your administrator.',
  },
]) {
  test(`folder review explains workspace setup for ${scenario.roles?.join(' and ') ?? 'legacy responses'}`, async ({
    page,
  }) => {
    const { es, admin, roles } = scenario;
    const { selectedProcessing } = await service(page, es ? 'es-ES' : 'en-US');
    selectedProcessing.available = false;
    selectedProcessing.reason = 'not_configured';
    selectedProcessing.missingRoles = roles;
    if (!admin) {
      await page.route('**/bff/api/v1/context', (route) =>
        route.fulfill({
          json: {
            ...context,
            tenants: context.tenants.map((tenant) => ({
              ...tenant,
              permissions: tenant.permissions.filter(
                (permission) => permission !== 'providers:write',
              ),
            })),
          },
        }),
      );
    }
    const errors: string[] = [];
    page.on('pageerror', (error) => errors.push(error.message));
    page.on('console', (message) => {
      if (message.type() === 'error') errors.push(message.text());
    });
    await prepareSourceReview(page, es);
    await expect(page.getByRole('status').filter({ hasText: scenario.text })).toBeVisible();
    const approve = page.getByRole('button', {
      name: es ? 'Aprobar e iniciar sincronización' : 'Approve and start sync',
      exact: true,
    });
    await expect(approve).toBeDisabled();
    const modelSettings = page.getByRole('button', {
      name: es ? 'Abrir asignación de modelos' : 'Open model assignments',
    });
    if (admin && roles) {
      await page.route('**/knowledge-roles', (route) =>
        route.fulfill({ json: { roles: [], providers: [], model_options_schema: {} } }),
      );
      await page.route('**/knowledge-connections', (route) =>
        route.fulfill({ json: { items: [] } }),
      );
      await modelSettings.focus();
      await page.keyboard.press('Enter');
      await expect(
        page
          .getByRole('heading', {
            name: es ? 'Asignación de modelos' : 'Model assignments',
            exact: true,
          })
          .last(),
      ).toBeVisible();
      await expect(
        page.getByRole('combobox', { name: es ? 'Ámbito de la asignación' : 'Assignment scope' }),
      ).toBeEnabled();
    } else {
      await expect(modelSettings).toHaveCount(0);
      if (roles)
        await expect(
          page.getByText(
            'Pide a un administrador que configure las asignaciones de modelos para el espacio de trabajo de destino.',
          ),
        ).toBeVisible();
      const retry = page.getByRole('button', {
        name: es ? 'Reintentar' : 'Try again',
        exact: true,
      });
      if (!roles) {
        selectedProcessing.missingRoles = ['documents.embedding'];
        await retry.click();
        await expect(modelSettings).toBeVisible();
        await expect(approve).toBeDisabled();
      }
      selectedProcessing.available = true;
      await retry.click();
      await expect(approve).toBeEnabled();
    }
    expect(errors).toEqual([]);
  });
}

test('synchronization code remains lazy and account errors retain no protected rows', async ({
  page,
}) => {
  const scripts: Response[] = [];
  const collectScript = (response: Response) => {
    if (response.request().resourceType() === 'script') scripts.push(response);
  };
  page.on('response', collectScript);
  await service(page);
  await page.goto('/library');
  await expect(page.getByRole('heading', { name: 'Library', exact: true })).toBeVisible();
  page.off('response', collectScript);
  expect(scripts.length).toBeGreaterThan(0);
  const bodies = await Promise.all(scripts.map((script) => script.text()));
  expect(bodies.some((text) => text.includes('ffk-source-browser'))).toBe(false);
  await page.route('**/content-sources/connections?**', (route) =>
    route.fulfill({ status: 403, json: { detail: 'Denied' } }),
  );
  await page.goto('/account/connected-sources');
  await expect(page.getByRole('alert')).toContainText('Access changed');
  await expect(page.locator('body')).not.toContainText(account.display_name);
});

for (const outcome of ['connected', 'wrong state', 'lost acknowledgement'] as const) {
  const validState = outcome !== 'wrong state';
  const timeout = outcome === 'lost acknowledgement';
  const name = timeout
    ? 'source consent recovers the connected account after a completion timeout'
    : `source consent requires registered callback and matching state: ${validState}`;
  test(name, async ({ page, context, baseURL }) => {
    const callback = new URL('/source-callback', baseURL);
    await service(page);
    const completed: unknown[] = [];
    let connected = false;
    let accountReads = 0;
    await page.route('**/content-sources/connections/account', (route) => {
      accountReads++;
      return route.fulfill({ json: account });
    });
    await page.route('**/content-sources/connections?**', (route) =>
      route.fulfill({
        json: {
          items: connected ? [account] : [],
          next_cursor: null,
          synchronization_available: true,
        },
      }),
    );
    await page.route('**/content-sources/authorizations', (route) =>
      route.fulfill({
        json: {
          connection_id: 'account',
          challenge_id: 'challenge',
          callback_uri: callback.href,
          authorization_url: new URL('/provider-consent?state=expected-state', baseURL).href,
          expires_at: '2099-01-01T00:00:00Z',
        },
      }),
    );
    await page.route('**/content-sources/authorizations/complete', (route) => {
      completed.push(route.request().postDataJSON());
      connected = true;
      if (timeout) return route.fulfill({ status: 504, json: { code: 'OPERATION_TIMEOUT' } });
      return route.fulfill({ json: account });
    });
    await context.route('**/provider-consent?**', (route) =>
      route.fulfill({
        contentType: 'text/html',
        body: '<!doctype html><title>Provider consent</title><p>Choose an account.</p>',
      }),
    );
    await context.route('**/source-callback?**', (route) =>
      route.fulfill({
        contentType: 'text/html',
        body: '<!doctype html><title>Returning to Koinon</title>',
      }),
    );
    await page.goto('/account/connected-sources');
    await page.getByRole('button', { name: 'Connect account: Google Drive', exact: true }).click();
    await expect(
      page.getByText('Continue to Google Drive to choose your account and allow read access.', {
        exact: true,
      }),
    ).toBeVisible();
    const opened = page.waitForEvent('popup');
    await page.getByRole('button', { name: 'Continue', exact: true }).press('Enter');
    const popup = await opened;
    await popup.waitForURL('**/provider-consent?state=expected-state');
    callback.searchParams.set('code', 'one-time-code');
    callback.searchParams.set('state', validState ? 'expected-state' : 'wrong-state');
    await popup.goto(callback.href, { waitUntil: 'commit' });
    if (validState) {
      await expect(page.getByText('Account connected.', { exact: true })).toBeVisible();
      expect(accountReads).toBe(timeout ? 1 : 0);
      expect(completed).toEqual([
        { challenge_id: 'challenge', state: 'expected-state', code: 'one-time-code' },
      ]);
      await expect(page.getByText(account.display_address, { exact: true })).toBeVisible();
    } else {
      await expect(page.getByRole('alert')).toContainText(
        'Account connection could not be verified',
      );
      expect(completed).toEqual([]);
    }
  });
}
test('account loading, empty continuation, and a late old-organization page keep protected names out', async ({
  page,
}) => {
  await service(page);
  let release!: () => void;
  const gate = new Promise<void>((resolve) => (release = resolve));
  let requested = false;
  await page.route('**/content-sources/connections?**', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.includes('tenant-two'))
      return route.fulfill({ json: { items: [], next_cursor: null } });
    if (!url.searchParams.has('cursor'))
      return route.fulfill({ json: { items: [], next_cursor: 'continue' } });
    requested = true;
    await gate;
    return route.fulfill({ json: { items: [account], next_cursor: null } });
  });
  await page.goto('/account/connected-sources');
  await expect(page.getByText('No matching items on this page.', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Continue browsing', exact: true }).click();
  await expect.poll(() => requested).toBe(true);
  await expect(page.getByText('Loading accounts…', { exact: true })).toBeVisible();
  await capture(page, 'accounts-loading-1440-light');
  await page
    .getByRole('combobox', { name: 'Organization', exact: true })
    .selectOption('tenant-two');
  release();
  await expect(page.getByRole('heading', { name: 'Library', exact: true })).toBeVisible();
  await expect(page.locator('body')).not.toContainText(account.display_name);
  await page.goto('/account/connected-sources');
  await expect(page.getByText('No matching items.', { exact: true })).toBeVisible();
  await expect(page.locator('body')).not.toContainText(account.display_name);
  await capture(page, 'accounts-empty-1440-light');
});

async function prepareSourceReview(
  page: Page,
  es = false,
  review = true,
  sharepoint = false,
  calendar = false,
) {
  const t = (en: string, spanish: string) => (es ? spanish : en);
  await page.goto('/library/synchronization');
  await page
    .getByRole('button', { name: t('New synchronization', 'Nueva sincronización'), exact: true })
    .click();
  await page
    .getByRole('combobox', { name: t('Connected account', 'Cuenta conectada'), exact: true })
    .selectOption('account');
  if (sharepoint) {
    await page
      .getByLabel(t('Find a SharePoint site', 'Buscar un sitio de SharePoint'))
      .fill('Research');
    await page.getByRole('button', { name: t('Search', 'Buscar'), exact: true }).click();
    await page.getByRole('button', { name: 'Research team site', exact: true }).click();
  }
  await page
    .getByRole('button', {
      name: sharepoint ? 'Governance documents' : 'Research shared drive',
      exact: true,
    })
    .click();
  await page
    .getByRole('button', {
      name: t('Use this folder', 'Usar esta carpeta'),
      exact: true,
    })
    .click();
  await page.getByRole('button', { name: t('Continue', 'Continuar'), exact: true }).click();
  for (const name of ['Research operations', 'Operations intelligence']) {
    await page.getByRole('treeitem', { name, exact: true }).focus();
    await page.keyboard.press('ArrowRight');
  }
  await page.getByRole('treeitem', { name: 'Reference library', exact: true }).focus();
  await page.keyboard.press('Enter');
  await page.getByRole('button', { name: t('Continue', 'Continuar'), exact: true }).click();
  if (calendar) {
    await page.getByRole('combobox', { name: 'Schedule', exact: true }).selectOption('weekly');
    await page.getByLabel('Time zone', { exact: true }).fill('Europe/Madrid');
    await page.getByLabel('Local time', { exact: true }).fill('09:30');
  }
  await page
    .getByRole('button', {
      name: t('Review synchronization', 'Revisar sincronización'),
      exact: true,
    })
    .click();
  if (review)
    await page
      .getByRole('button', {
        name: es ? 'Revisar selección preparada' : 'Review prepared selection',
        exact: true,
      })
      .click();
}
test.describe('configured schedule timezone', () => {
  test.use({ timezoneId: 'America/Los_Angeles' });
  for (const next of ['2027-03-22T08:30:00Z', '2027-03-29T07:30:00Z']) {
    test(`keeps Madrid09:30 across DST with a Los Angeles browser: ${next}`, async ({ page }) => {
      await service(page);
      expect(await page.evaluate(() => Intl.DateTimeFormat().resolvedOptions().timeZone)).toBe(
        'America/Los_Angeles',
      );
      await page.route('**/mapping-reviews/review/items?**', (route) =>
        route.fulfill({
          json: {
            review_id: 'review',
            policy_revision: 4,
            review_digest: 'digest',
            expires_at: '2099-01-01T00:00:00Z',
            normalized_policy: {
              ...reviewedFolderPolicy,
              schedule: {
                kind: 'calendar',
                timezone: 'Europe/Madrid',
                time: '09:30',
                weekdays: [1],
              },
            },
            source_root: { ...root, relative_path: [root.name] },
            destination,
            next_occurrence_at: next,
            items: [],
            next_cursor: null,
            enumeration_complete: true,
            can_apply: true,
            observed_count: null,
            known_bytes: null,
            unknown_size_count: null,
            total: null,
          },
        }),
      );
      await prepareSourceReview(page, false, true, false, true);
      const occurrence = page.locator('.review-rules time');
      await expect(occurrence).toHaveAttribute('datetime', next);
      await expect(occurrence).toContainText('9:30 AM (Europe/Madrid)');
    });
  }
});
for (const width of [1440, 390]) {
  test(`SharePoint site and library selection reaches an exact review at ${width}px`, async ({
    page,
  }) => {
    const es = width === 390;
    const errors: string[] = [];
    page.on('pageerror', (error) => errors.push(error.message));
    page.on('console', (message) => {
      if (message.type() === 'error') errors.push(message.text());
    });
    await page.setViewportSize({ width, height: 1000 });
    await page.addInitScript(
      (theme) => localStorage.setItem('koinon-theme', theme),
      es ? 'dark' : 'light',
    );
    const api = await service(page, es ? 'es-ES' : 'en-US');
    const locations: URL[] = [];
    await page.route('**/content-sources/capabilities', (route) =>
      route.fulfill({
        json: {
          ...capabilities,
          providers: [
            { ...capabilities.providers[0], provider: 'sharepoint', display_name: 'SharePoint' },
          ],
        },
      }),
    );
    await page.route('**/content-sources/connections?**', (route) =>
      route.fulfill({
        json: {
          items: [
            {
              ...account,
              provider: 'sharepoint',
              account: { ...account.account, provider: 'sharepoint' },
            },
          ],
          next_cursor: null,
        },
      }),
    );
    await page.route('**/content-sources/connections/account/sites?**', (route) => {
      locations.push(new URL(route.request().url()));
      return route.fulfill({
        json: {
          items: [{ id: 'team-site', name: 'Research team site', kind: 'site' }],
          next_cursor: null,
        },
      });
    });
    await page.route('**/content-sources/connections/account/drives?**', (route) => {
      locations.push(new URL(route.request().url()));
      return route.fulfill({
        json: {
          items: [{ id: 'document-library', name: 'Governance documents', kind: 'drive' }],
          next_cursor: null,
        },
      });
    });
    await prepareSourceReview(page, es, true, true);
    expect(
      locations.map((url) => [
        url.pathname.split('/').pop(),
        url.searchParams.get('q') || url.searchParams.get('site_id'),
      ]),
    ).toEqual([
      ['sites', 'Research'],
      ['drives', 'team-site'],
    ]);
    expect(api.writes[0].body).toMatchObject({
      connection_id: 'account',
      drive_id: 'document-library',
      root_id: 'root',
    });
    await expect(
      page.getByRole('button', {
        name: es ? 'Aprobar e iniciar sincronización' : 'Approve and start sync',
        exact: true,
      }),
    ).toBeEnabled();
    await expect(page.locator('ffk-synchronization-page aside')).toContainText('SharePoint');
    await expect(page.locator('body')).not.toContainText('PRIVATE_PROVIDER');
    await capture(page, `sharepoint-review-${width}-${es ? 'dark' : 'light'}`);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    expect(api.writes.some((row) => row.path === '/mappings')).toBe(false);
    expect(errors).toEqual([]);
  });
}
test('live run refresh preserves focused control and scroll without repeating writes', async ({
  page,
}) => {
  const api = await service(page);
  let reads = 0;
  await page.route('**/content-sources/runs/run', (route) =>
    route.fulfill({
      json: {
        id: 'run',
        mapping_id: 'mapping',
        policy_revision: 4,
        control_revision: 10,
        status: ++reads === 1 ? 'running' : 'succeeded',
        stopping: false,
        retry_of_run_id: null,
        counters: {},
        enumeration_complete: true,
        created_at: '2026-11-11T00:00:00Z',
        finished_at: reads === 1 ? null : '2026-11-11T00:05:00Z',
        can_cancel: false,
        can_retry: false,
      },
    }),
  );
  await prepareSourceReview(page);
  await page.clock.install();
  await page.getByRole('button', { name: 'Approve and start sync', exact: true }).click();
  const check = page.getByRole('button', { name: 'Check status', exact: true });
  await check.focus();
  const main = page.locator('ffk-shell main');
  const scrollTop = await main.evaluate((element) => element.scrollTop);
  expect(reads).toBe(1);
  await page.clock.fastForward(15000);
  await expect(
    page.getByRole('heading', { name: 'Run status: Completed', exact: true }),
  ).toBeVisible();
  await expect(check).toBeFocused();
  expect(await main.evaluate((element) => element.scrollTop)).toBe(scrollTop);
  expect(reads).toBe(2);
  await page.clock.fastForward(60000);
  expect(reads).toBe(2);
  expect(api.writes.map((row) => row.path)).toEqual([
    '/mapping-validations',
    '/mapping-validations/validation/continue',
    '/mapping-reviews',
    '/mappings',
    '/mappings/mapping/sync',
  ]);
});
for (const width of [1440, 390]) {
  for (const theme of ['light', 'dark'] as const) {
    test(`folder history separates a pending revision from its publication at ${width}px ${theme}`, async ({
      page,
    }) => {
      const es = theme === 'dark';
      const errors: string[] = [];
      page.on('pageerror', (error) => errors.push(error.message));
      page.on('console', (message) => {
        if (message.type() === 'error') errors.push(message.text());
      });
      await page.setViewportSize({ width, height: 900 });
      await page.addInitScript((value) => localStorage.setItem('koinon-theme', value), theme);
      await service(page, es ? 'es-ES' : 'en-US');
      const publishedVersion = 'a'.repeat(2048);
      await page.route(
        (url) => url.pathname.endsWith('/content-sources/runs/run/items'),
        (route) =>
          route.fulfill({
            json: {
              items: [
                {
                  id: 'report',
                  name: 'Report.pdf',
                  relative_path: ['Report.pdf'],
                  status: 'processing',
                  resolved_mode: 'document',
                  resolved_format: '.pdf',
                  remote_version: 'next-report',
                  last_publication: {
                    remote_version: publishedVersion,
                    published_at: '2026-11-10T12:00:00Z',
                    searchable: true,
                  },
                },
                {
                  id: 'table',
                  name: 'Budget.xlsx',
                  relative_path: ['Budget.xlsx'],
                  status: 'processing',
                  resolved_mode: 'dataset',
                  resolved_format: '.xlsx',
                  remote_version: 'next-table',
                  last_publication: {
                    remote_version: 'budget-5',
                    published_at: '2026-11-09T03:00:00Z',
                    searchable: false,
                  },
                },
              ],
              next_cursor: null,
            },
          }),
      );
      await prepareSourceReview(page, es);
      await page
        .getByRole('button', {
          name: es ? 'Aprobar e iniciar sincronización' : 'Approve and start sync',
          exact: true,
        })
        .click();
      const run = page.getByRole('region', {
        name: es ? 'Detalles de la ejecución' : 'Run details',
      });
      const report = run.locator('.source-row').filter({ hasText: 'Report.pdf' });
      const table = run.locator('.source-row').filter({ hasText: 'Budget.xlsx' });
      await expect(report).toContainText(es ? 'Procesando' : 'Processing');
      await expect(report).toContainText(
        es
          ? 'Versión publicada disponible en las búsquedas'
          : 'Published version available in search',
      );
      await expect(table).toContainText(
        es
          ? 'La versión publicada no está disponible en las búsquedas'
          : 'Published version unavailable in search',
      );
      const summary = report.locator('summary');
      const version = report.locator('bdi');
      await expect(version).toBeHidden();
      await summary.focus();
      await summary.press('Enter');
      await expect(version).toBeVisible();
      await expect(version).toHaveText(publishedVersion);
      await expect(summary).toBeFocused();
      const bounds = await version.evaluate((node) => {
        const range = document.createRange();
        range.selectNodeContents(node);
        const box = range.getBoundingClientRect();
        return { left: box.left, right: box.right, width: document.documentElement.clientWidth };
      });
      expect(bounds.left).toBeGreaterThanOrEqual(0);
      expect(bounds.right).toBeLessThanOrEqual(bounds.width);
      await summary.press('Space');
      await expect(version).toBeHidden();
      expect(errors).toEqual([]);
    });
  }
}
for (const width of [1440, 390]) {
  test(`a terminal refresh clears protected names after final mapping access denial at ${width}px`, async ({
    page,
  }) => {
    const es = width === 390;
    await page.setViewportSize({ width, height: 1000 });
    await page.addInitScript(
      (theme) => localStorage.setItem('koinon-theme', theme),
      es ? 'dark' : 'light',
    );
    const api = await service(page, es ? 'es-ES' : 'en-US');
    let denied = false;
    let runReads = 0;
    await page.route('**/content-sources/runs/run', (route) => {
      runReads++;
      if (!denied) return route.fallback();
      return route.fulfill({
        json: {
          id: 'run',
          mapping_id: 'mapping',
          policy_revision: 4,
          control_revision: 10,
          status: 'succeeded',
          stopping: false,
          retry_of_run_id: null,
          counters: {},
          enumeration_complete: true,
          created_at: '2026-11-11T00:00:00Z',
          finished_at: '2026-11-11T00:05:00Z',
          can_cancel: false,
          can_retry: false,
        },
      });
    });
    await page.route('**/content-sources/mappings/mapping', (route) => {
      if (!denied) return route.fallback();
      return route.fulfill({
        json: {
          id: 'mapping',
          revision: 4,
          policy_revision: 4,
          latest_review_revision: 4,
          control_revision: 10,
          connection_id: 'account',
          status: 'active',
          next_run_at: null,
          can_pause: false,
          can_resume: false,
          can_retire: false,
          can_sync: false,
          policy: {
            connection_id: 'account',
            drive_id: 'drive',
            root_id: 'root',
            destination: {
              workspace_id: 'workspace-one',
              project_id: 'project-one',
              parent_id: 'collection-one',
            },
            mode: 'document',
            hierarchy: 'preserve',
            recursive: true,
            formats: ['.pdf'],
            excluded_ids: [],
            removal_policy: 'pause_for_review',
            schedule: { kind: 'manual' },
            schema_version: 1,
          },
          presentation: {
            source_root: null,
            destination: null,
            unavailable_reason: 'access_denied',
          },
        },
      });
    });
    await prepareSourceReview(page, es);
    await page.clock.install();
    await page
      .getByRole('button', {
        name: es ? 'Aprobar e iniciar sincronización' : 'Approve and start sync',
        exact: true,
      })
      .click();
    await expect(
      page.getByRole('region', { name: es ? 'Detalles de la ejecución' : 'Run details' }),
    ).toContainText(file.name);
    denied = true;
    await page.clock.runFor(15000);
    await expect(page.getByRole('alert')).toContainText(
      es
        ? 'No se ha podido comprobar el acceso al origen. Inténtalo de nuevo.'
        : 'Source access could not be checked. Try again.',
    );
    await expect(page.locator('body')).not.toContainText(file.name);
    await expect(page.locator('body')).not.toContainText(root.name);
    await expect(page.locator('body')).not.toContainText(
      es ? 'Todavía no hay sincronizaciones.' : 'No synchronizations yet.',
    );
    await expect(
      page.getByRole('region', { name: es ? 'Detalles de la ejecución' : 'Run details' }),
    ).toHaveCount(0);
    await expect(
      page.getByRole('button', {
        name: es ? 'Pausar sincronización' : 'Pause synchronization',
        exact: true,
      }),
    ).toHaveCount(0);
    const lastReads = runReads;
    await page.clock.runFor(30000);
    expect(runReads).toBe(lastReads);
    expect(api.writes).toHaveLength(5);
    await capture(page, `refresh-denied-${width}-${es ? 'dark' : 'light'}`);
  });
}
test('status refresh honors an actual Retry-After header and replaces its stale notice on recovery', async ({
  page,
}) => {
  const api = await service(page);
  let reads = 0;
  await page.route('**/content-sources/runs/run', (route) => {
    reads++;
    if (reads === 2)
      return route.fulfill({
        status: 429,
        headers: { 'Retry-After': '120' },
        json: { detail: 'Try later.' },
      });
    return route.fallback();
  });
  await prepareSourceReview(page);
  await page.clock.install();
  await page.getByRole('button', { name: 'Approve and start sync', exact: true }).click();
  const region = page.getByRole('region', { name: 'Run details' });
  const check = page.getByRole('button', { name: 'Check status', exact: true });
  await expect(check).toBeEnabled();
  const originalCheck = await region.locator('time').first().getAttribute('datetime');
  await page.clock.runFor(15000);
  const stale = page.getByText('Status could not be refreshed. Showing the last checked status.', {
    exact: true,
  });
  await expect(stale).toBeVisible();
  await expect(check).toBeDisabled();
  expect(await region.locator('time').first().getAttribute('datetime')).toBe(originalCheck);
  await capture(page, 'refresh-stale-1440-light');
  await page.clock.runFor(100000);
  expect(reads).toBe(2);
  // The next polling tick can follow the server deadline by up to 15 seconds.
  await page.clock.runFor(35000);
  await expect(stale).toHaveCount(0);
  await expect(check).toBeEnabled();
  expect(reads).toBe(3);
  expect(await region.locator('time').first().getAttribute('datetime')).not.toBe(originalCheck);
  await expect(page.locator('body')).not.toContainText(
    'Could not load synchronizations. Try again.',
  );
  expect(api.writes).toHaveLength(5);
  await capture(page, 'refresh-recovered-1440-light');
});
test('conflicted Spanish review keeps approval disabled and exposes actual destination paths', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('koinon-theme', 'dark'));
  const api = await service(page, 'es-ES');
  await page.route('**/mapping-reviews/review/items?**', (route) =>
    route.fulfill({
      json: {
        review_id: 'review',
        normalized_policy: reviewedFolderPolicy,
        source_root: { ...root, relative_path: [root.name] },
        policy_revision: 4,
        review_digest: 'digest',
        expires_at: '2099-01-01T00:00:00Z',
        items: [
          {
            ...file,
            filename: file.name,
            ancestry: [],
            relative_path: ['Source folder', file.name],
            action: 'create',
            reason: null,
            destination_relative_path: ['Conflicting folder', file.name],
            collision: 'destination_name',
          },
        ],
        next_cursor: null,
        enumeration_complete: true,
        total: 1,
        observed_count: 1,
        known_bytes: 0,
        unknown_size_count: 1,
        can_apply: false,
        destination,
      },
    }),
  );
  await prepareSourceReview(page, true);
  await expect(
    page.getByRole('button', { name: 'Aprobar e iniciar sincronización', exact: true }),
  ).toBeDisabled();
  await expect(
    page.getByText('Ya existe un elemento en esta ruta de destino.', { exact: true }),
  ).toBeVisible();
  await expect(page.getByText('Conflicting folder / ' + file.name, { exact: true })).toBeVisible();
  expect(api.writes.map((row) => row.path)).toEqual([
    '/mapping-validations',
    '/mapping-validations/validation/continue',
    '/mapping-reviews',
  ]);
  await capture(page, 'conflict-390-dark-es');
});
for (const width of [390, 1440]) {
  for (const theme of ['light', 'dark'] as const) {
    test(`existing synchronization edits retain authorized settings and cancel without writes at ${width} ${theme}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 1000 });
      await page.emulateMedia({ colorScheme: theme });
      await page.addInitScript((value) => localStorage.setItem('koinon-theme', value), theme);
      const errors: string[] = [];
      page.on('pageerror', (error) => errors.push(error.message));
      page.on('console', (message) => {
        if (message.type() === 'error') errors.push(message.text());
      });
      const { writes } = await service(page);
      const policy = {
        schema_version: 1,
        connection_id: 'account',
        drive_id: 'drive',
        root_id: 'root',
        destination: {
          workspace_id: 'workspace-one',
          project_id: 'project-one',
          parent_id: 'collection-one',
        },
        mode: 'document',
        hierarchy: 'preserve',
        recursive: true,
        formats: ['.pdf'],
        excluded_ids: [],
        removal_policy: 'pause_for_review',
        schedule: { kind: 'calendar', timezone: 'Europe/Madrid', time: '09:30', weekdays: [1, 3] },
      };
      const mapping = {
        id: 'mapping',
        revision: 4,
        policy_revision: 4,
        latest_review_revision: 4,
        control_revision: 9,
        connection_id: 'account',
        policy,
        status: 'active',
        next_run_at: null,
        can_sync: true,
        can_pause: true,
        can_resume: false,
        can_retire: true,
        presentation: {
          source_root: { name: root.name, relative_path: [] },
          destination,
          unavailable_reason: null,
        },
      };
      let reads = 0;
      await page.route(/\/content-sources\/mappings(?:\?|$)/, (route) =>
        route.fulfill({ json: { items: [mapping], next_cursor: null } }),
      );
      await page.route('**/content-sources/mappings/mapping', (route) => {
        reads++;
        return route.fulfill({
          json: {
            ...mapping,
            presentation: {
              ...mapping.presentation,
              source_root: {
                name: reads === 1 ? 'Previous folder label' : root.name,
                relative_path: [],
              },
            },
          },
        });
      });
      await page.goto('/library/synchronization');
      await page.getByRole('button', { name: 'View synchronization', exact: true }).click();
      await page.getByRole('button', { name: 'Edit rules', exact: true }).click();
      await expect(
        page.getByRole('heading', { name: 'Edit synchronization', exact: true }),
      ).toBeVisible();
      const headingBox = await page
        .getByRole('heading', { name: 'Edit synchronization', exact: true })
        .boundingBox();
      const shellHeader = await page.getByRole('banner').boundingBox();
      expect(headingBox!.y).toBeGreaterThanOrEqual(shellHeader!.y + shellHeader!.height);
      await expect(page.getByRole('region', { name: 'Current source', exact: true })).toContainText(
        root.name,
      );
      await expect(page.locator('body')).not.toContainText('Previous folder label');
      expect(reads).toBe(2);
      await capture(page, `edit-content-${width}-${theme}`);
      await page.getByRole('button', { name: 'Continue', exact: true }).click();
      await expect(
        page.getByText('Selected destination: Reference library', { exact: true }),
      ).toBeVisible();
      await page.getByRole('button', { name: 'Continue', exact: true }).click();
      await expect(page.getByLabel('Time zone', { exact: true })).toHaveValue('Europe/Madrid');
      await expect(page.getByLabel('Local time', { exact: true })).toHaveValue('09:30');
      await page.getByLabel('Local time', { exact: true }).fill('11:00');
      await capture(page, `edit-updates-${width}-${theme}`);
      await page.getByRole('button', { name: 'Connected sources', exact: true }).click();
      await page
        .getByRole('button', { name: 'Return to synchronization setup', exact: true })
        .click();
      await expect(
        page.getByRole('heading', { name: 'Edit synchronization', exact: true }),
      ).toBeVisible();
      await expect(page.getByRole('region', { name: 'Current source', exact: true })).toContainText(
        root.name,
      );
      await expect(
        page.getByRole('combobox', { name: 'Connected account', exact: true }),
      ).toHaveValue('account');
      await expect(
        page.getByRole('combobox', { name: 'Connected account', exact: true }),
      ).toBeDisabled();
      await page.getByRole('button', { name: 'Continue', exact: true }).click();
      await page.getByRole('button', { name: 'Continue', exact: true }).click();
      await expect(page.getByLabel('Local time', { exact: true })).toHaveValue('11:00');
      expect(writes).toEqual([]);
      await page.getByRole('button', { name: 'Review synchronization', exact: true }).click();
      await expect(
        page.getByRole('button', { name: 'Review prepared selection', exact: true }),
      ).toBeVisible();
      const preparedWrites = [...writes];
      expect(preparedWrites.map((write) => write.path)).toEqual([
        '/mapping-validations',
        '/mapping-validations/validation/continue',
      ]);
      expect(preparedWrites[0].body).toMatchObject({
        mapping_id: 'mapping',
        connection_id: 'account',
        drive_id: 'drive',
        root_id: 'root',
        schedule: { time: '11:00' },
      });
      await page.getByRole('button', { name: 'Connected sources', exact: true }).click();
      await page
        .getByRole('button', { name: 'Return to synchronization setup', exact: true })
        .click();
      await expect(
        page.getByRole('button', { name: 'Review prepared selection', exact: true }),
      ).toBeVisible();
      await page.getByRole('button', { name: 'Back', exact: true }).click();
      await expect(page.getByLabel('Local time', { exact: true })).toHaveValue('11:00');
      await page.getByRole('button', { name: 'Back', exact: true }).click();
      await expect(
        page.getByText('Selected destination: Reference library', { exact: true }),
      ).toBeVisible();
      await page.getByRole('button', { name: 'Back', exact: true }).click();
      await expect(page.getByRole('region', { name: 'Current source', exact: true })).toContainText(
        root.name,
      );
      await expect(page.locator('ffk-source-browser')).toHaveCount(0);
      await expect(
        page.getByRole('combobox', { name: 'Connected account', exact: true }),
      ).toBeDisabled();
      await capture(page, `prepared-edit-return-${width}-${theme}`);
      const cancel = page.getByRole('button', { name: 'Cancel changes', exact: true });
      await cancel.focus();
      await page.keyboard.press('Enter');
      await expect(page.getByRole('button', { name: 'Edit rules', exact: true })).toBeVisible();
      expect(writes).toEqual(preparedWrites);
      expect(reads).toBe(5);
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
      ).toBe(true);
      expect(errors).toEqual([]);
    });
  }
}

test('a Spanish setup returns from accounts with safe settings and explicit source recheck', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('koinon-theme', 'dark'));
  const api = await service(page, 'es-ES');
  await page.goto('/library/synchronization');
  await page.getByRole('button', { name: 'Nueva sincronización', exact: true }).click();
  await page
    .getByRole('combobox', { name: 'Cuenta conectada', exact: true })
    .selectOption('account');
  await page.getByRole('button', { name: 'Research shared drive', exact: true }).click();
  await page.getByRole('button', { name: 'Usar esta carpeta', exact: true }).click();
  await page.getByRole('button', { name: 'Continuar', exact: true }).click();
  for (const name of ['Research operations', 'Operations intelligence']) {
    await page.getByRole('treeitem', { name, exact: true }).focus();
    await page.keyboard.press('ArrowRight');
  }
  await page.getByRole('treeitem', { name: 'Reference library', exact: true }).focus();
  await page.keyboard.press('Enter');
  await page.getByRole('button', { name: 'Continuar', exact: true }).click();
  await page.getByRole('combobox', { name: 'Programación', exact: true }).selectOption('weekly');
  await page.getByLabel('Hora local', { exact: true }).fill('11:15');
  await page.getByRole('button', { name: 'Fuentes conectadas', exact: true }).click();
  const back = page.getByRole('button', {
    name: 'Volver a configurar la sincronización',
    exact: true,
  });
  await expect(back).toBeVisible();
  expect((await back.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await capture(page, 'account-return-390-dark-es');
  await back.focus();
  await page.keyboard.press('Enter');
  await expect(
    page.getByText('Elige de nuevo el origen. Se han conservado los demás ajustes.', {
      exact: true,
    }),
  ).toBeVisible();
  await expect(page.locator('body')).not.toContainText(root.name);
  await expect(page.getByRole('combobox', { name: 'Cuenta conectada', exact: true })).toHaveValue(
    'account',
  );
  await capture(page, 'account-return-recheck-390-dark-es');
  await page.getByRole('button', { name: 'Research shared drive', exact: true }).click();
  await page.getByRole('button', { name: 'Usar esta carpeta', exact: true }).click();
  await page.getByRole('button', { name: 'Continuar', exact: true }).click();
  await expect(
    page.getByText('Destino seleccionado: Reference library', { exact: true }),
  ).toBeVisible();
  await page.getByRole('button', { name: 'Continuar', exact: true }).click();
  await expect(page.getByRole('combobox', { name: 'Programación', exact: true })).toHaveValue(
    'weekly',
  );
  await expect(page.getByLabel('Hora local', { exact: true })).toHaveValue('11:15');
  expect(api.writes).toEqual([]);
});

test('returning from accounts preserves a recoverable preparation without creating or starting work', async ({
  page,
}) => {
  const api = await service(page);
  await prepareSourceReview(page, false, false);
  await expect(
    page.getByRole('button', { name: 'Review prepared selection', exact: true }),
  ).toBeVisible();
  const writes = [...api.writes];
  await page.getByRole('button', { name: 'Connected sources', exact: true }).click();
  await page.getByRole('button', { name: 'Return to synchronization setup', exact: true }).click();
  await expect(
    page.getByRole('button', { name: 'Review prepared selection', exact: true }),
  ).toBeVisible();
  expect(api.writes).toEqual(writes);
  await expect(
    page.getByRole('button', { name: 'Approve and start sync', exact: true }),
  ).toHaveCount(0);
});

test('lost approval checks its receipt and requires a fresh explicit start', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await service(page);
  const approvals: Record<string, unknown>[] = [];
  let syncs = 0;
  await page.route('**/content-sources/mappings', (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    approvals.push(route.request().postDataJSON());
    return route.abort('failed');
  });
  await page.route('**/content-sources/mappings/mapping/operations/**', (route) =>
    route.fulfill({
      json: {
        kind: 'policy',
        receipt: {
          ...receipt,
          operation_id: approvals[0]['operation_id'],
          action: 'apply',
          disposition: 'accepted',
        },
      },
    }),
  );
  await page.route('**/content-sources/mappings/mapping', (route) =>
    route.fulfill({
      json: {
        id: 'mapping',
        revision: 4,
        policy_revision: 4,
        latest_review_revision: 4,
        control_revision: 9,
        connection_id: 'account',
        policy: {
          connection_id: 'account',
          drive_id: 'drive',
          root_id: 'root',
          destination: { parent_id: 'collection-one' },
          hierarchy: 'preserve',
          mode: 'document',
          formats: ['.pdf'],
          excluded_ids: [],
          recursive: true,
          schedule: { kind: 'manual' },
          removal_policy: 'pause_for_review',
          schema_version: 1,
        },
        status: 'active',
        next_run_at: null,
        can_pause: true,
        can_resume: false,
        can_retire: true,
        can_sync: true,
        presentation: {
          source_root: { name: root.name, relative_path: [] },
          destination,
          unavailable_reason: null,
        },
      },
    }),
  );
  await page.route('**/content-sources/mappings/mapping/sync', (route) => {
    syncs++;
    return route.fallback();
  });
  await prepareSourceReview(page);
  await page.getByRole('button', { name: 'Approve and start sync', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Approval result is unknown');
  await expect(page.locator('ffk-synchronization-page button.primary')).toHaveText([
    'Check request',
  ]);
  await expect(
    page.getByRole('button', { name: 'Approve and start sync', exact: true }),
  ).toBeDisabled();
  await capture(page, 'approval-unknown-1440-light');
  await page.getByRole('button', { name: 'Check request', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Start sync', exact: true })).toBeVisible();
  expect(approvals).toHaveLength(1);
  expect(syncs).toBe(0);
  const pause = page.getByRole('button', { name: 'Pause synchronization', exact: true });
  await pause.click();
  await expect(
    page.getByRole('dialog').getByRole('button', { name: 'Cancel', exact: true }),
  ).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(pause).toBeFocused();
  await capture(page, 'approval-recovered-1440-light');
  await page.reload();
  expect(approvals).toHaveLength(1);
  expect(syncs).toBe(0);
});

test('cancelling while consent begins discards its late response and closes the window', async ({
  page,
  context,
  baseURL,
}) => {
  await service(page);
  let release!: () => void;
  const gate = new Promise<void>((resolve) => (release = resolve));
  await page.route('**/content-sources/authorizations', async (route) => {
    await gate;
    return route.fulfill({
      json: {
        connection_id: 'account',
        challenge_id: 'challenge',
        callback_uri: new URL('/source-callback', baseURL).href,
        authorization_url: new URL('/provider-consent?state=expected', baseURL).href,
        expires_at: '2099-01-01T00:00:00Z',
      },
    });
  });
  await page.goto('/account/connected-sources');
  await page.getByRole('button', { name: 'Connect account: Google Drive', exact: true }).click();
  const response = page.waitForResponse('**/content-sources/authorizations');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await expect(page.getByText('Waiting for account connection…', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  release();
  await response;
  await expect(
    page.getByText('Account connection was cancelled. No synchronization was created.', {
      exact: true,
    }),
  ).toBeVisible();
  await expect(page.getByText('Waiting for account connection…', { exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Open sign-in', exact: true })).toHaveCount(0);
  await expect.poll(() => context.pages().length).toBe(1);
});
test('expired review cannot approve and keeps refresh explicit', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 1000 });
  const api = await service(page);
  await page.route('**/mapping-reviews/review/items?**', (route) =>
    route.fulfill({
      json: {
        review_id: 'review',
        normalized_policy: reviewedFolderPolicy,
        source_root: { ...root, relative_path: [root.name] },
        policy_revision: 4,
        review_digest: 'digest',
        expires_at: '2000-01-01T00:00:00Z',
        items: [],
        next_cursor: null,
        enumeration_complete: true,
        total: 0,
        observed_count: 0,
        known_bytes: 0,
        unknown_size_count: 0,
        can_apply: true,
        destination,
      },
    }),
  );
  await prepareSourceReview(page);
  await expect(
    page.getByRole('button', { name: 'Approve and start sync', exact: true }),
  ).toBeDisabled();
  await expect(
    page.getByRole('button', { name: 'Review prepared selection', exact: true }),
  ).toBeEnabled();
  expect(api.writes.map((row) => row.path)).toEqual([
    '/mapping-validations',
    '/mapping-validations/validation/continue',
    '/mapping-reviews',
  ]);
  await capture(page, 'review-expired-390-light');
});

test('lost continuation reloads status without replay and requires explicit resume', async ({
  page,
}) => {
  const api = await service(page);
  let continuations = 0;
  const preparation = (complete = false) => ({
    validation_id: 'validation',
    revision: continuations + 1,
    state: complete ? 'complete' : 'verifying',
    expires_at: '2099-01-01T00:00:00Z',
    continuation_token: complete ? null : 'next-token',
    enumeration_complete: complete,
    observed_count: null,
    total: null,
    manifest_sha256: complete ? 'manifest' : null,
    reason_code: null,
  });
  await page.route('**/mapping-validations/validation/continue', (route) => {
    continuations++;
    return continuations === 1 ? route.abort('failed') : route.fulfill({ json: preparation(true) });
  });
  await page.route('**/mapping-validations/validation', (route) =>
    route.fulfill({ json: preparation() }),
  );
  await prepareSourceReview(page, false, false);
  await expect(page.getByRole('button', { name: 'Check request', exact: true })).toBeVisible();
  await capture(page, 'preparation-unknown');
  await page.reload();
  await expect(page.getByRole('button', { name: 'Resume preparation', exact: true })).toBeVisible();
  expect(continuations).toBe(1);
  await expect(
    page.getByRole('button', { name: 'Approve and start sync', exact: true }),
  ).toHaveCount(0);
  await page.getByRole('button', { name: 'Resume preparation', exact: true }).click();
  await expect(
    page.getByRole('button', { name: 'Review prepared selection', exact: true }),
  ).toBeVisible();
  expect(continuations).toBe(2);
  expect(api.writes.filter((row) => row.path === '/mapping-validations')).toHaveLength(1);
  const retained = await page.evaluate(() => sessionStorage.getItem('koinon-source-recovery'));
  expect(retained).not.toContain('next-token');
  expect(retained).not.toContain('Research');
  await capture(page, 'preparation-resumed');
});

test('a later-page preparation collision blocks review and exposes selection corrections', async ({
  page,
}) => {
  await service(page);
  let slices = 0;
  await page.route('**/mapping-validations/validation/continue', (route) => {
    slices++;
    return route.fulfill({
      json: {
        validation_id: 'validation',
        revision: slices + 1,
        state: slices === 2 ? 'blocked' : 'scanning',
        expires_at: '2099-01-01T00:00:00Z',
        continuation_token: slices === 2 ? null : 'second-page',
        enumeration_complete: slices === 2,
        observed_count: null,
        total: null,
        manifest_sha256: null,
        reason_code: slices === 2 ? 'SOURCE_NAME_COLLISION' : null,
      },
    });
  });
  await prepareSourceReview(page, false, false);
  await expect(
    page.getByText('Source files resolve to the same destination path.', { exact: true }),
  ).toBeVisible();
  expect(slices).toBe(2);
  await expect(
    page.getByRole('button', { name: 'Review prepared selection', exact: true }),
  ).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Edit selection', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Change destination', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Abandon preparation', exact: true }).click();
  await expect(
    page.getByRole('dialog').getByRole('button', { name: 'Cancel', exact: true }),
  ).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toBeHidden();
  await expect(
    page.getByRole('button', { name: 'Abandon preparation', exact: true }),
  ).toBeFocused();
  await capture(page, 'preparation-blocked');
});

test('files cannot replace the source folder in a new synchronization', async ({ page }) => {
  const api = await service(page);
  await prepareSourceReview(page);
  expect(api.writes[0].body).toMatchObject({
    schema_version: 2,
    root_id: 'root',
    recursive: true,
    excluded_ids: [],
  });
  await expect(
    page.getByRole('button', { name: 'Approve and start sync', exact: true }),
  ).toBeEnabled();
});

test('denial on a later review page removes prior authorized names and totals', async ({
  page,
}) => {
  await service(page);
  await page.route('**/mapping-reviews/review/items?**', (route) => {
    if (new URL(route.request().url()).searchParams.has('cursor'))
      return route.fulfill({ status: 403, json: { detail: 'Access changed' } });
    return route.fulfill({
      json: {
        review_id: 'review',
        normalized_policy: reviewedFolderPolicy,
        source_root: { ...root, relative_path: [root.name] },
        validation_id: 'validation',
        root_kind: 'folder',
        policy_revision: 4,
        review_digest: 'digest',
        expires_at: '2099-01-01T00:00:00Z',
        items: [
          {
            ...file,
            name: 'CURRENT_AUTHORIZED_NAME.pdf',
            filename: 'CURRENT_AUTHORIZED_NAME.pdf',
            ancestry: [],
            relative_path: ['CURRENT_AUTHORIZED_NAME.pdf'],
            destination_relative_path: ['CURRENT_AUTHORIZED_NAME.pdf'],
            action: 'create',
            collision: 'none',
            reason: null,
          },
        ],
        next_cursor: 'second',
        enumeration_complete: true,
        total: null,
        observed_count: null,
        known_bytes: null,
        unknown_size_count: null,
        can_apply: true,
        destination,
      },
    });
  });
  await prepareSourceReview(page);
  await expect(page.locator('ffk-synchronization-page')).toContainText(
    'CURRENT_AUTHORIZED_NAME.pdf',
  );
  await page.getByRole('button', { name: 'Continue browsing', exact: true }).click();
  await expect(page.locator('ffk-synchronization-page')).not.toContainText(
    'CURRENT_AUTHORIZED_NAME.pdf',
  );
  await expect(page.locator('ffk-synchronization-page')).not.toContainText(root.name);
  await expect(
    page.getByRole('button', { name: 'Approve and start sync', exact: true }),
  ).toHaveCount(0);
});

for (const width of [1440, 390, 320])
  for (const theme of ['light', 'dark'] as const) {
    test(`spreadsheet correspondence requires explicit table choices at ${width} ${theme}`, async ({
      page,
    }) => {
      const es = theme === 'dark';
      const t = (en: string, spanish: string) => (es ? spanish : en);
      await page.setViewportSize({ width, height: 1000 });
      await page.emulateMedia({ colorScheme: theme });
      await page.addInitScript((value) => localStorage.setItem('koinon-theme', value), theme);
      const errors: string[] = [];
      page.on('pageerror', (error) => errors.push(error.message));
      page.on('console', (message) => {
        if (message.type() === 'error') errors.push(message.text());
      });
      await service(page, es ? 'es-ES' : 'en-US');
      const mapping = {
        id: 'mapping',
        revision: 4,
        policy_revision: 4,
        latest_review_revision: 4,
        control_revision: 9,
        connection_id: 'account',
        policy: reviewedFolderPolicy,
        status: 'active',
        next_run_at: null,
        can_sync: true,
        can_pause: true,
        can_resume: false,
        can_retire: true,
        presentation: {
          source_root: { name: root.name, relative_path: [] },
          destination,
          unavailable_reason: null,
        },
      };
      const run = {
        id: 'run',
        mapping_id: 'mapping',
        policy_revision: 4,
        control_revision: 10,
        status: 'partial',
        stopping: false,
        retry_of_run_id: null,
        counters: {},
        enumeration_complete: true,
        created_at: '2026-11-11T00:00:00Z',
        finished_at: '2026-11-11T00:01:00Z',
        can_cancel: false,
        can_retry: false,
      };
      await page.route(/\/content-sources\/mappings(?:\?|$)/, (route) =>
        route.fulfill({ json: { items: [mapping], next_cursor: null } }),
      );
      await page.route('**/content-sources/mappings/mapping', (route) =>
        route.fulfill({ json: mapping }),
      );
      await page.route('**/content-sources/mappings/mapping/runs*', (route) =>
        route.fulfill({ json: { items: [run], next_cursor: null } }),
      );
      await page.route('**/content-sources/runs/run', (route) => route.fulfill({ json: run }));
      await page.route('**/content-sources/runs/run/items*', (route) =>
        route.fulfill({
          json: {
            items: [
              {
                id: 'work',
                object_id: 'object',
                generation: 2,
                remote_version: 'version-2',
                kind: 'file',
                name: workbook.name,
                relative_path: [workbook.name],
                status: 'conflict',
                error_code: 'SOURCE_MEMBER_REVIEW_REQUIRED',
                source_id: 'source',
                asset_id: 'dataset',
                attempt_id: null,
                updated_at: '2026-11-11T00:01:00Z',
                resolved_mode: 'dataset',
              },
            ],
            next_cursor: null,
          },
        }),
      );
      const preview = {
        object_id: 'object',
        remote_version: 'version-2',
        mapping_revision: 4,
        processing_revision: 'processing-1',
        content_sha256: 'content',
        baseline_sha256: 'baseline',
        new_locator_set_sha256: 'locators',
        parser_fingerprint: 'parser',
        previous_members: [
          {
            table_id: 'prior-one',
            catalog_table_id: 'catalog-one',
            locator: 'worksheet:["Sales",0,1]',
            name: 'Sales',
          },
          {
            table_id: 'prior-two',
            catalog_table_id: 'catalog-two',
            locator: 'worksheet:["Sales",10,11]',
            name: 'Sales',
          },
        ],
        new_members: [
          { locator: 'worksheet:["Current"]', name: 'Current quarter', ambiguous: false },
          { locator: 'worksheet:["Forecast"]', name: 'Forecast', ambiguous: false },
        ],
      };
      let previews = 0;
      let reviewed: Record<string, unknown> | null = null;
      await page.route(
        '**/content-sources/mappings/mapping/objects/object/replacement-preview',
        (route) => {
          expect(route.request().postDataJSON()).toEqual({
            expected_revision: 4,
            remote_version: 'version-2',
          });
          previews++;
          return route.fulfill({ json: preview });
        },
      );
      await page.route('**/content-sources/mappings/mapping/reviews', (route) => {
        reviewed = route.request().postDataJSON();
        return route.fulfill({ json: receipt });
      });
      await page.route('**/content-sources/mapping-reviews/review/items*', (route) =>
        route.fulfill({
          json: {
            review_id: 'review',
            normalized_policy: reviewed,
            source_root: { ...root, relative_path: [root.name] },
            next_occurrence_at: null,
            policy_revision: 4,
            review_digest: 'digest',
            expires_at: '2099-01-01T00:00:00Z',
            items: [],
            next_cursor: null,
            enumeration_complete: true,
            total: 1,
            observed_count: 1,
            known_bytes: 512,
            unknown_size_count: 0,
            can_apply: true,
            destination,
          },
        }),
      );
      await page.goto('/library/synchronization');
      await page
        .getByRole('button', { name: t('View synchronization', 'Ver sincronización'), exact: true })
        .click();
      await page.getByRole('button', { name: t('View run', 'Ver ejecución'), exact: true }).click();
      await page
        .getByRole('button', { name: t('Review tables', 'Revisar tablas'), exact: true })
        .click();
      const editor = page.locator('ffk-table-correspondence');
      await expect(
        editor.getByRole('heading', {
          name: t('Review table changes', 'Revisar cambios en las tablas'),
        }),
      ).toBeFocused();
      const next = editor.getByRole('button', {
        name: t('Continue to policy review', 'Continuar a la revisión de reglas'),
      });
      await expect(next).toBeDisabled();
      const conflictingActions = [
        t('Sync now', 'Sincronizar ahora'),
        t('Edit rules', 'Editar reglas'),
        t('Pause synchronization', 'Pausar sincronización'),
        t('Retire synchronization', 'Retirar sincronización'),
      ].map((name) => page.getByRole('button', { name, exact: true }));
      for (const action of conflictingActions) await expect(action).toBeDisabled();
      await expect(
        page.getByText(
          t(
            'Complete or cancel the table review before changing this synchronization.',
            'Completa o cancela la revisión de tablas antes de cambiar esta sincronización.',
          ),
          { exact: true },
        ),
      ).toBeVisible();
      await expect(
        page.getByRole('button', { name: t('Check status', 'Comprobar estado'), exact: true }),
      ).toBeEnabled();
      await capture(page, `correspondence-empty-${width}-${theme}`);
      await editor
        .getByRole('button', { name: t('Cancel table review', 'Cancelar revisión de tablas') })
        .click();
      const opener = page.getByRole('button', {
        name: t('Review tables', 'Revisar tablas'),
        exact: true,
      });
      await expect(opener).toBeFocused();
      for (const action of conflictingActions) await expect(action).toBeEnabled();
      await opener.press('Enter');
      await expect(next).toBeDisabled();
      await editor.locator('select').nth(0).selectOption('prior-one');
      await expect(
        editor.locator('select').nth(1).locator('option[value="prior-one"]'),
      ).toHaveJSProperty('disabled', true);
      await editor.locator('select').nth(1).selectOption('new');
      await expect(next).toBeDisabled();
      await editor.getByRole('checkbox').focus();
      await page.keyboard.press('Space');
      await expect(next).toBeEnabled();
      await expect(editor).toContainText(t('Header row 11', 'Fila de encabezado 11'));
      await expect(editor).not.toContainText('worksheet:');
      await capture(page, `correspondence-complete-${width}-${theme}`);
      if (width === 1440) {
        await page.evaluate(() => {
          document.documentElement.style.zoom = '2';
        });
        await next.scrollIntoViewIfNeeded();
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
          true,
        );
        await capture(page, `correspondence-zoom200-${theme}`);
        await page.evaluate(() => {
          document.documentElement.style.zoom = '';
        });
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      await next.click();
      await expect(
        page.getByRole('heading', {
          name: t('Edit synchronization', 'Editar sincronización'),
          exact: true,
        }),
      ).toBeVisible();
      await expect(
        page.getByRole('heading', {
          name: t('Table changes in this approval', 'Cambios de tablas en esta aprobación'),
        }),
      ).toBeVisible();
      expect(previews).toBe(3);
      expect(reviewed).toMatchObject({
        schema_version: 2,
        source_kind: 'folder',
        root_id: 'root',
        replacement_resolutions: [
          {
            object_id: 'object',
            remote_version: 'version-2',
            content_sha256: 'content',
            baseline_sha256: 'baseline',
            new_locator_set_sha256: 'locators',
            replacements: [
              { new_locator: 'worksheet:["Current"]', previous_table_id: 'prior-one' },
              { new_locator: 'worksheet:["Forecast"]', previous_table_id: null },
            ],
            removed_table_ids: ['prior-two'],
          },
        ],
      });
      await expect(
        page.getByRole('button', {
          name: t('Approve and start sync', 'Aprobar e iniciar sincronización'),
          exact: true,
        }),
      ).toBeEnabled();
      await capture(page, `correspondence-approval-${width}-${theme}`);
      expect(errors).toEqual([]);
    });
  }
