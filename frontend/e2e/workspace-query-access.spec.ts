// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import { expect, test, type Page } from '@playwright/test';
import { context, entry, mockService, openAdministration } from './fixtures';

async function setup(
  page: Page,
  scenario: 'save' | 'conflict' | 'denied' | 'viewer' = 'save',
  spanish = false,
) {
  await mockService(page);
  const writes: { workspace: string; body: unknown }[] = [];
  const reads: string[] = [];
  const permissions =
    scenario === 'viewer' ? ['query:execute'] : ['settings:write', 'query:execute'];
  await page.route('**/bff/api/v1/context', (route) =>
    route.fulfill({
      json: {
        ...context,
        tenants: [{ ...context.tenants[0], permissions: ['catalog:read', 'query:execute'] }],
        workspaces: [...context.workspaces, entry('other', 'workspace', 'Other workspace', null)],
        workspace_permissions: { 'workspace-one': permissions, other: ['query:execute'] },
      },
    }),
  );
  if (spanish)
    await page.route('**/bff/api/v1/profile', (route) =>
      route.fulfill({
        json: {
          subject: context.subject,
          display_name: 'Alex Rivera',
          locale: 'es-ES',
          time_zone: 'UTC',
          response_language: 'es',
        },
      }),
    );
  let revision = 0,
    enabled = false;
  await page.route('**/bff/api/v1/tenants/*/workspaces/*/knowledge/query-access', (route) => {
    const request = route.request(),
      workspace = new URL(request.url()).pathname.split('/').at(-3)!;
    if (request.method() === 'PUT') {
      writes.push({ workspace, body: request.postDataJSON() });
      if (scenario === 'denied')
        return route.fulfill({ status: 403, json: { code: 'ACCESS_DENIED', detail: 'Denied' } });
      if (scenario === 'conflict' && !revision) {
        revision = 4;
        enabled = true;
        return route.fulfill({ status: 409, json: { code: 'CONFLICT', detail: 'Changed' } });
      }
      enabled = request.postDataJSON().allow_direct_sql;
      ++revision;
    } else reads.push(workspace);
    return route.fulfill({
      json: {
        tenant_id: 'tenant-one',
        workspace_id: workspace,
        allow_direct_sql: enabled,
        revision,
      },
    });
  });
  return { writes, reads };
}

for (const [width, theme, spanish] of [
  [1440, 'light', false],
  [390, 'dark', true],
] as const)
  test(`a workspace administrator saves direct SQL explicitly at ${width}px in ${theme}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript((theme) => localStorage.setItem('koinon-theme', theme), theme);
    const { writes, reads } = await setup(page, 'save', spanish);
    const errors: string[] = [];
    page.on('pageerror', (error) => errors.push(error.message));
    page.on('console', (message) => {
      if (message.type() === 'error') errors.push(message.text());
    });
    await page.goto('/library');
    await page.getByRole('button', { name: /Account menu|Menú de/ }).click();
    await expect(page.getByRole('menuitem', { name: /^(Activity|Actividad)$/ })).toHaveCount(0);
    await page
      .getByRole('menuitem', { name: spanish ? 'Configuración' : 'Settings', exact: true })
      .click();
    const panel = page.locator('ffk-workspace-query-access');
    await expect(
      panel.getByRole('heading', {
        name: spanish ? 'Acceso a consultas del espacio de trabajo' : 'Workspace query access',
      }),
    ).toBeVisible();
    await expect(
      page.getByRole('button', { name: /^(Knowledge answers|Model assignments)$/ }),
    ).toHaveCount(0);
    await expect(panel.getByRole('combobox').locator('option')).toHaveCount(1);
    const checkbox = panel.getByRole('checkbox', {
      name: spanish ? 'Permitir SQL directo de solo lectura' : 'Allow direct read-only SQL',
    });
    const save = panel.getByRole('button', { name: spanish ? 'Guardar cambios' : 'Save changes' });
    await expect(checkbox).not.toBeChecked();
    await expect(save).toBeDisabled();
    await checkbox.focus();
    await page.keyboard.press('Space');
    await expect(checkbox).toBeChecked();
    expect(writes).toEqual([]);
    await expect(save).toBeEnabled();
    await page.keyboard.press('Tab');
    await expect(save).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(panel.getByRole('status')).toHaveText(
      spanish ? 'Acceso a consultas guardado.' : 'Query access saved.',
    );
    expect(writes).toEqual([
      { workspace: 'workspace-one', body: { allow_direct_sql: true, expected_revision: 0 } },
    ]);
    expect(reads).toEqual(['workspace-one']);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    expect(errors).toEqual([]);
  });

for (const scenario of ['conflict', 'denied'] as const)
  test(`a ${scenario} on save invalidates the old workspace draft`, async ({ page }) => {
    const { writes, reads } = await setup(page, scenario);
    await page.goto('/library');
    await openAdministration(page, 'Settings');
    const panel = page.locator('ffk-workspace-query-access');
    const checkbox = panel.getByRole('checkbox');
    await checkbox.check();
    await panel.getByRole('button', { name: 'Save changes' }).click();
    if (scenario === 'denied') {
      await expect(panel.getByRole('alert')).toContainText('permission');
      await expect(checkbox).toHaveCount(0);
    } else {
      await expect(panel.getByRole('status')).toContainText('Review');
      await expect(checkbox).toBeChecked();
      await expect(panel.getByRole('button', { name: 'Save changes' })).toBeDisabled();
      expect(reads).toEqual(['workspace-one', 'workspace-one']);
      await checkbox.uncheck();
      await panel.getByRole('button', { name: 'Save changes' }).click();
      await expect(panel.getByRole('status')).toHaveText('Query access saved.');
      expect(writes.at(-1)?.body).toEqual({ allow_direct_sql: false, expected_revision: 4 });
    }
  });

test('a workspace administrator can open Settings directly while Activity stays restricted', async ({
  page,
}) => {
  const { reads } = await setup(page);
  await page.goto('/settings');
  await expect(page.locator('ffk-workspace-query-access').getByRole('checkbox')).toBeVisible();
  expect(reads).toEqual(['workspace-one']);
  await page.goto('/activity');
  await expect(page.locator('ffk-chat-page')).toBeVisible();
});

test('ordinary query permission grants no Settings entry or direct settings route', async ({
  page,
}) => {
  const { reads } = await setup(page, 'viewer');
  await page.goto('/settings');
  await expect(page.locator('ffk-chat-page')).toBeVisible();
  await page.getByRole('button', { name: /Account menu/ }).click();
  await expect(page.getByRole('menuitem', { name: 'Settings', exact: true })).toHaveCount(0);
  expect(reads).toEqual([]);
});
