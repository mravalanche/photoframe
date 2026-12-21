const { test, expect } = require('@playwright/test');

test.use({
  launchOptions: {
    args: ['--enable-unsafe-swiftshader'],
    executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
  },
});

async function showCoast(page) {
  const headers = { Origin: new URL(page.url()).origin };
  const current = page.locator('#frame-status');
  if ((await current.innerText()).includes('Northumberland coast.jpg')) return;

  const preview = await page.request.post('/photo/preview', { headers, form: { photo_id: 'coast' } });
  expect(preview.ok()).toBeTruthy();
  const render = await page.request.post('/render/start', { headers });
  expect(render.ok()).toBeTruthy();
  await expect.poll(async () => {
    const response = await page.request.get('/partials/frame-status');
    return (await response.text()).includes('Northumberland coast.jpg</strong>');
  }, { timeout: 15_000 }).toBeTruthy();
  await page.reload();
  await expect(current).toContainText('Northumberland coast.jpg');
}

test('photo details keep location local until the in-app map is requested', async ({ page }) => {
  test.setTimeout(55_000);
  const mapRequests = [];
  let allowMap = false;
  await page.route('https://tiles.openfreemap.org/**', async route => {
    mapRequests.push({ url: route.request().url(), headers: route.request().headers() });
    if (!allowMap) return route.abort();
    return route.fulfill({
      json: {
        version: 8,
        sources: {},
        layers: [{ id: 'basemap', type: 'background', paint: { 'background-color': '#dadbd3' } }],
      },
      headers: { 'Access-Control-Allow-Origin': '*' },
    });
  });
  await page.addInitScript(theme => localStorage.setItem('photoframe-theme', theme),
    page.viewportSize().width < 500 ? 'dark' : 'light');
  await page.goto('/');
  const frame = page.locator('#frame-status');
  await expect(frame).toBeVisible();
  await showCoast(page);
  const trigger = frame.getByRole('button', { name: 'Photo details' });
  const dialog = page.getByRole('dialog', { name: 'Photo details' });
  const settings = page.locator('#photo-information-settings');
  await expect(frame).toContainText('1 Aug 2026');
  await expect(trigger).toBeVisible();
  expect((await trigger.boundingBox()).height).toBeGreaterThanOrEqual(44);
  try {
    await trigger.focus();
    await page.keyboard.press('Enter');
    await expect(dialog).toContainText('Demo camera');
    await expect(dialog).not.toContainText('Bamburgh');
    await expect(dialog.getByRole('button', { name: 'Load map' })).toHaveCount(0);
    await page.keyboard.press('Escape');
    await expect(trigger).toBeFocused();

    await settings.locator('summary').click();
    await settings.getByRole('checkbox', { name: 'Show photo location' }).check();
    await settings.getByRole('button', { name: 'Save photo information' }).click();
    await expect(frame).toContainText('Bamburgh');
    await expect(frame).not.toContainText('55.6085');
    await trigger.click();
    await expect(dialog).toContainText('55.608500, -1.709900');
    expect(mapRequests).toHaveLength(0);
    await dialog.getByRole('button', { name: 'Load map' }).click();
    await expect(dialog).toContainText('The map is unavailable.');
    await expect(dialog).toContainText('55.608500, -1.709900');
    allowMap = true;
    await dialog.getByRole('button', { name: 'Retry map' }).click();
    await expect(dialog).toContainText('Map loaded.');
    await expect(dialog.locator('[data-photo-map] canvas')).toBeVisible();
    await expect(dialog.locator('.maplibregl-marker')).toBeVisible();
    await expect(dialog.getByRole('link', { name: 'OpenStreetMap contributors' })).toBeVisible();
    expect(mapRequests.length).toBeGreaterThanOrEqual(2);
    for (const { url, headers } of mapRequests) {
      expect(new URL(url).hostname).toBe('tiles.openfreemap.org');
      expect(url).not.toMatch(/55\.6085|1\.7099|coast|revision/);
      expect(headers.referer).toBeUndefined();
    }
    const { x, y, width, height } = await dialog.locator('.modal-box').boundingBox();
    expect(x).toBeGreaterThanOrEqual(0);
    expect(y).toBeGreaterThanOrEqual(0);
    expect(x + width).toBeLessThanOrEqual(page.viewportSize().width + 1);
    expect(y + height).toBeLessThanOrEqual(page.viewportSize().height + 1);

    const rotatesDuringDialog = page.viewportSize().width >= 1000;
    if (rotatesDuringDialog) {
      const other = await page.context().newPage();
      try {
        await other.goto('/');
        await other.getByRole('button', { name: 'Next photo', exact: true }).click();
        const shownPhoto = other.locator('#frame-status .frame-meta strong').first();
        await expect(shownPhoto).toHaveText('Forest path.jpg', { timeout: 15_000 });
      } finally {
        await other.close();
      }
      await page.evaluate(() => window.htmx.ajax('GET', '/partials/frame-status', {
        target: '#frame-status', swap: 'outerHTML',
      }));
      await expect(frame.locator('.frame-meta strong').first()).toHaveText('Forest path.jpg');
      await expect(dialog).toContainText('Northumberland coast.jpg');
      await expect(dialog.locator('.maplibregl-marker')).toBeVisible();
    }

    // Change the local preference in a second client and force a real Frame poll.
    const response = await page.request.post('/photo/information', {
      headers: { Origin: new URL(page.url()).origin }, form: {},
    });
    expect(response.ok()).toBeTruthy();
    await page.evaluate(() => window.htmx.ajax('GET', '/partials/frame-status', {
      target: '#frame-status', swap: 'outerHTML',
    }));
    await expect(dialog).toBeHidden();
    await expect(rotatesDuringDialog ? frame : trigger).toBeFocused();
    await expect(frame).not.toContainText('Bamburgh');
    await expect(page.locator('body')).not.toContainText('55.608500');
  } finally {
    await page.request.post('/photo/information', {
      headers: { Origin: new URL(page.url()).origin }, form: {},
    });
  }
});
