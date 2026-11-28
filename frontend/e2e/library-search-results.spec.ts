// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import { expect, test } from '@playwright/test';
import { mockService } from './fixtures';

test('Library search keeps results on temporary failure and clears them on denied access', async ({ page }) => {
  await mockService(page);
  await page.goto('/library');
  const search = page.getByRole('searchbox', { name: 'Search your knowledge' });
  async function submit(question: string) {
    await search.fill(question);
    await search.press('Enter');
  }
  const snippet = page.getByText('The service owner maintains the documented review and supporting evidence.', { exact: true });
  const file = page.getByRole('button', { name: 'Service operating policy.pdf', exact: true });
  const citation = page.getByRole('button', { name: 'Service operating policy.pdf, p. 3', exact: true });
  await submit('Service ownership');
  await expect(snippet).toBeVisible();
  await expect(citation).toBeVisible();

  const endpoint = '**/bff/api/v1/tenants/*/search';
  await page.route(endpoint, route => route.fulfill({
    status: 503, json: { detail: 'Search is temporarily unavailable' },
  }), { times: 1 });
  await submit('Service review');
  await expect(page.getByRole('alert')).toContainText('Search is temporarily unavailable');
  await expect(snippet).toBeVisible();
  await expect(file).toBeVisible();

  await page.route(endpoint, route => route.fulfill({
    status: 403, json: { detail: 'Search access denied', code: 'ACCESS_DENIED' },
  }), { times: 1 });
  await submit('Service review');
  await expect(page.getByRole('alert')).toContainText('Search access denied');
  await expect(snippet).toHaveCount(0);
  await expect(file).toHaveCount(0);
  await expect(citation).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'No matches found' })).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'Library search' })).toBeVisible();

  await submit('Search again');
  await expect(page.getByRole('heading', { name: 'Results for “Search again”' })).toBeVisible();
  await expect(snippet).toBeVisible();
});
