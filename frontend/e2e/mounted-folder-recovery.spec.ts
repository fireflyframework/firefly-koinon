// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import { expect, test } from '@playwright/test';

test('recovers the same committed verification and approves the folder while paused', async ({
  page,
  context,
  baseURL,
}) => {
  const mapping = process.env['KOINON_TEST_FOLDER_ID'];
  test.skip(!mapping, 'Started by the mounted PostgreSQL and MinIO browser fixture');
  test.setTimeout(90_000);
  const start = '/content-sources/mappings/' + mapping + '/upgrade-operations';
  const startRequests: string[] = [];
  page.on('request', (request) => {
    if (request.method() === 'POST' && request.url().endsWith(start)) {
      startRequests.push(request.postDataJSON().operation_id);
    }
  });
  const button = (name: string) => page.getByRole('button', { name, exact: true });
  await context.addCookies([{ name: 'PYFLY_SESSION', value: 'browser-a', url: baseURL! }]);
  const capability = page.waitForResponse((res) =>
    new URL(res.url()).pathname.endsWith('/v1/tenants/tenant/content-sources/capabilities'),
  );
  page.setDefaultTimeout(10_000);
  await page.goto('/library/synchronization');
  const available = await capability;
  expect(available.status()).toBe(200);
  expect(await available.json()).toMatchObject({ synchronization_available: true });
  await button('View synchronization').click();
  await button('Review file processing').click();
  await expect(page.getByRole('checkbox', { name: '.xlsx · Tables', exact: true })).toBeChecked();
  for (const name of ['Continue', 'Continue', 'Review synchronization']) await button(name).click();

  // Lose the response in Chromium only after the mounted endpoint has accepted the request.
  const cdp = await context.newCDPSession(page);
  await cdp.send('Fetch.enable', {
    patterns: [{ urlPattern: '*' + start, requestStage: 'Response' }],
  });
  const responseLost = new Promise<number>((resolve, reject) => {
    cdp.once('Fetch.requestPaused', async (event) => {
      try {
        await cdp.send('Fetch.failRequest', {
          requestId: event.requestId,
          errorReason: 'ConnectionReset',
        });
        resolve(event.responseStatusCode ?? 0);
      } catch (error) {
        reject(error);
      }
    });
  });
  const first = page.waitForRequest((req) => req.method() === 'POST' && req.url().endsWith(start));
  await button('Verify existing imports').click();
  const original = (await first).postDataJSON();
  expect(await responseLost).toBe(202);
  await cdp.detach();
  await expect(
    page.getByText('Verification start is unconfirmed. Retry the same request to continue.'),
  ).toBeVisible();
  await page.reload();
  const replay = page.waitForResponse(
    (res) => res.request().method() === 'POST' && res.url().endsWith(start),
  );
  await button('Retry verification request').click();
  const recovered = await replay;
  expect(recovered.status()).toBe(202);
  expect(recovered.request().postDataJSON()).toEqual(original);
  const operation = start + '/' + (await recovered.json()).operation_id;

  await expect(async () => {
    const response = page.waitForResponse(
      (res) => res.request().method() === 'GET' && res.url().endsWith(operation),
    );
    await button('Check verification').click();
    const status = await response;
    expect(status.status()).toBe(200);
    expect(await status.json()).toMatchObject({
      state: 'ready',
      sealed: true,
      verified: 1,
      total: 1,
    });
  }).toPass({ timeout: 30_000 });
  const refreshed = page.waitForResponse(
    (res) => res.request().method() === 'GET' && res.url().endsWith(operation),
  );
  await page.reload();
  expect((await refreshed).status()).toBe(200);
  const progress = page.getByRole('progressbar', { name: /Imports verified/ });
  await expect(progress).toHaveAttribute('value', '1');
  await expect(progress).toHaveAttribute('max', '1');
  expect(startRequests).toEqual([original.operation_id, original.operation_id]);
  await page.getByText('Verification by file', { exact: true }).click();
  const listed = page.waitForResponse((res) =>
    new URL(res.url()).pathname.endsWith(operation + '/items'),
  );
  await button('Show file status').click();
  const items = await (await listed).json();
  expect(items.items).toEqual([{ state: 'verified', object_id: expect.any(String) }]);
  await expect(
    page.getByText('File reference: ' + items.items[0].object_id, { exact: true }),
  ).toBeVisible();
  const reviewed = page.waitForResponse((res) => res.url().endsWith(operation + '/review'));
  await button('Review prepared selection').click();
  expect((await reviewed).status()).toBe(201);
  const applied = page.waitForResponse((res) => res.url().endsWith(operation + '/apply'));
  await button('Apply changes and keep paused').click();
  expect((await applied).status()).toBe(200);
  await expect(button('Resume synchronization')).toBeEnabled();
  await expect(
    page.getByText('Processing updated. Resume the synchronization when you are ready.', {
      exact: true,
    }),
  ).toBeVisible();
});
