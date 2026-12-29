# Frontend Service

SvelteKit web application for Joidy — the user-facing dashboard for notes,
goals, streaks, skills, the knowledge graph, and AI features. Runs on
**port 3000**.

## Tech Stack

- **SvelteKit** + **Vite** + **TypeScript**
- Svelte 5 runes (`$state`, `$derived`, `$effect`)
- CSS variables for theming
- PWA support
- `$lib/icons` pack-reactive icon wrappers (Lucide/Phosphor), `vitest` for unit
  tests

## Prerequisites

- Docker + Docker Compose (recommended), or Node.js >=22.19 with `npm`
- The `api` service reachable at the URL in `VITE_API_URL`
- `.env` configured from `.env.example` (`VITE_API_URL=http://localhost:8000`)

## Development

Start the full stack with hot reload from the repo root:

```bash
make dev          # all services, hot reload (Ctrl+C to stop)
make logs         # view logs (per-service: make logs-api / logs-ai / logs-worker)
```

To run the frontend standalone:

```bash
cd frontend
npm install
npm run dev       # Vite dev server on http://localhost:3000
```

Or via Docker:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up frontend
```

## Environment Variables

- `VITE_API_URL` — base URL of the API service (see
  [`.env.example`](.env.example))
- `FRONTEND_PORT` — override the default 3000 (set in the root `.env`)

See root [`.env.example`](../.env.example) for service-wide variables.

## Testing

```bash
cd frontend
npm run check                # svelte-check type checking
npm run lint                 # eslint with --max-warnings ratchet (eslint-baseline.txt)
npm run lint:update-baseline # tighten eslint-baseline.txt after fixing warnings
npm run test                 # vitest unit tests (watch mode)
npm run test:run             # vitest unit tests (single run)
```

From repo root (run inside Docker):

```bash
make test-frontend       # frontend unit tests (vitest)
make test-frontend-check # svelte-check typechecking
make test-frontend-e2e   # Playwright E2E — requires the dev stack running (make dev)
```

## Project Structure

```
frontend/
├── src/
│   ├── routes/           SvelteKit pages (notes, goals, graph, skills, streaks, ai, ...)
│   ├── lib/
│   │   ├── stores/       Svelte stores (notes, gamification, pomodoro, graph, settings, ...)
│   │   ├── components/   Reusable components (Modal, DynamicIcon, GoalCard, StreakListItem, ...)
│   │   ├── services/     Service modules (e.g. weatherService)
│   │   ├── actions/      Svelte actions (focusTrap, liquidGlass)
│   │   ├── utils/        Utilities (logger.ts leveled logging, date/format helpers, ...)
│   │   ├── api.ts        API client wrapper
│   │   └── push.ts       Web Push subscription helper
│   └── app.html
├── static/               Static assets + PWA manifest
├── kit.options.ts        SvelteKit config (Kit 3 — passed to the sveltekit() plugin)
├── vite.config.ts        Vite config — HMR for Docker (clientPort FRONTEND_PORT, host 127.0.0.1)
└── package.json
```

### Icon Convention

- **All icons** — static or dynamic: import from `$lib/icons` —
  `import { Search, X } from '$lib/icons'`. Never import from `lucide-svelte`
  directly in app code: the wrappers are reactive to the active icon pack
  (Lucide/Phosphor) and swap globally when the user switches in
  Settings → Appearance.
- The wrappers are drop-in replacements for the lucide exports: same names,
  same props (`size`, `color`, `strokeWidth`, …), and they keep working as
  component values (`icon: Moon` in config objects).
- **Dynamic icons** (icon name comes from data/config): use
  `<DynamicIcon name={iconName} />` or `<StreakIcon name={streak.icon} />` —
  both resolve through the same pack-reactive layer with emoji fallback.
- Never use `<DynamicIcon name="StaticName" />` with a hardcoded string —
  import the wrapper from `$lib/icons` instead.
- Implementation: `lib/icons/IconBase.svelte` resolves canonical lucide names
  per pack; `lucideSet.gen.ts`/`phosphorSet.gen.ts`/`wrappers/` are GENERATED —
  re-run `python3 frontend/scripts/generate_icon_sets.py` (from repo root)
  after adding any new icon import.

Dev Mode is stored in localStorage key `joidy-dev-mode` (toggled in Settings);
pages under development show "En Construccion" unless Dev Mode is ON.

## See Also

- [Architecture](../docs/architecture.md) — system overview and data flow
- [Frontend](../docs/frontend.md) — frontend architecture
- [AGENTS.md](../AGENTS.md) — agent instructions, commands, known issues
- [docs/](../docs/) — architecture decision records and guides
