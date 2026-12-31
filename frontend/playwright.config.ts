import { defineConfig, devices } from '@playwright/test';

/**
 * Playwright E2E configuration for Joidy frontend.
 *
 * Tests run against the frontend dev server (Vite on port 3000). The API
 * must be reachable at VITE_API_URL (default http://localhost:8000) for
 * flows that exercise backend interactions.
 *
 * Usage:
 *   npx playwright test          # run all E2E
 *   npx playwright test --ui     # interactive mode
 *
 * In CI, the full Docker stack should be running before executing these
 * tests (see the `docker-build` job in .github/workflows/ci.yml).
 *
 * Global setup (#1476): before tests run, a minimal dataset (notes, goals,
 * personal streaks) is seeded via the API so specs that assert on existing
 * data work against the fresh CI database.
 *
 * Global teardown (#565): after all tests complete, any test artifacts
 * (notes, goals, streaks with E2E test names) are deleted from the
 * database to prevent accumulation across runs.
 */
export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  // Bail out of a melting-down leg instead of burning the whole job
  // timeout (#1701): when the shard's stack is systematically broken or
  // starved, every test would spend timeout × (retries+1) until the job
  // cap cancelled the leg — leaving a red check with zero artifacts.
  // Since Playwright 1.48 a test counts toward maxFailures only after
  // its retries are exhausted, so flaky-but-recovered tests never abort
  // a leg; 8 truly-failed tests (~9-10 min of timeouts at 30s+retry)
  // means the leg's signal is already red and stopping early just saves
  // runner time and preserves the artifacts upload. Local runs stay
  // unbounded.
  maxFailures: process.env.CI ? 8 : 0,
  workers: process.env.CI ? 1 : undefined,
  reporter: process.env.CI ? 'github' : 'html',
  use: {
    baseURL: process.env.PLAYWRIGHT_BASE_URL ?? 'http://localhost:3000',
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
    // Production builds register a service worker whose first activation
    // calls clients.claim(); the app's controllerchange listener then does an
    // unconditional window.location.reload() ~2-4s into every fresh context
    // (#1310). That mid-test reload wipes non-URL state (open menus, modals,
    // mounted lazy editors) and flakes any spec whose critical section is in
    // flight when the SW activates. No spec exercises SW behaviour — block
    // registration so every context loads the app once (#2294).
    serviceWorkers: 'block',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: process.env.CI
    ? undefined
    : {
        command: 'npm run dev',
        url: 'http://localhost:3000',
        reuseExistingServer: true,
        timeout: 60_000,
      },
  globalSetup: './e2e/helpers/seed.ts',
  globalTeardown: './e2e/helpers/cleanup.ts',
});
