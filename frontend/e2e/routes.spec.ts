import { test, expect, authGoto } from './helpers/auth';

/**
 * Thin render coverage for the route trees that had zero Playwright specs
 * (#2294) — the app shell boots and each page's root container mounts.
 * Behavioural coverage stays in the src/routes page.test.ts files per the #2011
 * thin-E2E policy; notes/goals/settings write flows have their own specs.
 */
const ROUTES = [
  { path: '/today', root: '.today-page' },
  { path: '/focus', root: '.focus-page' },
  { path: '/timers', root: '.time-hub' },
  { path: '/skills', root: '.skills-page' },
  { path: '/contactos', root: '.contacts-page' },
  { path: '/gmail', root: '.gmail-page' },
  { path: '/ai', root: '.ai-page' },
  { path: '/spotify', root: '.spotify-page' },
  { path: '/strava', root: '.strava-page' },
  { path: '/offline', root: '.offline-page' },
  { path: '/settings', root: '.settings-view' },
  { path: '/goals/review', root: '.review-page' },
];

for (const r of ROUTES) {
  test(`${r.path} renders its page root`, async ({ page }) => {
    await authGoto(page, r.path);
    await expect(page.locator(r.root)).toBeVisible({ timeout: 15_000 });
  });
}

test.describe('Shared notes (public route)', () => {
  test('/shared/<bad-token> renders the error state', async ({ page }) => {
    // The shared-note route renders outside the app shell (the layout skips
    // header/sidebar/main.app-main for /shared/*), so authGoto's shell wait
    // can never resolve here — the route is public; a plain goto is correct.
    await page.goto('/shared/e2e-invalid-token');
    await expect(page.locator('.shared-state.error')).toBeVisible({ timeout: 15_000 });
  });
});
