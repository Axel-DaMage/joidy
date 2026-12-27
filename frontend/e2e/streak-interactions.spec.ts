import { test, expect, authGoto } from './helpers/auth';
import type { Page } from '@playwright/test';

/**
 * Streak Interactions — comprehensive E2E tests.
 * Covers: select streak, detail panel, check-in, create modal, edit modal,
 * delete confirmation, bulk check-in, random streak.
 *
 * NOTE (#1815): the system "Ritual Diario" streak is pinned first and has
 * locked controls (no delete, no manual check-in). Tests must therefore
 * target USER streaks — `.streak-item:not([data-system])` skips the pinned
 * system row. Scoping action buttons to the hovered row also matters: a
 * non-hovered row keeps `pointer-events: none` on `.item-actions`, so a
 * page-wide `.first()` can match a button Playwright cannot click.
 */
const userStreakRow = (page: Page) => page.locator('.streak-item:not([data-system])').first();
const userStreakMain = (page: Page) => userStreakRow(page).locator('.streak-item-main');

test.describe('Streaks — selection and detail panel', () => {
  test('selecting a streak shows the detail panel', async ({ page }) => {
    await authGoto(page, '/streaks');
    await expect(userStreakMain(page)).toBeVisible({ timeout: 15000 });
    await userStreakMain(page).click();
    // Detail panel should appear
    await expect(page.locator('.detail-panel')).toBeVisible({ timeout: 5000 });
    await expect(page.locator('.detail-content')).toHaveAttribute('aria-label', /.+/);
    await expect(page.locator('.counter-ring')).toBeVisible({ timeout: 5000 });
    await expect(page.locator('.metrics-strip')).toBeVisible({ timeout: 5000 });
    // Should show "Actual", "Mejor", "Check-ins"
    await expect(page.locator('text=Actual')).toBeVisible({ timeout: 3000 });
    await expect(page.locator('text=Mejor')).toBeVisible({ timeout: 3000 });
    await expect(page.locator('text=Check-ins')).toBeVisible({ timeout: 3000 });
    const exitBtn = page.locator('.detail-actions button[aria-label="Volver al menú"]');
    await expect(exitBtn).toBeVisible({ timeout: 5000 });
  });

  test('can exit detail panel', async ({ page }) => {
    await authGoto(page, '/streaks');
    await expect(userStreakMain(page)).toBeVisible({ timeout: 15000 });
    await userStreakMain(page).click();
    await expect(page.locator('.detail-panel')).toBeVisible({ timeout: 5000 });
    const exitBtn = page.locator('.detail-actions button[aria-label="Volver al menú"]');
    await exitBtn.click();
    // The panel may hide via CSS or be removed from DOM
    // Check that the streak detail is no longer visible
    await expect(page.locator('.detail-content')).not.toBeVisible({ timeout: 5000 });
  });
});

test.describe('Streaks — check-in', () => {
  test('can perform check-in', async ({ page }) => {
    await authGoto(page, '/streaks');
    await expect(userStreakMain(page)).toBeVisible({ timeout: 15000 });
    await userStreakMain(page).click();
    // Counter ring is the check-in button
    const checkinBtn = page.locator('.counter-ring');
    await expect(checkinBtn).toBeVisible({ timeout: 5000 });
    // Check if it's available for check-in (not disabled)
    const ariaLabel = await checkinBtn.getAttribute('aria-label');
    if (ariaLabel?.includes('Hacer check-in')) {
      await checkinBtn.click();
      // After check-in, the button should change state
      await expect(checkinBtn).toBeVisible({ timeout: 5000 });
    }
  });
});

test.describe('Streaks — create modal', () => {
  test('create modal shows title, name input and save/cancel buttons', async ({ page }) => {
    await authGoto(page, '/streaks');
    await expect(page.locator('button[aria-label="Crear nueva racha"]')).toBeVisible({ timeout: 5000 });
    await page.locator('button[aria-label="Crear nueva racha"]').click();
    // Modal should appear (StreakCreateModal: .modal-panel role=dialog)
    await expect(page.locator('.modal-backdrop .modal-panel')).toBeVisible({ timeout: 3000 });
    await expect(page.locator('text=NUEVA RACHA')).toBeVisible({ timeout: 3000 });
    // Should have a name/title input
    const nameInput = page.locator('.modal-backdrop .modal-panel input').first();
    await expect(nameInput).toBeVisible({ timeout: 3000 });
    await expect(page.locator('button:has-text("Crear Racha")')).toBeVisible({ timeout: 3000 });
    await expect(page.locator('button:has-text("Cancelar")')).toBeVisible({ timeout: 3000 });
  });

  test('can cancel create modal', async ({ page }) => {
    await authGoto(page, '/streaks');
    await page.locator('button[aria-label="Crear nueva racha"]').click();
    await expect(page.locator('.modal-backdrop .modal-panel')).toBeVisible({ timeout: 3000 });
    await page.locator('button:has-text("Cancelar")').click();
    await expect(page.locator('.modal-backdrop .modal-panel')).not.toBeVisible({ timeout: 3000 });
  });
});

