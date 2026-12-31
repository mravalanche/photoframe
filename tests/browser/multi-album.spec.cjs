const { test, expect } = require('@playwright/test');

async function fits(page) {
  const overflow = await page.evaluate(() => {
    const width = document.documentElement.clientWidth;
    return [...document.querySelectorAll('#album-settings, #album-choices, [data-album-choice], [data-shuffle-options] label, [data-album-confirm-button]')]
      .filter(element => element.getClientRects().length)
      .some(element => {
        const rect = element.getBoundingClientRect();
        return rect.left < -1 || rect.right > width + 1 || element.scrollWidth > element.clientWidth + 1;
      }) || document.documentElement.scrollWidth > width + 1;
  });
  expect(overflow).toBe(false);
}

for (const theme of ['light', 'dark']) {
  test(`confirm albums across searches and save shuffle mode in ${theme}`, async ({ page }) => {
    await page.addInitScript(theme => localStorage.setItem('photoframe-theme', theme), theme);
    await page.goto('/');
    const headers = { Origin: new URL(page.url()).origin };
    const picker = page.locator('#album-settings');
    const search = picker.getByRole('searchbox', { name: 'Search albums' });
    const choice = id => picker.locator(`[data-album-id="${id}"] input`);
    const count = picker.locator('[data-album-count]');
    const confirm = picker.locator('[data-album-confirm-button]');
    const schedule = page.locator('#schedule-settings');
    const order = schedule.locator('#frame-photo-order');
    const modes = schedule.locator('[data-shuffle-options]');
    const requests = [];
    page.on('request', request => {
      if (request.url().endsWith('/api/album/select')) requests.push(request.postDataJSON());
    });
    await expect(page.locator('html')).toHaveAttribute('data-theme', `photoframe-${theme}`);
    await picker.locator('summary').click();
    await expect(modes).toHaveCount(0);
    await expect(choice('demo-album')).toBeChecked();
    await choice('demo-album').uncheck();
    await expect(confirm).toBeDisabled();
    await expect(picker).toContainText('Choose at least one album');
    await picker.getByRole('button', { name: 'Cancel', exact: true }).click();
    await expect(choice('demo-album')).toBeFocused();
    await expect(choice('demo-album')).toBeChecked();
    await fits(page);

    const small = await picker.locator('[data-album-id="demo-small"]').getAttribute('data-album-name');
    await search.fill(small.toUpperCase());
    await expect(choice('demo-album')).toBeHidden();
    await choice('demo-small').press('Space');
    await search.fill('no such album');
    await expect(picker.locator('[data-album-no-results]')).toBeVisible();
    await expect(count).toHaveText('2 selected');
    await expect(picker.locator('[data-album-review]')).toContainText(small);
    await search.clear();
    await expect(choice('demo-small')).toBeChecked();
    await expect(choice('demo-long')).toBeVisible();
    await expect(choice('demo-empty')).not.toBeChecked();
    await fits(page);
    expect(requests).toEqual([]);

    const initialWorkflow = await schedule.locator('form').evaluate(form => Object.fromEntries(new FormData(form)));
    try {
      await confirm.click();
      await expect(count).toHaveText(/^2 selected · \d+ unique photos in rotation$/);
      expect(requests).toEqual([{ album_ids: ['demo-album', 'demo-small'] }]);
      await expect(confirm).toBeHidden();
      await expect(choice('demo-small')).toBeChecked();
      await schedule.locator('summary').click();
      await order.selectOption('album');
      await expect(modes).toBeHidden();
      await order.selectOption('shuffle');
      await expect(modes).toBeVisible();
      await expect(modes.getByRole('radio', { name: /Equal per photo/ })).toBeChecked();
      await modes.getByRole('radio', { name: /Equal per album/ }).check();
      await fits(page);
      await schedule.getByRole('button', { name: 'Save settings' }).click();
      await expect(page.locator('#workspace-notices')).toContainText('Frame settings saved');
      await page.reload();
      await schedule.locator('summary').click();
      await expect(order).toHaveValue('shuffle');
      await expect(modes.getByRole('radio', { name: /Equal per album/ })).toBeChecked();
    } finally {
      // The browser projects share the same simulator. Restore its one-album workflow.
      await page.request.post('/workflow', { headers, form: {...initialWorkflow, shuffle_mode: 'photo'} });
      await page.request.post('/album/select', { headers, form: { album_id: 'demo-album' } });
      await page.reload();
      await expect(page.locator('[data-album-picker]')).toHaveAttribute('data-current-album-ids', '["demo-album"]');
    }
  });
}

test('cancel preparation without changing the selected albums', async ({ page }) => {
  const job = { id: 'new-choice', album_ids: ['demo-album', 'demo-long'], phase: 'idle' };
  await page.route('**/api/activity', route => route.fulfill({ json: {
    album: job.phase === 'idle' ? {} : job, render: { phase: 'idle' },
  } }));
  await page.route('**/api/album/select', route => {
    expect(route.request().postDataJSON().album_ids).toEqual(job.album_ids);
    Object.assign(job, {active: true, cancellable: true, phase: 'checking', completed: 3, total: 7});
    return route.fulfill({ status: 202, json: job });
  });
  await page.route('**/api/album/cancel', route => {
    expect(route.request().postDataJSON()).toEqual({ id: job.id });
    Object.assign(job, {active: false, cancellable: false, phase: 'cancelled', message: 'Your albums are unchanged.'});
    return route.fulfill({ status: 202, json: {} });
  });
  await page.goto('/');
  await page.locator('#album-settings > summary').click();
  const extra = page.locator('[data-album-id="demo-long"] input');
  await extra.check();
  await page.getByRole('button', { name: 'Use 2 albums' }).click();
  const activity = page.locator('#activity-dock');
  await expect(activity.locator('progress')).toHaveAttribute('value', '3');
  await expect(activity.locator('progress')).toHaveAttribute('max', '7');
  await activity.getByRole('button', {name: 'Cancel loading'}).click();
  await expect(page.locator('[data-album-announcement]')).toHaveText('Your albums are unchanged.');
  await expect(extra).not.toBeChecked();
  await expect(page.locator('[data-album-id="demo-album"] input')).toBeChecked();
  await expect(page.locator('[data-album-confirmation]')).toBeHidden();
});
