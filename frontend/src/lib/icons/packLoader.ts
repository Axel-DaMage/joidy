// Shared loader for the phosphor icon set (#icon-packs-global).
//
// The phosphor equivalents of every app icon live in a single async chunk
// (`phosphorSet.gen.ts`) so the default lucide bundle stays exactly as small
// as before. The chunk is fetched once — the first time any icon renders with
// the phosphor pack active — and every `IconBase` instance swaps reactively
// when the shared store flips. Until then each icon renders its lucide
// equivalent, so nothing ever shows blank.
import { writable } from 'svelte/store';
import { logger } from '$lib/utils/logger';

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- phosphor icons are legacy SvelteComponent classes
export const phosphorIcons = writable<Record<string, any> | null>(null);

let _promise: Promise<unknown> | null = null;

export function ensurePhosphorLoaded(): Promise<unknown> {
  if (!_promise) {
    _promise = import('./phosphorSet.gen')
      .then((m) => {
        phosphorIcons.set(m.PHOSPHOR_SET);
        return m.PHOSPHOR_SET;
      })
      .catch((err) => {
        // Reset so a later activation retries instead of staying broken
        // forever after one failed chunk fetch (#1459 pattern).
        _promise = null;
        logger.warn('[icons] phosphor chunk load failed:', err);
      });
  }
  return _promise;
}
