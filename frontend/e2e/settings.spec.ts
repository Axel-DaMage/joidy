import { test, expect, authGoto, getAuthToken } from './helpers/auth';

/**
 * Settings surface (#2294) — section-rail navigation plus a real save
 * round-trip: a config value written through the footer save button must be
 * returned by GET /config on the next load. Panel internals live in
 * src/routes/settings/page.test.ts and lib/components/Settings*.test.ts
 * (#2011 split).
 */

const API_BASE = process.env.PLAYWRIGHT_API_URL ?? 'http://localhost:8000';

/** The Vault section's daily-note date-format select — an enum, non-secret
 *  config value that GET /config echoes back (safe round-trip target: no
 *  restart notice, no vault writes, just an .env value). */
const DATE_FORMAT_SELECT = 'select[aria-labelledby="sv-daily-date-format-label"]';

test.describe('Settings', () => {
  test('the section rail switches panels and syncs the URL hash', async ({ page }) => {
    await authGoto(page, '/settings');
    await expect(page.locator('.settings-view')).toBeVisible();
    await page.locator('.settings-nav .settings-nav-item', { hasText: 'Avanzado' }).click();
    await expect(page).toHaveURL(/\/settings#advanced$/);
    await expect(page.locator('#settings-advanced')).toBeVisible();
  });

  test('a saved config value survives a reload', async ({ page }) => {
    await authGoto(page, '/settings#vault');
    const select = page.locator(DATE_FORMAT_SELECT);
    await expect(select).toBeVisible();
    const original = await select.inputValue();
    const marker = original === 'YYYY-MM-DD' ? 'DD-MM-YYYY' : 'YYYY-MM-DD';
    try {
      await select.selectOption(marker);
      await page.locator('.save-config-btn').click();
      // The footer button flashes its `saved` state once POST /config lands.
      await expect(page.locator('.save-config-btn')).toHaveClass(/saved/);

      await authGoto(page, '/settings#vault');
      await expect(select).toHaveValue(marker);
    } finally {
      // Restore the previous value — don't leak the marker into a shared dev
      // database.
      await page.request.post(`${API_BASE}/config`, {
        headers: {
          Authorization: `Bearer ${await getAuthToken()}`,
          'Content-Type': 'application/json',
        },
        data: { daily_notes_date_format: original },
      });
    }
  });
});
