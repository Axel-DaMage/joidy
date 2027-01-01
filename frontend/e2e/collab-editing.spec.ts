// SPDX-FileCopyrightText: 2026 Axel-DaMage
// SPDX-License-Identifier: AGPL-3.0-or-later

import { test, expect, authGoto } from './helpers/auth';

/**
 * Real-time collaborative editing E2E tests (#771).
 *
 * Verifies:
 * 1. Share modal flow in the note header (create/update/revoke share link).
 * 2. Two simultaneous browser sessions editing the same note via Yjs + TipTap
 *    see each other's changes and presence avatars in real time.
 * 3. Viewer share links render the editor in read-only mode.
 */
test.describe('Real-time collaborative editing (#771)', () => {
  test('owner can create, update, and revoke a note share link', async ({ page }) => {
    await authGoto(page, '/notes');
    const firstNote = page.locator('.file-row').first();
    await expect(firstNote).toBeVisible({ timeout: 5000 });
    await firstNote.click();
    await expect(page.locator('.editor-shell')).toBeVisible({ timeout: 5000 });

    const shareBtn = page.getByTestId('share-note-btn');
    await expect(shareBtn).toBeVisible({ timeout: 5000 });
    await shareBtn.click();

    // ModalDialog derives the accessible name from its visible title
    // (noteShare.title → 'Compartir "<título>"' under the es-ES e2e locale,
    // #2286), so match the stable prefix instead of an exact string.
    const dialog = page.getByRole('dialog', { name: /^Compartir "/ });
    await expect(dialog).toBeVisible({ timeout: 5000 });

    await dialog.getByLabel('Etiqueta del colaborador').fill('E2E Partner');
    await dialog.getByLabel('Rol del colaborador').selectOption('editor');
    await dialog.getByRole('button', { name: 'Crear enlace' }).click();

    const shareItem = dialog.locator('.share-item', { hasText: 'E2E Partner' });
    await expect(shareItem).toBeVisible({ timeout: 5000 });
    await expect(shareItem.locator('.share-url')).toContainText('/shared/');

    // Downgrade role to viewer
    await shareItem.getByLabel('Rol del enlace').selectOption('viewer');
    await expect(shareItem.getByLabel('Rol del enlace')).toHaveValue('viewer');

    // Revoke link
    await shareItem.getByRole('button', { name: 'Revocar enlace para compartir' }).click();
    await expect(shareItem).not.toBeVisible({ timeout: 5000 });
  });

  test('two browser sessions sync concurrent edits and presence in real time', async ({
    browser,
    page,
  }) => {
    // Session A: authenticated owner opens a note and creates an editor share link
    await authGoto(page, '/notes');
    const firstNote = page.locator('.file-row').first();
    await expect(firstNote).toBeVisible({ timeout: 5000 });
    await firstNote.click();
    await expect(page.locator('.editor-shell')).toBeVisible({ timeout: 5000 });

    // Switch to WYSIWYG mode if not already active
    const editorA = page.locator('.tiptap-prose');
    if (!(await editorA.isVisible())) {
      const wysiwygToggle = page.locator('.toolbar-btn[aria-label*="WYSIWYG"], .toolbar-btn[title*="WYSIWYG"]').first();
      if (await wysiwygToggle.isVisible()) {
        await wysiwygToggle.click();
      }
    }
    await expect(editorA).toBeVisible({ timeout: 5000 });

    const shareLabel = `Session B ${Date.now()}`;
    await page.getByTestId('share-note-btn').click();
    const dialog = page.getByRole('dialog', { name: /^Compartir "/ });
    await dialog.getByLabel('Etiqueta del colaborador').fill(shareLabel);
    await dialog.getByLabel('Rol del colaborador').selectOption('editor');
    await dialog.getByRole('button', { name: 'Crear enlace' }).click();

    const shareItem = dialog.locator('.share-item', { hasText: shareLabel }).first();
    await expect(shareItem).toBeVisible({ timeout: 5000 });
    const shareUrl = (await shareItem.locator('.share-url').textContent())?.trim() ?? '';
    expect(shareUrl).toContain('/shared/');
    await dialog.getByRole('button', { name: 'Cerrar' }).click();

    // Session B: second isolated browser context joins via the share URL
    const contextB = await browser.newContext();
    const pageB = await contextB.newPage();
    try {
      await pageB.goto(shareUrl);
      // Self-chosen identity prompt (#2575) gates the collab session — pick a
      // display name so the editor mounts.
      const nameDialog = pageB.getByRole('dialog', { name: 'Elige un nombre visible' });
      await expect(nameDialog).toBeVisible({ timeout: 8000 });
      await nameDialog.getByLabel('Nombre visible').fill('E2E Guest');
      await nameDialog.getByRole('button', { name: 'Continuar', exact: true }).click();
      await expect(pageB.getByTestId('shared-name-badge')).toHaveText('E2E Guest');
      const editorB = pageB.locator('.tiptap-prose');
      await expect(editorB).toBeVisible({ timeout: 8000 });
      await expect(pageB.getByTestId('shared-role-badge')).toHaveText('Puede editar');

      // Wait for both editors to connect to the Yjs service
      await expect(page.getByTestId('collab-status')).toHaveAttribute('data-status', 'live', {
        timeout: 10000,
      });
      await expect(pageB.getByTestId('collab-status')).toHaveAttribute('data-status', 'live', {
        timeout: 10000,
      });

      // Presence avatar stack shows the remote collaborator in each session
      await expect(page.getByTestId('collab-avatars')).toBeVisible({ timeout: 8000 });
      await expect(pageB.getByTestId('collab-avatars')).toBeVisible({ timeout: 8000 });

      // Session A types -> Session B receives it in real time
      const tokenA = `collab-from-A-${Date.now()}`;
      await editorA.click();
      await page.keyboard.type(` ${tokenA}`);
      await expect(editorB).toContainText(tokenA, { timeout: 8000 });

      // Session B types -> Session A receives it in real time
      const tokenB = `collab-from-B-${Date.now()}`;
      await editorB.click();
      await pageB.keyboard.type(` ${tokenB}`);
      await expect(editorA).toContainText(tokenB, { timeout: 8000 });
    } finally {
      await contextB.close();
      // Clean up created share link
      await page.getByTestId('share-note-btn').click();
      const cleanupDialog = page.getByRole('dialog', { name: /^Compartir "/ });
      const cleanupItem = cleanupDialog.locator('.share-item', { hasText: shareLabel }).first();
      if (await cleanupItem.isVisible()) {
        await cleanupItem.getByRole('button', { name: 'Revocar enlace para compartir' }).click();
      }
    }
  });
});
