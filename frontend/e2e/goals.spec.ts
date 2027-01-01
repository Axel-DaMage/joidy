import { test, expect, authGoto, getAuthToken } from './helpers/auth';
import type { Page } from '@playwright/test';

/**
 * Goals write flows (#2294) — create through the slide-down panel, complete
 * from the row quick action and open the goal editor. List/filters/planning/
 * history unit behaviour: src/routes/goals/page.test.ts (#2011 split).
 */

const API_BASE = process.env.PLAYWRIGHT_API_URL ?? 'http://localhost:8000';

/**
 * Create an ACTIVE goal via the real API (same pattern as calendar.spec.ts).
 * Titles must keep an 'E2E' substring so helpers/cleanup.ts teardown
 * deletes them.
 */
async function seedGoal(page: Page, title: string): Promise<number> {
  const res = await page.request.post(`${API_BASE}/goals/`, {
    headers: { Authorization: `Bearer ${await getAuthToken()}` },
    data: {
      title,
      description: 'E2E seeded goal',
      temporality: 'DAILY',
      state: 'ACTIVE',
    },
  });
  if (!res.ok()) throw new Error(`seedGoal failed: ${res.status()} ${await res.text()}`);
  return (await res.json()).id;
}

/**
 * Filter the editor list down to a single title. The list virtualizes past
 * 50 goals (VIRTUALIZE_THRESHOLD in GoalList.svelte), so on seeded dev
 * databases a fresh low-priority goal can sort outside the rendered window —
 * the search query is also the cheapest way to make row assertions
 * deterministic. The 300ms input debounce rides inside the locator retries.
 */
async function filterToGoal(page: Page, title: string): Promise<void> {
  await page.locator('.gf-search input').fill(title);
}

test.describe('Goals — create, complete, open', () => {
  // Normalize restored state before every test:
  //  - `joidy.goals.tab` + `joidy.goals.editorFilter` are device-local prefs —
  //    pinning 'editor'/'ACTIVE' guarantees the toolbar exists and the seeded
  //    goal is in the rendered window even if the page remounts mid-test
  //    (the virtualized list renders whole rows for <50 visible goals).
  //  - `goalsUi.editorSearch` is REMOTE-synced (PUT /user-settings/ui-preferences)
  //    and overlays the local cache on boot — a stale value from a previous
  //    run on a shared dev database would hide the seeded goal and can even
  //    clobber a fill done before hydration settles. Clearing it server-side
  //    makes hydration deterministic.
  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => {
      localStorage.setItem('joidy.goals.tab', '"editor"');
      localStorage.setItem('joidy.goals.editorFilter', '"ACTIVE"');
    });
    const token = await getAuthToken();
    const res = await page.request.get(`${API_BASE}/user-settings/ui-preferences`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (res.ok()) {
      const blob = await res.json();
      const value = blob?.value;
      if (value?.goalsUi?.editorSearch) {
        await page.request.put(`${API_BASE}/user-settings/ui-preferences`, {
          headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
          data: { value: { ...value, goalsUi: { ...value.goalsUi, editorSearch: '' } } },
        });
      }
    }
  });

  test('creates a goal through the new-goal panel', async ({ page }) => {
    const title = `E2E Goal Create ${Date.now()}`;
    await authGoto(page, '/goals');
    await page.locator('.new-goal-cta-inline').click();
    const panel = page.locator('.new-goal-panel');
    await expect(panel).toBeVisible();
    await panel.locator('#new-goal-title').fill(title);
    await panel.locator('.new-goal-actions .btn-primary').click();
    await expect(panel).not.toBeVisible();

    await filterToGoal(page, title);
    const row = page.locator('.grow', { hasText: title });
    await expect(row).toBeVisible();

    // Created through the real API — survives a reload.
    await authGoto(page, '/goals');
    await filterToGoal(page, title);
    await expect(row).toBeVisible();
  });

  test('completes a goal from the row action', async ({ page }) => {
    // Override the ACTIVE pin from beforeEach: a COMPLETED goal drops out of
    // the ACTIVE-filtered list — 'Todos' (null) keeps every state visible.
    // Init scripts run in registration order, so this lands after it.
    await page.addInitScript(() =>
      localStorage.setItem('joidy.goals.editorFilter', 'null')
    );
    const title = `E2E Goal Done ${Date.now()}`;
    const id = await seedGoal(page, title);
    await authGoto(page, '/goals');
    await filterToGoal(page, title);
    const row = page.locator('.grow', { hasText: title });
    await expect(row).toBeVisible();
    // Complete is the only always-visible row action (fail/archive/delete/pin
    // sit inside the hover-gated .grow-secondary). The POST response — not a
    // sleep — is the signal that the mutation landed.
    const completed = page.waitForResponse(
      (r) => r.request().method() === 'POST' && r.url().includes(`/goals/${id}/complete`),
      { timeout: 10_000 }
    );
    await row.locator('.grow-complete').click();
    await completed;
    // The XP celebration path can self-remount/reload the page (chunk
    // self-heal, observed on dev stacks) — a navigation mid-fill throws rather
    // than retries, so the whole re-filter + assertion rides inside toPass.
    await expect(async () => {
      await page.locator('.gf-search input').fill(title);
      await expect(
        page.locator('.grow.completed', { hasText: title })
      ).toBeVisible({ timeout: 2_000 });
    }).toPass({ timeout: 15_000 });

    // Server-side persistence — the row re-derives from this on next load.
    await expect(async () => {
      const res = await page.request.get(`${API_BASE}/goals/${id}`, {
        headers: { Authorization: `Bearer ${await getAuthToken()}` },
      });
      expect(res.ok()).toBeTruthy();
      const goal = await res.json();
      expect(goal.state === 'COMPLETED' || goal.is_completed === true).toBeTruthy();
    }).toPass({ timeout: 10_000 });
  });

  test('clicking a goal row opens the goal editor', async ({ page }) => {
    const title = `E2E Goal Open ${Date.now()}`;
    const id = await seedGoal(page, title);
    await authGoto(page, '/goals');
    await filterToGoal(page, title);
    const row = page.locator('.grow', { hasText: title });
    await expect(row).toBeVisible();
    await row.locator('.grow-main').click();
    await expect(page).toHaveURL(new RegExp(`/goals/${id}$`));
    await expect(page.locator('.goal-detail-page')).toBeVisible();
  });
});
