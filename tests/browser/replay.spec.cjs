const {test, expect} = require('@playwright/test');

async function contained(page) {
  expect(await page.evaluate(() => {
    const width = document.documentElement.clientWidth;
    return document.documentElement.scrollWidth <= width + 1 &&
      [...document.querySelectorAll('#photo-workspace :is(button,select,a)')].every(el => {
        const rect = el.getBoundingClientRect();
        return rect.left >= -1 && rect.right <= width + 1;
      });
  })).toBe(true);
}

for (const theme of ['light', 'dark']) {
  test(`filtered gallery, undo and replay in ${theme}`, async ({page}) => {
    test.setTimeout(60_000);
    await page.addInitScript(value => localStorage.setItem('photoframe-theme', value), theme);
    await page.goto('/');
    const headers = {Origin: new URL(page.url()).origin};
    const select = async ids => {
      const response = await page.request.post('/api/album/select', {headers, data:{album_ids:ids}});
      expect(response.status()).toBe(202);
      await expect.poll(async () => (await (await page.request.get('/api/activity')).json()).album.phase,
        {timeout: 12_000}).toBe('complete');
    };
    const idle = async () => {
      await expect.poll(async () => (await (await page.request.get('/api/activity')).json()).render.active,
        {timeout: 18_000}).toBe(false);
      await page.request.post('/render/reset', {headers});
    };
    await idle();
    await select(['demo-album','demo-trip','demo-empty']);
    try {
      await page.goto('/photos');
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'photoframe-' + theme);
      await expect(page.locator('[data-gallery-photo]')).toHaveCount(36);
      await expect(page.getByText('September 2026', {exact:true})).toBeVisible();
      await contained(page);
      const filter = page.getByLabel('Filter by album');
      await filter.selectOption('demo-empty');
      await page.getByRole('button',{name:'Filter',exact:true}).click();
      await expect(page.getByText('No photos in this album')).toBeVisible();
      await filter.selectOption('demo-trip');
      await page.getByRole('button',{name:'Filter',exact:true}).click();
      await page.getByRole('link',{name:'Next page'}).click();
      await expect(page.getByText('October 2026', {exact:true})).toBeVisible();
      await expect(page.getByText('Unknown date', {exact:true})).toBeVisible();
      await expect(page.locator('[data-gallery-photo]')).toHaveCount(4);
      await contained(page);
      const tile = page.locator('[data-gallery-photo="new"] button');
      await tile.click();
      const dialog = page.locator('#photo-editor-dialog');
      await dialog.locator('#selected-fit').selectOption('fit');
      await dialog.getByRole('button', {name:'Save framing'}).click();
      await expect(page.locator('[data-gallery-photo="new"] [data-gallery-fit]')).toHaveText('Whole');
      await dialog.getByRole('button', {name:'Hide from this frame'}).click();
      await expect(tile).toHaveCount(0);
      await page.getByRole('button', {name:'Undo',exact:true}).click();
      await expect(tile).toBeVisible();
      await expect(filter).toHaveValue('demo-trip');
      await expect(page.getByText(/Page 2 of 2/)).toBeVisible();
      await tile.click();
      await dialog.getByRole('button',{name:'Show now'}).click();
      await expect(page.locator('#render-status')).toBeVisible();
      await idle();
      await page.goto('/');
      await page.getByRole('link', {name:'Recently displayed'}).click();
      const latest = page.locator('[data-display-event]').first();
      await expect(latest).toContainText('Undated.jpg');
      await expect.poll(() => latest.locator('img').evaluate(img=>img.naturalWidth)).toBeGreaterThan(0);
      await contained(page);
      const event = await latest.getAttribute('data-display-event');
      await latest.getByRole('button',{name:/Show again/}).click();
      await expect(page.locator('#workspace-notices')).toContainText('Showing this photo again');
      await expect(latest).not.toHaveAttribute('data-display-event', event, {timeout: 18_000});
      await expect(latest).toContainText('Undated.jpg');
      await expect(latest.getByRole('button')).toBeEnabled();
    } finally {
      await idle();
      await page.request.post('/photo/unhide', {headers, form:{photo_id:'new'}});
      await select(['demo-album']);
    }
  });
}
