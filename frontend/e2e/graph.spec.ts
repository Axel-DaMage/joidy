import { test, expect, authGoto } from './helpers/auth';

/**
 * Knowledge graph canvas smoke: force-graph needs a real 2D context.
 * Page stats and settings panel: src/routes/graph/page.test.ts and
 * src/lib/components/GraphSettingsPanel.test.ts (#2011).
 */
test('graph draws on a canvas and its settings panel opens over it', async ({ page }) => {
  await authGoto(page, '/graph');
  const canvas = page.locator('.graph-container canvas').first();
  await expect(canvas).toBeVisible({ timeout: 10_000 });
  await expect
    .poll(() =>
      canvas.evaluate((el: HTMLCanvasElement) => {
        const { data } = el.getContext('2d')!.getImageData(0, 0, el.width, el.height);
        return data.some((channel) => channel !== 0);
      })
    )
    .toBe(true);

  await page.locator('.settings-toggle-btn').click();
  await expect(page.locator('.settings-sidebar')).toBeVisible();
});
