import { test as base, expect, type Page } from '@playwright/test';

/**
 * Auth helper for E2E tests.
 *
 * Joidy uses a single-user JWT auth. The token is stored in localStorage
 * under the `joidy_session` key. This helper logs in via the API and
 * injects the session before the page loads, so tests start authenticated.
 */

const API_BASE = process.env.PLAYWRIGHT_API_URL ?? 'http://localhost:8000';
const TEST_PASSWORD = process.env.JOIDY_TEST_PASSWORD ?? 'root';

export interface AuthSession {
  token: string;
  username: string;
}

/**
 * Log in via the API and return the session object.
 * Caches the token for the lifetime of the process.
 */
let cachedToken: string | null = null;

export async function getAuthToken(): Promise<string> {
  if (cachedToken) return cachedToken;
  const res = await fetch(`${API_BASE}/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username: 'user', password: TEST_PASSWORD }),
  });
  if (!res.ok) {
    throw new Error(`Login failed: ${res.status} ${await res.text()}`);
  }
  const data = await res.json();
  cachedToken = data.access_token;
  return cachedToken!;
}

/**
 * Inject the auth session into localStorage before the page navigates.
 * Must be called before `page.goto()`.
 */
export async function authenticate(page: Page): Promise<void> {
  const token = await getAuthToken();
  await page.addInitScript(([token]) => {
    // Auth session — must match UserSession interface in session.ts
    // Missing required fields (id, preferences, createdAt) cause the store
    // to treat the session as invalid, leading to 401s and auto-logout.
    localStorage.setItem(
      'joidy_session',
      JSON.stringify({
        id: '1',
        username: 'user',
        token,
        preferences: {
          theme: 'dark',
          timezone: 'Europe/Madrid',
          language: 'es',
        },
        createdAt: new Date().toISOString(),
      })
    );
    // Enable Dev Mode — pages under development show "En Construcción"
    // unless dev mode is ON (stored in localStorage key 'joidy-dev-mode')
    localStorage.setItem('joidy-dev-mode', 'true');
    // Skip the onboarding tour — its spotlight overlay intercepts pointer
    // events and makes every nav click time out on a fresh database.
    localStorage.setItem('joidy-onboarding-complete', 'true');
    // Set locale to Spanish — the app detects browser language which may
    // be English in headless Chrome. Stored in 'joidy:locale' key.
    localStorage.setItem('joidy:locale', 'es-ES');
  }, [token]);
}

const CONFLICT_MODAL = '.modal-overlay[aria-label="Conflicto de Sincronización"]';

/**
 * Dismiss any sync conflict modal that may appear on page load.
 * Conflicts can appear if the vault watcher detected changes — tests
 * should call this after navigation to ensure a clean state.
 *
 * This is an immediate check only (isVisible does not wait): callers that
 * expect the modal to mount a tick after navigation must arm the wait
 * themselves — `authGoto` does it via the GET /sync/conflicts response.
 */
export async function dismissConflictModal(page: Page): Promise<void> {
  const modal = page.locator(CONFLICT_MODAL);
  if (await modal.isVisible().catch(() => false)) {
    // Click "Saltar" (Skip) to dismiss without resolving
    const skipBtn = modal.locator('button:has-text("Saltar")');
    if (await skipBtn.isVisible().catch(() => false)) {
      await skipBtn.click();
    } else {
      // Fallback: click the close button
      const closeBtn = modal.locator('button[aria-label="Cerrar"]');
      if (await closeBtn.isVisible().catch(() => false)) {
        await closeBtn.click();
      }
    }
    await modal.waitFor({ state: 'hidden', timeout: 2000 }).catch(() => {});
  }
}

/**
 * Navigate to a page with auth pre-injected and conflict modal dismissed.
 */
export async function authGoto(page: Page, path: string): Promise<void> {
  const conflictsProbe = page
    .waitForResponse(
      (r) => r.request().method() === 'GET' && r.url().includes('/sync/conflicts'),
      { timeout: 10_000 }
    )
    .catch(() => null);
  await page.goto(path);
  // Wait for DOM to be ready. No networkidle: the app keeps a WebSocket
  // open (/ws notifications), so networkidle never resolves and this call
  // would burn its full timeout on EVERY navigation (~165 per suite).
  await page.waitForLoadState('domcontentloaded');
  // Wait for the app shell: the layout renders a `.boot-screen`
  // ("Cargando Joidy…") until the setup-status request resolves, and on
  // cold boot that latency can exceed the per-spec locator timeouts,
  // flaking tests like the GitHub widget check (#1599). Absorbing boot
  // time here keeps each spec's timeout scoped to the element under test;
  // a failure waiting on this locator means the app never booted, which
  // stays distinguishable in the output from a missing widget. The
  // assertion-level locators that follow carry their own auto-wait.
  await page.locator('main.app-main').waitFor({ state: 'visible', timeout: 30_000 });
  // Hydration gate (#2294): `main.app-main` is SSR'd HTML — it is visible
  // before Svelte attaches event handlers, so a click issued right after
  // this wait can land pre-hydration and be silently dropped (the
  // `.file-row` onclick never fires → `.editor-shell` never mounts →
  // 5s locator timeout, seen flaking collab-editing.spec.ts on CI). The
  // previous fixed sleeps masked this race; replace them with ordering
  // signals: `load` waits for module-script execution, and a double rAF
  // flushes the frame in which Svelte mounts handlers. Both resolve
  // immediately when already satisfied — no fixed delay.
  await page.waitForLoadState('load');
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve()))
      )
  );
  // Conflict-modal gate (#2294): no fixed sleep. The layout polls
  // GET /sync/conflicts as soon as the session hydrates on boot, and the
  // response body decides whether the modal mounts — so the probe is armed
  // BEFORE goto (a fast response on a warm stack would otherwise be missed)
  // and the modal check runs only when the API actually reported rows.
  const res = await conflictsProbe;
  if (!res) return; // Probe never fired or timed out — nothing to dismiss.
  const hasConflicts = await res
    .json()
    .then((body) => (body?.conflicts?.length ?? 0) > 0)
    // Unreadable body — don't trust it; fall back to polling for the modal.
    .catch(() => true);
  if (!hasConflicts) return;
  // The modal mounts on the next effect tick after the response — a bounded
  // wait, not a sleep; it resolves the moment the modal appears.
  await page.locator(CONFLICT_MODAL).waitFor({ state: 'visible', timeout: 5_000 }).catch(() => {});
  await dismissConflictModal(page);
}

/**
 * Extended test fixture that auto-authenticates before each test.
 */
export const test = base.extend({
  page: async ({ page }, use) => {
    await authenticate(page);
    await use(page);
  },
});

export { expect };
