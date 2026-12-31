import { test, expect, authGoto, getAuthToken } from './helpers/auth';
import type { Page } from '@playwright/test';

/**
 * Notes core loop — tree search, open-in-editor, rename and delete through
 * the tree context menu (#2294). Create + autosave + reload is in
 * smoke.spec.ts; collab editing in collab-editing.spec.ts; tree/folder/
 * snapshot unit behaviour in src/routes/notes/page.test.ts (#2011 split).
 */

const API_BASE = process.env.PLAYWRIGHT_API_URL ?? 'http://localhost:8000';

/**
 * Create a note via the real API — faster than driving the editor UI and
 * independent of page state (same pattern as calendar.spec.ts). Titles must
 * keep an 'E2E' substring so helpers/cleanup.ts teardown deletes them.
 */
async function seedNote(page: Page, title: string, content = ''): Promise<number> {
  const res = await page.request.post(`${API_BASE}/notes/`, {
    headers: { Authorization: `Bearer ${await getAuthToken()}` },
    data: { title, content, tags: ['e2e-spec'] },
  });
  if (!res.ok()) throw new Error(`seedNote failed: ${res.status()} ${await res.text()}`);
  return (await res.json()).id;
}

/** Clear the tree search — a stale query restored from userSettings on a dev
 *  database would hide the rows these tests assert on. */
async function clearSearch(page: Page): Promise<void> {
  const search = page.locator('.list-toolbar .search-input');
  await expect(search).toBeVisible();
  await search.fill('');
}

test.describe('Notes — tree and editor', () => {
  test('search filters the note tree', async ({ page }) => {
    // 'Track Aws E2E' is seeded by the global setup (helpers/seed.ts).
    const seeded = page.getByRole('treeitem', { name: 'Track Aws E2E' });
    await authGoto(page, '/notes');
    const search = page.locator('.list-toolbar .search-input');
    await search.fill('Track Aws');
    await expect(seeded).toBeVisible();
    await search.fill('zzz-no-e2e-match');
    await expect(seeded).toHaveCount(0);
    await search.fill('');
    await expect(seeded).toBeVisible();
  });

  test('clicking a tree row opens the note in the editor', async ({ page }) => {
    await authGoto(page, '/notes');
    await clearSearch(page);
    // Seeded by global setup — 'E2E Seed Journal Note'.
    await page.getByRole('treeitem', { name: 'E2E Seed Journal Note' }).click();
    await expect(page.locator('.title-input')).toHaveValue('E2E Seed Journal Note');
    // Selection deep-links as ?id= so F5 restores the open editor.
    await expect(page).toHaveURL(/[?&]id=\d+/);
  });
});

test.describe('Notes — mutations', () => {
  test('renaming via the title input persists server-side', async ({ page }) => {
    const title = `E2E Rename ${Date.now()}`;
    const renamed = `E2E Renamed ${Date.now()}`;
    const id = await seedNote(page, title);
    await authGoto(page, '/notes');
    await clearSearch(page);
    await page.getByRole('treeitem', { name: title }).click();
    const titleInput = page.locator('.title-input');
    await expect(titleInput).toHaveValue(title);

    await titleInput.fill(renamed);
    // Title edits ride the same debounced autosave as content (~2s) — poll
    // the API for the persisted value instead of sleeping. NOTE: the tree
    // row shows the vault filename (source_path), which a title edit does
    // not rename — so no tree-label assertion belongs here.
    await expect(async () => {
      const res = await page.request.get(`${API_BASE}/notes/${id}`, {
        headers: { Authorization: `Bearer ${await getAuthToken()}` },
      });
      expect(res.ok()).toBeTruthy();
      expect((await res.json()).title).toBe(renamed);
    }).toPass({ timeout: 15_000 });

    // And the editor re-derives the persisted title on reload.
    await authGoto(page, `/notes?id=${id}`);
    await expect(page.locator('.title-input')).toHaveValue(renamed);
  });

  test('deletes a note through the tree context menu', async ({ page }) => {
    const title = `E2E Delete ${Date.now()}`;
    await seedNote(page, title);
    await authGoto(page, '/notes');
    await clearSearch(page);
    const row = page.getByRole('treeitem', { name: title });
    await expect(row).toBeVisible();

    await row.click({ button: 'right' });
    // File nodes get a single danger item ('Eliminar'); folder-only items are
    // not rendered for a note row.
    await page.locator('.ctx-menu .ctx-item.ctx-danger').click();
    await page.locator('.modal-overlay .delete-modal-actions .btn-danger').click();
    await expect(row).toHaveCount(0);

    await authGoto(page, '/notes');
    await clearSearch(page);
    await expect(page.getByRole('treeitem', { name: title })).toHaveCount(0);
  });
});
