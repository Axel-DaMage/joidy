import { test, expect, authGoto, getAuthToken } from './helpers/auth';
import type { Page } from '@playwright/test';

/**
 * Calendar drag & drop with a real `DataTransfer`, which jsdom lacks (#2011).
 * Views, day panel, tray and AI-disabled states: src/routes/calendar/page.test.ts.
 *
 * The Google read endpoints are stubbed as linked-but-empty; tasks go through
 * the real `/calendar/tasks` API.
 */

const API_BASE = process.env.PLAYWRIGHT_API_URL ?? 'http://localhost:8000';

/** Stub the Google calendar endpoints as "linked, nothing cached". */
async function stubGoogleConnected(page: Page): Promise<void> {
  await page.route('**/integrations/google/calendar/status', (route) =>
    route.fulfill({
      json: {
        connected: true,
        calendars: 0,
        cached_events: 0,
        last_synced_at: new Date().toISOString(),
      },
    })
  );
  await page.route('**/integrations/google/calendar/events**', (route) =>
    route.fulfill({ json: [] })
  );
  await page.route('**/integrations/google/calendar/sync', (route) =>
    route.fulfill({ json: { synced_at: new Date().toISOString(), calendars: [] } })
  );
}

function localDayKey(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** Create a calendar task via the real API (faster + no UI coupling). */
async function seedTask(
  page: Page,
  title: string,
  date: string | null
): Promise<number> {
  const res = await page.request.post(`${API_BASE}/calendar/tasks`, {
    headers: { Authorization: `Bearer ${await getAuthToken()}` },
    data: { title, date },
  });
  if (!res.ok()) throw new Error(`seedTask failed: ${res.status()} ${await res.text()}`);
  return (await res.json()).id;
}

test.describe('Calendar — drag & drop', () => {
  test.beforeEach(async ({ page }) => {
    await stubGoogleConnected(page);
    await page.addInitScript(() => localStorage.setItem('joidy-calendar-view', 'month'));
  });

  test('dragging a task chip to another day reschedules it', async ({ page }) => {
    const title = `E2E Cal Drag ${Date.now()}`;
    // Seed on a future day no other test touches — the month cell only
    // renders the first 2 items, so a busy day could hide the chip.
    const src = new Date();
    src.setDate(src.getDate() + 5);
    await seedTask(page, title, localDayKey(src));
    await authGoto(page, '/calendar');

    const srcCell = page.locator('.day-cell', {
      has: page.locator('.chip', { hasText: title }),
    });
    const chip = srcCell.locator('.chip', { hasText: title });
    await expect(srcCell).toHaveCount(1);
    await expect(chip).toBeVisible();
    // Drop on an empty in-month day cell (no chips of any kind). Pin the
    // element handle now — after the drop the cell holds the chip, so a
    // hasNot-filtered locator would re-resolve to a different cell.
    const target = page
      .locator('.day-cell:not(.out):not(.today)')
      .filter({ hasNot: page.locator('.chip') })
      .first();
    await expect(target).toBeVisible();
    const targetEl = await target.elementHandle();
    if (!targetEl) throw new Error('target cell handle missing');

    // HTML5 DnD: dispatch real drag events with a DataTransfer. `dragend`
    // is skipped — the chip element re-renders at its new cell on drop, and
    // the drop handler already clears the drag state.
    const dataTransfer = await page.evaluateHandle(() => new DataTransfer());
    await chip.dispatchEvent('dragstart', { dataTransfer });
    await targetEl.dispatchEvent('drop', { dataTransfer });

    // The chip now lives in the target cell — and only there.
    await targetEl.waitForSelector(`.chip:has-text("${title}")`, { timeout: 5000 });
    await expect(
      page.locator('.day-cell', { has: page.locator('.chip', { hasText: title }) })
    ).toHaveCount(1);
  });

  test('dragging an unscheduled task from the tray to a day schedules it', async ({
    page,
  }) => {
    const title = `E2E Cal TrayDrag ${Date.now()}`;
    await seedTask(page, title, null);
    await authGoto(page, '/calendar');

    const trayTask = page.locator('.unscheduled-tray .tray-task', { hasText: title });
    await expect(trayTask).toBeVisible();

    const dataTransfer = await page.evaluateHandle(() => new DataTransfer());
    await trayTask.dispatchEvent('dragstart', { dataTransfer });
    await page.locator('.day-cell.today').dispatchEvent('drop', { dataTransfer });

    // Left the tray and now shows in today's day-detail (the month cell only
    // renders the first 2 items, so assert via the day panel). Today is
    // pre-selected on entry, so the detail panel is already open — clicking
    // the selected day would toggle it closed.
    await expect(trayTask).toHaveCount(0);
    await expect(
      page.locator('.day-detail .event-item .event-summary', { hasText: title })
    ).toBeVisible();
  });
});
