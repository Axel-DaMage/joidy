import { test, expect, authGoto, getAuthToken } from './helpers/auth';

/**
 * Settings surface (#2294) — section-rail navigation plus a real save
 * round-trip: a config value written through the footer save button must be
 * returned by GET /config on the next load. Panel internals live in
 * src/routes/settings/page.test.ts and lib/components/Settings*.test.ts
 * (#2011 split).
 */

const API_BASE = process.env.PLAYWRIGHT_API_URL ?? 'http://localhost:8000';

/** The Advanced section's public_url input — plain-text, non-secret config
 *  value that GET /config echoes back (safe round-trip target). */
const PUBLIC_URL_INPUT = 'input[aria-labelledby="sa-public-url-label"]';

test.describe('Settings', () => {
  test('the section rail switches panels and syncs the URL hash', async ({ page }) => {
    await authGoto(page, '/settings');
    await expect(page.locator('.settings-view')).toBeVisible();
    await page.locator('.settings-nav .settings-nav-item', { hasText: 'Avanzado' }).click();
    await expect(page).toHaveURL(/\/settings#advanced$/);
    await expect(page.locator(PUBLIC_URL_INPUT)).toBeVisible();
  });

  test('a saved config value survives a reload', async ({ page }) => {
    const marker = `https://e2e.example.test/${Date.now()}`;
    await authGoto(page, '/settings#advanced');
    const input = page.locator(PUBLIC_URL_INPUT);
    await expect(input).toBeVisible();
    const original = await input.inputValue();
    try {
      await input.fill(marker);
      await page.locator('.save-config-btn').click();
      // The footer button flashes its `saved` state once POST /config lands.
      await expect(page.locator('.save-config-btn')).toHaveClass(/saved/);

      await authGoto(page, '/settings#advanced');
      await expect(input).toHaveValue(marker);
    } finally {
      // Restore the previous value — don't leak the marker into a shared dev
      // database (the API accepts empty to clear).
      await page.request.post(`${API_BASE}/config`, {
        headers: {
          Authorization: `Bearer ${await getAuthToken()}`,
          'Content-Type': 'application/json',
        },
        data: { public_url: original },
      });
    }
  });
});
