# Locales

Locale catalogs for the SvelteKit frontend (`svelte-i18n`). The single
source of truth for supported locales is [`registry.ts`](./registry.ts) —
`SUPPORTED_LOCALES`, `DEFAULT_LOCALE`, `LANGUAGE_OPTIONS`, the fallback map
and the Settings → Appearance language picker all derive from it (#2568).

## Adding a locale

1. Create `frontend/src/locales/<code>/` and drop a `common.json` in it with
   the **same flattened key set** as `en/common.json` (parity is CI-gated by
   `scripts/check_i18n.py`, `scripts/check_docs.py` and `locales.test.ts`).
2. Add one entry to `LOCALE_REGISTRY` in `registry.ts`:

   ```ts
   { code: 'pt', label: 'Português', loader: () => import('./pt/common.json') },
   ```

No edits to `lib/i18n.ts`, settings markup or bundler config are needed.
New locales are **lazy by default** (`loader`): the catalog is code-split
into its own chunk and fetched once, on first activation — the entry bundle
does not grow per-locale.

### Eager catalogs

`catalog:` (static import) bundles the catalog into the entry chunk. It is
reserved for boot-critical locales — today `es` (default) and `en` — so the
first paint never flashes raw message keys. Do not mark new locales eager
without a measured boot-perf reason.

## Region & script variants

Base subtag catalogs first (`pt`, `zh`, `en`). Region/script variants
(`pt-BR` vs `pt-PT`, `zh-Hans` vs `zh-Hant`, `en-US` vs `en-GB`) get their
own registry entry + directory only where divergence actually justifies a
separate catalog.

`resolveLocale()` in `lib/i18n.ts` implements the resolution: it truncates
the requested BCP-47 tag right-to-left until it hits a registered code
(`zh-Hant-TW` → `zh-Hant` → `zh`; `pt-BR` → `pt`), then falls back to
`DEFAULT_LOCALE`. Registering a variant later automatically captures its
full tags — no call-site changes.

## RTL readiness (#2568)

**Decision:** RTL locales (Arabic, Hebrew, Persian, Urdu…) are out of scope
for now — `es`/`en` are LTR and no RTL wave is scheduled. The plumbing is
already in place: `LocaleManifestEntry.dir` carries the direction and
`initI18n` writes it to `<html dir>` on every locale switch.

Before enabling the first `dir: 'rtl'` entry, budget for the CSS
logical-properties audit:

- [ ] Sweep `frontend/src/app.css` and every component `<style>` block for
      physical properties: `margin-left/right`, `padding-left/right`,
      `border-left/right`, `left`/`right` offsets, `text-align: left/right`,
      `float`, `border-*-left/right-radius`, `translateX`/`scaleX` in
      transitions — replace with logical equivalents
      (`margin-inline-start`, `padding-inline-end`, `inset-inline-start`,
      `border-inline-start`, `text-align: start`, `border-start-*-radius`…).
- [ ] Directional icons (arrows, chevrons, back/forward, indent/outdent)
      must mirror under `dir="rtl"`; literal icons (logo, check, close)
      must not. Decide per icon in `lib/icons`.
- [ ] Verify `<html dir="rtl">` propagates through portaled UI: modals,
      toasts, context menus, tooltips.
- [ ] Audit `dir="auto"` needs for user-generated content (note bodies,
      chat messages) — mixed-direction text should not inherit the UI dir.
- [ ] Keyboard/scroll sanity pass: arrow-key navigation, horizontal
      scrollers, tab order, `::-webkit-scrollbar` side.
- [ ] Then add `{ code: '…', label: '…', dir: 'rtl', loader: … }`.
