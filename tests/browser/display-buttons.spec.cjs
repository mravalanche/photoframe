const { test, expect } = require('@playwright/test');

test('display buttons save independently of display configuration', async ({ page }) => {
  await page.goto('/settings/hardware');
  const card = page.getByRole('region', { name: 'Display buttons', exact: true });
  const selector = letter => card.getByRole('combobox', { name: `Button ${letter}`, exact: true });
  const save = card.getByRole('button', { name: 'Save button actions' });
  const defaults = { A: 'next', B: 'previous', C: 'random', D: 'off' };
  const changes = { A: 'off', B: 'random', C: 'previous', D: 'next' };
  await expect(card.getByRole('combobox')).toHaveCount(4);
  for (const [letter, value] of Object.entries(defaults)) {
    await expect(selector(letter)).toHaveValue(value);
  }

  const model = page.getByRole('textbox', { name: 'Display model' });
  await model.fill('Unsaved model');
  for (const [letter, value] of Object.entries(changes)) {
    await selector(letter).selectOption(value);
  }
  await save.focus();
  await page.keyboard.press('Enter');
  await expect(card.getByRole('status')).toContainText('Display buttons saved');
  await expect(save).toBeFocused();
  await expect(model).toHaveValue('Unsaved model');
  await page.reload();
  await expect(model).not.toHaveValue('Unsaved model');
  for (const [letter, value] of Object.entries(changes)) {
    await expect(selector(letter)).toHaveValue(value);
    // Restore the shared demo runtime before the next viewport runs.
    await selector(letter).selectOption(defaults[letter]);
  }
  await save.click();
  await expect(card.getByRole('status')).toContainText('Display buttons saved');
});
