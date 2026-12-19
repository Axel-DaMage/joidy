/**
 * Deep-link intent helpers (#1271).
 *
 * Deep-link params come in two flavors:
 * - **state-like** (`tab`, `date`, `streak`): describe persistent view state.
 *   The same target URL is legitimately observed twice on SPA arrival
 *   (onMount + the afterNavigate echo), so consumers dedupe by href.
 * - **event-like** (`new=1`): a one-shot user intent (e.g. the command
 *   palette's "new goal"/"new streak"). The identical href can be issued
 *   repeatedly while the user stays on the page and EVERY occurrence must
 *   fire — deduping it by href swallows the re-trigger. Handlers must be
 *   idempotent, which also keeps the onMount + afterNavigate
 *   double-observation harmless.
 */

type IntentUrl = { searchParams: Pick<URLSearchParams, 'get'> };

/** Whether a deep-link URL carries the `?new=1` creation intent. */
export function isCreateIntent(url: IntentUrl): boolean {
  return url.searchParams.get('new') === '1';
}

/**
 * Builds a consumer for the event-like `?new=1` intent. The consumer fires
 * `onCreate` on EVERY call whose URL carries the intent — deliberately no
 * href dedupe — so repeated identical intents re-trigger. `onCreate` must be
 * idempotent (e.g. "open the create modal", not "toggle" it).
 *
 * Returns `true` when the intent was consumed, `false` otherwise.
 */
export function createIntentConsumer(onCreate: () => void) {
  return (url: IntentUrl): boolean => {
    if (!isCreateIntent(url)) return false;
    onCreate();
    return true;
  };
}
