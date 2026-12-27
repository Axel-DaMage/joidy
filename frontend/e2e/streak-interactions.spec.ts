import { test, expect, authGoto } from './helpers/auth';

/**
 * Streak write paths against the real API. List, detail, modal and bulk
 * behaviour: src/routes/streaks/interactions.test.ts (#2011).
 */
test('creates a streak, checks it in and keeps both after a reload', async ({ page }) => {
  const name = `E2E Streak ${Date.now()}`;
  const row = page.locator('.streak-item', { hasText: name });
  const ring = page.locator('.counter-ring');

  await authGoto(page, '/streaks');
  await page.locator('button[aria-label="Crear nueva racha"]').click();
  await page.locator('#streak-modal-name').fill(name);
  await page.locator('.modal-footer button', { hasText: 'Crear Racha' }).click();
  await expect(row).toBeVisible();

  await row.locator('.streak-item-main').click();
  await ring.click();
  await expect(ring).toBeDisabled();

  await authGoto(page, '/streaks');
  await row.locator('.streak-item-main').click();
  await expect(ring).toBeDisabled();
});

test('deletes a streak after confirming', async ({ page }) => {
  const name = `E2E Streak Delete ${Date.now()}`;
  const row = page.locator('.streak-item', { hasText: name });

  await authGoto(page, '/streaks');
  await page.locator('button[aria-label="Crear nueva racha"]').click();
  await page.locator('#streak-modal-name').fill(name);
  await page.locator('.modal-footer button', { hasText: 'Crear Racha' }).click();
  await expect(row).toBeVisible();

  // Row actions keep `pointer-events: none` until the row is hovered.
  await row.locator('.streak-item-main').hover();
  await row.locator('button[aria-label*="Eliminar racha"]').click();
  await page.locator('.delete-modal .btn-danger').click();
  await expect(row).toHaveCount(0);

  await authGoto(page, '/streaks');
  await expect(page.locator('.streak-item').first()).toBeVisible();
  await expect(row).toHaveCount(0);
});
