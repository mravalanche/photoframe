const { test, expect } = require('@playwright/test');

test('keep the displayed photo, retain the pause across reload and resume early', async ({ page }) => {
  test.setTimeout(45_000);
  const narrow = page.viewportSize().width < 500;
  await page.addInitScript(theme => localStorage.setItem('photoframe-theme', theme),
    narrow ? 'dark' : 'light');
  await page.goto('/');
  const frame = page.locator('#frame-status');
  const keep = frame.getByRole('button', { name: 'Keep this photo' });
  const resume = frame.getByRole('button', { name: 'Resume rotation' });
  const dialog = page.getByRole('dialog', { name: 'Keep this photo' });
  const submit = dialog.getByRole('button', { name: 'Keep photo', exact: true });
  const duration = dialog.getByLabel('Keep for');
  const headers = { Origin: new URL(page.url()).origin };
  await expect(frame).toBeVisible();
  if (!(await keep.count())) {
    const preview = await page.request.post('/photo/preview', { headers, form: { photo_id: 'coast' } });
    expect(preview.ok()).toBeTruthy();
    const render = await page.request.post('/render/start', { headers });
    expect(render.ok()).toBeTruthy();
    await page.reload();
  }
  await expect(keep).toBeEnabled({ timeout: 18_000 });
  await keep.focus();
  await page.keyboard.press('Enter');
  await expect(dialog).toBeVisible();
  await duration.selectOption('custom');
  const when = dialog.getByLabel('Resume at');
  await when.fill('2000-01-01T12:00');
  await submit.click();
  await expect(dialog.getByRole('alert')).toContainText('in the future');
  await expect(dialog).toContainText('Europe/London');
  const bounds = await dialog.locator('.modal-box').boundingBox();
  expect(bounds.x).toBeGreaterThanOrEqual(0);
  expect(bounds.x + bounds.width).toBeLessThanOrEqual(page.viewportSize().width + 1);
  expect(await dialog.locator('.modal-box').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  await when.fill('2099-01-04T14:30');
  // Replace the live status panel just as a background refresh would.
  await page.evaluate(() => window.htmx.ajax('GET', '/partials/frame-status',
    { target: '#frame-status', swap: 'outerHTML' }));
  await expect(when).toHaveValue('2099-01-04T14:30');
  try {
    await submit.click();
    await expect(dialog).not.toBeVisible();
    await expect(frame).toContainText('Rotation paused');
    await expect(frame).toContainText('04 Jan 2099, 14:30:00 GMT');
    await expect(resume).toBeFocused();
    await page.reload();
    await expect(frame).toContainText('04 Jan 2099, 14:30:00 GMT');
    await resume.click();
    await expect(keep).toBeFocused();
    await keep.click();
    await duration.selectOption('manual');
    await expect(when).toBeHidden();
    await submit.click();
    await expect(frame).toContainText('Until you resume');
    await expect(frame).toContainText('without ending the pause');
    await page.route('**/photo/resume', route => route.fulfill({ status: 409 }), { times: 1 });
    await resume.click();
    await expect(frame.getByRole('alert')).toContainText('Could not resume rotation');
    await expect(frame).toContainText('Until you resume');
    await resume.click();
    await expect(keep).toBeVisible();
    await expect(frame).not.toContainText('Rotation paused');
  } finally {
    if (await resume.isVisible()) await resume.click();
  }
});
