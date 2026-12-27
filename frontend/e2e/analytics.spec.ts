import { test, expect, authGoto } from './helpers/auth';

/**
 * Analytics one-page layout (#1499): measures real overflow, which jsdom cannot.
 * Tabs, range selector and keyboard: src/routes/analytics/page.test.ts (#2011).
 */
test.describe('Analytics — dedicated page', () => {
  test('renders every slide without any scroll container', async ({ page }) => {
    await authGoto(page, '/analytics');
    const tabs = page.locator('[role="tab"].header-tab');
    await expect(tabs.first()).toBeVisible({ timeout: 10000 });
    const count = await tabs.count();
    expect(count).toBeGreaterThanOrEqual(5);
    for (let i = 0; i < count; i++) {
      await tabs.nth(i).click();
      // Wait for the slide switch to settle before measuring overflow.
      await expect(tabs.nth(i)).toHaveAttribute('aria-selected', 'true');
      const overflow = await page.evaluate(() => {
        const bad: string[] = [];
        document.querySelectorAll('.ad-root *').forEach((el) => {
          const s = getComputedStyle(el);
          if ((s.overflowY === 'auto' || s.overflowY === 'scroll') && el.scrollHeight > el.clientHeight + 1)
            bad.push(el.className.toString());
        });
        return { bad, doc: document.documentElement.scrollHeight - innerHeight };
      });
      expect(overflow.bad).toEqual([]);
      expect(overflow.doc).toBeLessThanOrEqual(0);
    }
  });
});