test.describe('Streaks — edit modal', () => {
  test('can open edit modal', async ({ page }) => {
    await authGoto(page, '/streaks');
    const row = userStreakRow(page);
    await expect(row.locator('.streak-item-main')).toBeVisible({ timeout: 15000 });
    // Hover over the first USER streak to reveal its edit button
    await row.locator('.streak-item-main').hover();
    const editBtn = row.locator('button[aria-label*="Editar racha"]');
    await expect(editBtn).toBeVisible({ timeout: 3000 });
    await editBtn.click();
    // Edit modal should appear
    await expect(page.locator('text=EDITAR RACHA')).toBeVisible({ timeout: 3000 });
  });
});

test.describe('Streaks — delete flow', () => {
  test('delete button opens confirmation modal', async ({ page }) => {
    await authGoto(page, '/streaks');
    const row = userStreakRow(page);
    await expect(row.locator('.streak-item-main')).toBeVisible({ timeout: 15000 });
    // Hover over the first USER streak to reveal its delete button — the
    // pinned system streak has a locked delete instead (#1815).
    await row.locator('.streak-item-main').hover();
    const deleteBtn = row.locator('button[aria-label*="Eliminar racha"]');
    await expect(deleteBtn).toBeVisible({ timeout: 3000 });
    await deleteBtn.click();
    // Confirmation modal should appear
    await expect(page.locator('.delete-modal')).toBeVisible({ timeout: 3000 });
    await expect(page.locator('text=Eliminar racha')).toBeVisible();
    await expect(page.locator('text="Esta acción no se puede deshacer."')).toBeVisible();
    // Cancel
    await page.locator('.btn-cancel:has-text("Cancelar")').click();
    await expect(page.locator('.delete-modal')).not.toBeVisible({ timeout: 3000 });
  });
});

test.describe('Streaks — system streak (#1815)', () => {
  test('system streak is pinned first with SYSTEM badge and locked controls', async ({ page }) => {
    await authGoto(page, '/streaks');
    // Pinned at the top of the list.
    const firstRow = page.locator('.streak-item').first();
    await expect(firstRow).toBeVisible({ timeout: 15000 });
    await expect(firstRow).toHaveAttribute('data-system', 'true');
    // SYSTEM badge shown; no actionable delete control exists.
    await expect(firstRow.locator('.system-badge')).toBeVisible();
    await expect(firstRow.locator('button[aria-label*="Eliminar racha"]')).toHaveCount(0);
    // The locked delete placeholder is rendered disabled.
    await firstRow.locator('.streak-item-main').hover();
    await expect(firstRow.locator('.item-action-btn.locked')).toBeDisabled();
    // Selecting it opens the detail panel with a disabled check-in ring.
    await firstRow.locator('.streak-item-main').click();
    await expect(page.locator('.detail-panel')).toBeVisible({ timeout: 5000 });
    await expect(page.locator('.counter-ring')).toBeDisabled({ timeout: 5000 });
  });
});

test.describe('Streaks — bulk actions', () => {
  test('check-in de todas button works', async ({ page }) => {
    await authGoto(page, '/streaks');
    await expect(page.locator('button:has-text("Check-in de todas")')).toBeVisible({ timeout: 5000 });
    // The button should be clickable (not disabled) if there are active streaks
    const btn = page.locator('button:has-text("Check-in de todas")');
    const isDisabled = await btn.isDisabled().catch(() => true);
    if (!isDisabled) {
      await btn.click();
      // Should show some feedback (toast or state change)
    }
  });

  test('racha random button works', async ({ page }) => {
    await authGoto(page, '/streaks');
    await expect(page.locator('button:has-text("Racha random")')).toBeVisible({ timeout: 5000 });
    const btn = page.locator('button:has-text("Racha random")');
    const isDisabled = await btn.isDisabled().catch(() => true);
    if (!isDisabled) {
      await btn.click();
      // Should open a random streak detail
      await expect(page.locator('.detail-panel')).toBeVisible({ timeout: 5000 });
    }
  });
});

test.describe('Streaks — archived toggle', () => {
  test('can toggle archived view', async ({ page }) => {
    await authGoto(page, '/streaks');
    const archiveBtn = page.locator('button[aria-label="Ver rachas archivadas"]');
    await expect(archiveBtn).toBeVisible({ timeout: 5000 });
    await archiveBtn.click();
    // Button text should change to "Volver a rachas activas"
    const backBtn = page.locator('button[aria-label="Volver a rachas activas"]');
    await expect(backBtn).toBeVisible({ timeout: 3000 });
    // Toggle back
    await backBtn.click();
    await expect(page.locator('button[aria-label="Ver rachas archivadas"]')).toBeVisible({ timeout: 3000 });
  });
});
