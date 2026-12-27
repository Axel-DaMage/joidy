import { test, expect, authGoto, dismissConflictModal } from './helpers/auth';

/**
 * Smoke tests — verify the app shell loads correctly.
 * If these fail, all other E2E tests will also fail.
 */
test.describe('Smoke — app shell', () => {
  test('homepage renders with title, logo, XP counter and nav', async ({ page }) => {
    await authGoto(page, '/');
    // App shell elements
    await expect(page.locator('header.app-header')).toBeVisible();
    await expect(page.locator('nav.app-sidebar')).toBeVisible();
    await expect(page.locator('main.app-main')).toBeVisible();
    await expect(page.locator('.logo')).toContainText(/joidy/i);
    const xp = page.locator('header.app-header').locator('text=/\\d+.*xp/i');
    await expect(xp).toBeVisible({ timeout: 5000 });
    const nav = page.locator('nav.app-sidebar');
    // /graph and /skills are dev-status items — visible because the auth
    // helper enables Dev Mode (joidy-dev-mode localStorage key).
    const expectedHrefs = [
      '/', '/notes', '/graph', '/skills', '/ai',
      '/streaks', '/goals', '/analytics', '/gmail', '/calendar', '/timers',
    ];
    for (const href of expectedHrefs) {
      const link = nav.locator(`a[href="${href}"]`);
      await expect(link).toBeVisible();
    }
  });

  test('no unexpected console errors on initial load', async ({ page }) => {
    const errors: string[] = [];
    page.on('console', msg => {
      if (msg.type() === 'error') errors.push(msg.text());
    });
    await authGoto(page, '/');
    // Filter expected errors (API may be down, network issues)
    const unexpected = errors.filter(
      e => !e.includes('net::ERR') &&
           !e.includes('Failed to fetch') &&
           !e.includes('VAPID') &&
           !e.includes('503'),
    );
    expect(unexpected).toEqual([]);
  });

  test('settings button opens settings modal', async ({ page }) => {
    await authGoto(page, '/');
    // Re-check for a late-mounting conflict modal — the isVisible timeout
    // inside dismissConflictModal is itself the settle wait.
    await dismissConflictModal(page);
    // Settings button aria-label is i18n-translated, use custom event instead
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('joidy:open-settings')));
    // Check for either a modal overlay or a settings panel
    const modal = page.locator('.modal-overlay, .backdrop, .settings-panel, [class*="settings"]');
    await expect(modal.first()).toBeVisible({ timeout: 5000 });
  });
});

test.describe('Smoke — shell wiring', () => {
  test('status bar enters focus mode and Escape asks before abandoning', async ({ page }) => {
    await authGoto(page, '/');
    await page.locator('.mini-focus-btn').click();
    await expect(page.locator('.focus-overlay')).toBeVisible();
    await page.keyboard.press('Escape');
    await page
      .locator('.abandon-card')
      .getByRole('button', { name: /abandonar sesión/i })
      .click();
    await expect(page.locator('.focus-overlay')).not.toBeVisible();
  });
});

test.describe('Smoke — write paths', () => {
  test('a new note autosaves and survives a reload', async ({ page }) => {
    const title = `E2E Note ${Date.now()}`;
    const row = page.getByRole('treeitem', { name: title });
    await authGoto(page, '/notes');
    await page.locator('button[aria-label="Crear nota"]').first().click();
    await page.locator('.title-input').fill(title);
    await expect(row).toBeVisible({ timeout: 10_000 });

    await authGoto(page, '/notes');
    await row.click();
    await expect(page.locator('.title-input')).toHaveValue(title);
  });
});

test.describe('Smoke — navigation between pages', () => {
  // Representative routes only: calendar, graph and analytics have their own
  // specs, and page behaviour lives in src/routes/**/page.test.ts (#2011).
  const pages = [
    { path: '/notes', title: 'Notes' },
    { path: '/skills', title: 'Skills' },
    { path: '/ai', title: 'AI' },
    { path: '/streaks', title: 'Streaks' },
    { path: '/goals', title: 'Goals' },
    { path: '/gmail', title: 'Gmail' },
    { path: '/timers', title: 'Timers' },
  ];

  for (const p of pages) {
    test(`can navigate to ${p.title} (${p.path})`, async ({ page }) => {
      await authGoto(page, '/');
      const navLink = page.locator(`nav.app-sidebar a[href="${p.path}"]`);
      await navLink.click();
      // No networkidle: the app keeps a WebSocket open, so it would burn its
      // full timeout — the retrying toHaveURL below expresses the wait.
      await dismissConflictModal(page);
      await expect(page).toHaveURL(new RegExp(`${p.path}$`));
      // Main content should be visible
      await expect(page.locator('main.app-main')).toBeVisible();
    });
  }
});
