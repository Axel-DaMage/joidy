# Joidy - Frontend

## Metadata

```yaml
framework: SvelteKit + Vite + TypeScript
port: 3000
language: TypeScript
routing: file-based
state_management: Svelte stores
css: Custom CSS with variables
```

---

## 1. Estructura del Proyecto

```
frontend/
├── src/
│   ├── app.html                    # Entry HTML
│   ├── app.css                     # Estilos globales (variables, motion system)
│   ├── hooks.server.ts             # Hooks del servidor SvelteKit
│   ├── env.ts                      # Env helpers
│   ├── routes/                     # File-based routing (ver sección 2)
│   │   ├── +layout.svelte          # Shell principal (header, sidebar, status bar)
│   │   ├── layout.css              # Estilos del shell
│   │   ├── +page.svelte            # Home (/)
│   │   ├── manifest.json/          # +server.ts → manifest PWA
│   │   └── <ruta>/+page.svelte     # Una carpeta por ruta
│   ├── locales/                    # i18n
│   ├── service-worker/             # Service worker PWA
│   └── lib/
│       ├── api.ts                  # Cliente API (~2.7k líneas, ver sección 6)
│       ├── i18n.ts                 # Setup i18n
│       ├── push.ts                 # Push notifications
│       ├── components/             # Componentes Svelte (ver sección 4)
│       ├── stores/                 # Svelte stores (ver sección 5)
│       ├── actions/                # Svelte actions (focusTrap, liquidGlass, …)
│       ├── services/               # Servicios de frontend (navItems, websocketClient, …)
│       ├── icons/                  # Icon packs reactivos (Lucide/Phosphor)
│       ├── strava/                 # Utilidades de datos Strava
│       ├── utils/                  # Utilidades (logger, motion, date, …)
│       └── workers/                # Web workers (timerTick)
├── package.json
├── vite.config.ts
├── svelte.config.js
└── Dockerfile
```

---

## 2. Rutas

El sidebar se construye desde `lib/services/navItems.ts` (`NAV_ITEM_DEFS`), que
define `path`, `icon`, `labelKey` y `status` (`ready` | `dev` | `placeholder`)
de cada entrada. Las rutas con `status: 'dev'` se muestran con badge y su
contenido puede estar dev-gated (requieren Dev Mode, localStorage
`joidy-dev-mode`, activable en Settings).

`/settings` se alcanza desde el botón ⚙️ del header y mediante el evento
`joidy:open-settings`. `/offline` es la página de fallback del service worker.
`/manifest.json` es un endpoint `+server.ts`, no una página.

### 2.0 Tabla resumen de rutas

| Ruta | Archivo | En sidebar | Estado | Propósito |
|------|---------|-----------|--------|-----------|
| `/` | `routes/+page.svelte` | Sí (Home) | ready | Dashboard principal: módulos de visualización, widgets y gamificación |
| `/today` | `routes/today/+page.svelte` | Sí (primero) | ready | "Today" — punto de entrada sin decisiones (#1909): quick capture, rachas del día |
| `/notes` | `routes/notes/+page.svelte` | Sí | ready | Gestión de notas: lista, editor markdown, tags, vault |
| `/shared/[token]` | `routes/shared/[token]/+page.svelte` | No | ready | Nota compartida por enlace: vista/edición colaborativa (`CollabPresence`, `NoteShareModal` genera el link) |
| `/goals` | `routes/goals/+page.svelte` | Sí | ready | Objetivos: inbox, nuevo, planning, editor e historial (tabs vía `appHeaderTabs`) |
| `/goals/[id]` | `routes/goals/[id]/+page.svelte` | No | ready | Detalle/ajustes de un objetivo (`GoalSettingsModal`) |
| `/goals/review` | `routes/goals/review/+page.svelte` | No | ready | Flujo de revisión de objetivos (`GoalReviewFlow`) |
| `/streaks` | `routes/streaks/+page.svelte` | Sí | ready | Rachas personales: lista, detalle, heatmap, check-in, freeze |
| `/calendar` | `routes/calendar/+page.svelte` | Sí | ready | Calendario de planificación (vistas mes/semana/día/año, eventos, goals) |
| `/timers` | `routes/timers/+page.svelte` | Sí | ready | Timers, alarmas y cronómetro (`TimersPanel`, `AlarmsPanel`, `StopwatchPanel`) |
| `/gmail` | `routes/gmail/+page.svelte` | Sí | ready | Cliente Gmail (lista, lectura, compose) |
| `/analytics` | `routes/analytics/+page.svelte` | Sí (pinned, separado) | ready | Dashboard de analytics (`AnalyticsDashboard`) |
| `/settings` | `routes/settings/+page.svelte` | No (botón ⚙️) | ready | Ajustes: rail de secciones + panel, deep-link `/settings#seccion` |
| `/ai` | `routes/ai/+page.svelte` | Sí | dev | Chat con IA (`ChatInterface`, `AiDisclosure`) |
| `/graph` | `routes/graph/+page.svelte` | Sí | dev | Grafo de conocimiento de tags/notas |
| `/skills` | `routes/skills/+page.svelte` | Sí | dev | Árbol de habilidades derivado de tags |
| `/contactos` | `routes/contactos/+page.svelte` | Sí | dev | Contactos (Google contacts) |
| `/focus` | `routes/focus/+page.svelte` | Sí | dev | Focus Mode v2: sesiones, stats, reglas de filtrado web (#1912) |
| `/spotify` | `routes/spotify/+page.svelte` | Sí | dev | Integración Spotify (now playing, top charts, playlists) |
| `/strava` | `routes/strava/+page.svelte` | Sí | dev | Integración Strava (actividades, rutas, stats) |
| `/offline` | `routes/offline/+page.svelte` | No | — | Fallback offline del service worker |
| `/manifest.json` | `routes/manifest.json/+server.ts` | No | — | Endpoint que sirve el manifest PWA |

### 2.1 / — Home

**Archivo:** `routes/+page.svelte`

Dashboard con módulos de visualización de progreso (Plant, CityModule,
GalaxyModule, MountainModule, OrbitModule vía `home/ModuleCarousel`), widgets
(PomodoroWidget, WeatherWidget, TimeWidget, GithubWidget, QuickCaptureWidget),
`home/StatsRow`, XPBar y `DailyRecap`.

### 2.2 /notes — Notas

**Archivo:** `routes/notes/+page.svelte`

- Listado con búsqueda y filtros (`NotesToolbar`, `NotesListBody`)
- Editor markdown con preview (`NotesEditorPanel`, `NoteEditor`, `WysiwygEditor`)
- Tags, links entre notas, export (`NoteTagsBar`, `NoteLinkPicker`, `NoteExportMenu`)
- Overlays: delete modal, recovery banner (`NotesOverlays`)

### 2.3 /goals — Objetivos

**Archivo:** `routes/goals/+page.svelte` + sub-rutas `[id]`, `review`

Tabs gestionados por `appHeaderTabs`: inbox (`GoalInbox`), nuevo
(`goals/NewGoalPanel`), planning (`goals/PlanningTab`), editor
(`goals/EditorTab`), historial (`goals/HistoryTab`). Diálogos:
`goals/DeleteGoalDialog`, `goals/OrphanGoalsModal`.

### 2.4 /calendar — Calendario

**Archivo:** `routes/calendar/+page.svelte`

Vistas `MonthGrid`/`TimeGrid`/`YearGrid`, `CalendarToolbar`,
`CalendarLayerToggles`, `DayDetailPanel`, `AgendaList`, `EventEditor`,
`PlannerRail`, `LockedGoalsRail`. Usa `planningCalendar` store.

### 2.5 /settings — Ajustes

**Archivo:** `routes/settings/+page.svelte` → `SettingsPanel`

Rail de secciones + contenido; cada sección usa `SettingsSection` y un
`Settings<X>` dedicado (ver 4.6). Deep-link por hash.

---

## 3. Layout Principal

**Archivo:** `routes/+layout.svelte`

```svelte
<div class="app-shell">
  <header class="app-header">
    <!-- Logo, XP/nivel, tabs de página (appHeaderTabs), botón ⚙️ → /settings -->
  </header>

  <nav class="app-sidebar">
    <!-- navItems desde $lib/services/navItems (today, home, notes, goals, …) -->
    <!-- analytics va pinned al final tras un .nav-separator -->
  </nav>

  <main>
    <!-- {#key page.url.pathname} → el contenido re-monta al navegar -->
    <slot />
  </main>

  <footer>
    <!-- Status bar: StatusBarTimers, StatusBarGitHub, accesos a /timers,
         /calendar, /streaks -->
  </footer>
</div>
```

- **Tabs de página:** las páginas publican tabs/controles en el header global
  vía `$lib/stores/appHeader.ts` (`appHeaderTabs`), no en barras propias.
- **Page view tracking:** el layout registra `trackPageView(pathname)` en cada
  navegación (`usage.ts`).

---

## 4. Componentes

Los componentes viven en `frontend/src/lib/components/`. El directorio raíz
mezcla primitivas y componentes por prefijo de dominio (`Note*`, `Goal*`,
`Streak*`, `Settings*`, `*Module`, `*Widget`); los subdirectorios agrupan por
feature. Esta sección inventaria los archivos **existentes** agrupados por
directorio/prefijo — cuando se añade o borra un componente, basta actualizar su
línea de grupo.

> Convención de paths: cada nombre `X` listado bajo `components/<dir>/`
> corresponde al archivo `frontend/src/lib/components/<dir>/X.svelte`.

### 4.1 `components/` — primitivas y utilidades UI

`Card`, `EmptyState`, `Toast`, `ModalDialog`, `ConfirmDialog`, `PromptDialog`,
`ConflictResolutionModal`, `VirtualList`, `ProgressBar`, `CountUp`, `TagChip`,
`Switch`, `BetaBanner`, `AiDisclosure`, `WysiwygEditor`, `DynamicIcon`,
`IconPicker`, `LazyIconPicker`, `IconColorField`, `DeadLetterQueue`.

> **Nota:** no existe `Button` ni `Modal`/`Badge`/`Skeleton`/`Spinner` como
> componentes: se usan las clases `.btn`/`.link-btn` de `app.css`,
> `ModalDialog`/`ConfirmDialog`/`PromptDialog` para diálogos, y la utilidad CSS
> `.m-skeleton` para loading shimmer.

### 4.2 `components/` — shell y navegación

`CommandPalette`, `NotificationCenter`, `StatusBarGitHub`, `StatusBarTimers`,
`Login`, `SetupWizard`, `OnboardingTour`, `GoogleReconnectBanner`,
`UpdateToast`.

### 4.3 `components/` — notas y vault

`NoteCard`, `NoteEditor`, `NoteEditorContent`, `NoteEditorPreview`,
`NoteEditorToolbar`, `NoteExportMenu`, `NoteIconSettingsModal`,
`NoteLinkPicker`, `NoteShareModal`, `NoteTagsBar`, `NoteTitleRow`,
`NotesDeleteModal`, `NotesEditorPanel`, `NotesListBody`, `NotesOverlays`,
`NotesToolbar`, `TreeContextMenu`, `FolderPicker`. Vault-git y colaboración
(#768/#771): `CreateRepoModal`, `RepoPicker`, `VaultSyncStatus`,
`CollabPresence`.

### 4.4 `components/` — objetivos y gamificación

`GoalEditor`, `GoalEditorContent`, `GoalFilters`, `GoalFromEventModal`,
`GoalInbox`, `GoalList`, `GoalPropertiesPanel`, `GoalReviewFlow`, `GoalRow`,
`GoalStatsRail`, `GoalUpcoming`, `XPBar`, `Plant`, `AchievementCard`,
`ShareAchievementModal`, `DailyRecap`, `MoodWidget`, `MoodPicker`,
`SacredCalendar`.

### 4.5 `components/` — rachas

`StreakCreateModal`, `StreakHeatmap`, `StreakIcon`, `StreakListItem`,
`StreakListPanel`, `StreakStatsPanel`.

### 4.6 `components/` — secciones de ajustes

`SettingsPanel` (rail + deep-link), `SettingsSection` (marco común) y una
sección por dominio: `SettingsAccentColors`, `SettingsAdvanced`, `SettingsAI`,
`SettingsAppearance`, `SettingsApp`, `SettingsContacts`, `SettingsDesktop`,
`SettingsDeveloper`, `SettingsEditor`, `SettingsGithub`,
`SettingsGithubAdvanced`, `SettingsGmail`, `SettingsGoogle`,
`SettingsIntegrations`, `SettingsPalettes`, `SettingsServices`,
`SettingsSession`, `SettingsSpotify`, `SettingsStrava`, `SettingsVault`,
`SettingsVaultGit`, `SettingsVaultGitConditions`.

### 4.7 `components/` — módulos, widgets y otros

- **Módulos de visualización (home):** `Widget`, `CityModule`, `GalaxyModule`,
  `MountainModule`, `OrbitModule`
- **Widgets:** `GithubWidget`, `PomodoroWidget`, `WeatherWidget`, `TimeWidget`,
  `QuickCaptureWidget`
- **Grafo y skills:** `KnowledgeGraphForce`, `GraphQuickActions`,
  `GraphSettingsPanel`, `TopicClusters`, `SkillTree`
- **Otros dominios:** `ChatInterface` (AI), `FocusMode`, `ContactEditor`
  (contactos), `ScientificCalculator`

### 4.8 `components/analytics/` — dashboard de analytics

`AnalyticsDashboard` (contenedor) + tarjetas/charts: `ActivityBands`,
`ActivityClock`, `ChartCard`, `ChartTooltip`, `ConsistencyHeatmap`,
`GithubActivity`, `GithubLanguages`, `GithubPulse`, `GithubRepos`,
`GoalsOverview`, `GoalStates`, `InsightPanel`, `MoodProductivity`,
`PeriodCompare`, `ProductivityTrend`, `RecentDays`, `SeasonMatrix`,
`Sparkline`, `StreakPanel`, `WeekdayBars`, `WeeklyRhythm`, `XpSources`.

Referencia de estilo: el tratamiento de `.ac-card`/`.ad-rail` es el estándar de
paneles (ver 7.3).

### 4.9 `components/calendar/` — calendario de planificación

`PlanningCalendar`, `MonthGrid`, `TimeGrid`, `YearGrid`, `AgendaList`,
`CalendarToolbar`, `CalendarLayerToggles`, `DayBadges`, `DayDetailPanel`,
`DayItemCard`, `EventEditor`, `PlannerRail`, `LockedGoalsRail`.

### 4.10 `components/clock/` — relojes

`ClockDisplay` + variantes: `BinaryClock`, `CircularClock`, `DigitalClock`,
`FlipClock`, `MaterialClock`, `MinimalistClock`.

### 4.11 `components/contactos/` — contactos

`ContactAvatar`, `ContactDetail`, `ContactList`, `ContactsToolbar`
(+ `ContactEditor` en la raíz).

### 4.12 `components/gmail/` — cliente Gmail

`GmailSidebar`, `GmailMessageList`, `GmailMessageView` y compose:
`GmailComposeDialog`, `GmailComposeDock`, `GmailComposeForm`.

### 4.13 `components/goalDetail/` — detalle de objetivo

`GoalSettingsModal`, `FailPolicyPicker`, `TemporalityPicker`.

### 4.14 `components/goals/` — tabs de `/goals`

`NewGoalPanel`, `PlanningTab`, `EditorTab`, `HistoryTab`, `DeleteGoalDialog`,
`OrphanGoalsModal`.

### 4.15 `components/home/` — dashboard home

`ModuleCarousel`, `StatsRow`.

### 4.16 `components/ritual/` — ritual diario

`RitualTakeover` + pasos: `StepLaunch`, `StepChoose`, `StepSchedule`,
`StepCloseYesterday`, `StepEmpty`, `CloseDayControls`.

### 4.17 `components/spotify/` — integración Spotify

`NowPlayingCard`, `TopCharts`, `PlaylistGrid`, `RecentlyPlayed`,
`DashboardWidget`.

### 4.18 `components/strava/` — integración Strava

`StravaActivityCard`, `StravaActivityDetail`, `StravaRoutesList`,
`StravaStatsPanel`.

### 4.19 `components/streaks/` — detalle de rachas

`StreakDetailPanel`, `StreakDeleteDialog`.

### 4.20 `components/timers/` — timers y alarmas

`TimersPanel` (contenedor), `Panel`, `TimerLauncher`, `PresetChips`,
`TimeSpinBox`, `ProgressRing`, `AlarmsPanel`, `AlarmEditorModal`,
`StopwatchPanel`, `AlertOverlay`.

### 4.21 `components/__stubs__/` — stubs de test

`SettingsSectionStub`, `SettingsAIStub`, `SettingsIntegrationsStub`.
No se usan en la app; existen para tests/aislamiento.

---

## 5. Stores

Patrón principal: un archivo por dominio en `frontend/src/lib/stores/`, exporta
`writable`/`derived`/`readable` y funciones de carga/acción. Los componentes se
suscriben con `$store`. Los tests viven junto al store (`<name>.test.ts`).

### 5.0 Catálogo

| Store | Propósito |
|-------|-----------|
| `achievements.ts` | Logros desbloqueables |
| `appHeader.ts` | `appHeaderTabs`: tabs y controles trailing del header global por página |
| `chat.ts` | Estado del chat IA (`/ai`): mensajes, streaming, sugerencias |
| `clock.ts` | `now`/`currentTime`/`currentDate` para relojes y widgets |
| `commandPalette.ts` | Estado de la paleta de comandos |
| `connection.ts` | Estado online/offline (`navigator.onLine`) |
| `contacts.ts` | Contactos y estado de conexión Google |
| `focusMode.ts` | Focus Mode: sesión activa, reglas de filtrado |
| `gamification.ts` | XP, nivel, etapa de planta, stats globales |
| `github.ts` | Datos GitHub (widgets, status bar) |
| `goalContext.ts` | Contexto del objetivo activo en ejecución |
| `goalEditor.svelte.ts` | Estado del editor de objetivos (runes) |
| `googleSession.ts` | Vigilancia de la conexión Google: detecta grants expirados/revocados y activa `googleReconnectNeeded` (#2237) |
| `graph.ts` | Datos del grafo de tags/notas |
| `iconPicker.ts` | Factory de búsqueda/paginación del selector de iconos |
| `layout.ts` | Layout del sidebar/widgets del dashboard |
| `locale.ts` | Locale activo y formato i18n |
| `mood.ts` | Mood del día, historial y stats (`MoodWidget`/`MoodPicker`) |
| `notes.ts` | Lista de notas, nota actual, CRUD |
| `notesUi.ts` | Estado UI de `/notes`: búsqueda, carpetas del vault |
| `notifications.ts` | Cola de toasts/notificaciones UI |
| `offlineSync.ts` | Cola de cambios offline y remapeo de temp-ids |
| `onboarding.ts` | Tour/pasos de bienvenida |
| `pageSnapshots.ts` | Snapshots de scroll/state por ruta |
| `palettes.ts` | Paletas de colores, resolución y preview |
| `planningCalendar.ts` | Estado del calendario de planificación |
| `pomodoro.ts` | Temporizador Pomodoro global |
| `pwa.ts` | Prompt de instalación PWA |
| `ritual.ts` | Ritual diario (startup/cierre) |
| `ritualScheduleLock.ts` | Bloqueo de agenda durante el ritual |
| `routeCache.ts` | Caché TTL por ruta |
| `session.ts` | Tokens y estado de autenticación |
| `settings.ts` | Ajustes de usuario (tema, icon pack, `devMode`, …) |
| `setupWizard.ts` | Estado del asistente de configuración inicial |
| `shareAchievement.ts` | Modal de compartir logros/milestones |
| `sync.ts` | Estado de sincronización (WebSocket/vault) |
| `timers.ts` | Alarmas, timers y cronómetro |
| `ui.ts` | Estado UI global (toasts, modal, sidebar) |
| `usage.ts` | Eventos de uso (`page_view`, `feature_use`, sesiones) |
| `vaultGit.ts` | Estado de Vault Git Sync: link/pull/push/commit, broadcasts `vault.git.status` por WS (#769) |
| `vim.ts` | Modo Vim del editor |

### 5.1 gamification.ts

```typescript
totalXP: Writable<number>
globalLevel: Writable<number>
nextStageXP: Writable<number | null>
plantStage: Writable<number>

loadStats(): Promise<void>
pingActivity(): Promise<GamificationResult>
```

### 5.2 notes.ts

```typescript
notes: Writable<Note[]>
selectedNote: Writable<Note | null>
loading: Writable<boolean>

loadNotes(tag?: string): Promise<void>
getNote(id: number): Promise<Note>
createNote(data): Promise<Note>
updateNote(id, data): Promise<Note>
deleteNote(id): Promise<void>
```

### 5.3 pomodoro.ts

```typescript
running: Writable<boolean>
secondsLeft: Writable<number>
phase: Writable<'work' | 'shortBreak' | 'longBreak'>

startPomodoro(): void
stopPomodoro(): void
resetPomodoro(): void
```

### 5.4 settings.ts

Ajustes de usuario (colores de acento, icon pack, formato de reloj, opciones
del editor/vault, `devMode`). Persisten vía API de user-settings y/o
`localStorage` (`joidy-dev-mode` para Dev Mode).

---

## 6. API Client

### 6.1 Configuración

```typescript
// lib/api.ts
export const BASE = browser
  ? import.meta.env.VITE_API_URL || 'http://localhost:8000'
  : import.meta.env.VITE_INTERNAL_API_URL || import.meta.env.VITE_API_URL || 'http://localhost:8000'
```

El helper interno `req<T>(method, path, body?, opts?)` añade el token de sesión,
deduplica GETs en vuelo (`inflight`), refresca el access token vía
`/auth/refresh` ante 401, y soporta `{ silent: true }` para llamadas en
background. `apiWsUrl()` construye la URL del WebSocket.

### 6.2 Namespaces de `api`

`api` (`export const api = { … }`) agrupa métodos por dominio:

| Namespace | Dominio |
|-----------|---------|
| `auth` | login, refresh, registro |
| `notes` | CRUD de notas, tags de nota, backlinks |
| `tags` | tags y grafo de tags |
| `gamification` | stats, ping, historial, eventos |
| `achievements` | logros |
| `skills` | árbol de habilidades, sync |
| `goals` | CRUD de objetivos, complete, sub-recursos |
| `planning` | calendario de planificación |
| `personalStreaks` | rachas: CRUD, check-in, undo, freeze |
| `mood` | registro de mood |
| `gmail` | mensajes, send/modify, watch |
| `ai` | chat, classify, uso |
| `github` | integración GitHub (repos, issues, PRs) |
| `google` | integraciones Google (Calendar, Tasks, contacts) |
| `spotify` | OAuth, playback, top/recent |
| `calendarTasks` | Google Calendar + Tasks |
| `config` | configuración del backend |
| `stats` | estadísticas generales |
| `analytics` | datos del dashboard de analytics |
| `export` | URLs de export (markdown/html/zip) |
| `embeddings` | estado/reintentos de embeddings |
| `folders` | carpetas del vault |
| `upload` | subida de archivos |
| `userSettings` | ajustes de usuario persistidos |
| `push` | suscripciones push |
| `sync` | sincronización vault |
| `power` | estado del sistema (power) |
| `strava` | OAuth, actividades, rutas, stats |
| `contacts` | contactos |
| `ritual` | ritual diario |
| `focus` | Focus Mode: sesiones y reglas |

Consultar `lib/api.ts` para la firma exacta de cada método — es el archivo de
referencia canónico y cambia con frecuencia.

---

## 7. Estilos

### 7.1 Variables CSS

Definidas en `:root` en `app.css`: superficies (`--surface`, `--elevated`),
bordes (`--border`, `--border-light`), texto (`--text-primary/-secondary/-muted`),
feedback (`--success`, `--error`), radios (`--r`, `--r-full`), timings
(`--t-fast`, `--t-normal`, `--t-slow`) y easings (`--ease-out`), spacing
(`--s*`). Los valores concretos cambian por tema — no hardcodear hex en
componentes.

### 7.2 Temas

Tema oscuro/claro vía atributo `data-theme`; paletas gestionadas por
`stores/palettes.ts` y `SettingsPalettes`/`SettingsAccentColors`.

### 7.3 Estándar de bordes de panel

Paneles internos en **todas** las vistas:

```css
border: 1px solid var(--border);
border-radius: var(--r);
background: var(--surface);
```

- Prohibido hardcodear radios (`6px`, `10px`) en elementos con borde —
  lo enforces la regla ESLint `joidy/no-hardcoded-border-radius`
  (`frontend/eslint-rules/`). Excepciones: pills (`999px`/`var(--r-full)`),
  hairlines (≤3px), `%` y `em`.
- El body de cada vista usa `padding: var(--s3)` y nada más; los contenedores
  internos no añaden padding horizontal propio.
- Las líneas divisorias planas (`border-right`/`border-bottom` en un solo edge)
  son solo para el chrome del shell; los paneles interiores siempre van boxed.
- Los tabs de página viven en el header global vía `appHeaderTabs`, no en
  barras de header dentro de la página.

### 7.4 Sistema de motion (#1657)

Dos capas compartidas (extraídas de `components/analytics/`):

- **Transiciones Svelte** desde `$lib/utils/motion`: `enter`/`rise`,
  `popIn`, `dialogIn`, `drawerIn`, `growX`, `backdropIn`; `tweenNumber` para
  count-up imperativo (gemelo de `components/CountUp.svelte`).
- **Utilidades CSS** en `app.css` (sección "Motion system"): `.m-rise`,
  `.m-pop`, `.m-fade`, `.m-grow-x` con stagger vía `--m-i` /
  `staggerStyle(i)`; `.m-lift` hover; `.m-skeleton` shimmer.
- `staggerDelay(i, { step, max })` — 60ms por defecto, techo 360ms.
- `prefers-reduced-motion` se honra globalmente; los helpers devuelven
  `duration: 0` cuando aplica. Preferir `in:` sobre `transition:` en items de
  lista, y no usar entradas dentro de filas de `VirtualList`.

---

## 8. Scripts de npm

```json
{
  "dev": "vite dev",
  "build": "vite build",
  "preview": "vite preview",
  "test": "vitest",
  "test:run": "vitest run",
  "test:e2e": "playwright test",
  "test:e2e:ui": "playwright test --ui",
  "check": "svelte-kit sync && svelte-check --tsconfig ./tsconfig.json --fail-on-warnings",
  "check:watch": "svelte-kit sync && svelte-check --tsconfig ./tsconfig.json --watch",
  "lint": "node scripts/eslint-ratchet.js",
  "lint:fix": "eslint . --fix",
  "lint:update-baseline": "node scripts/eslint-ratchet.js --update",
  "postinstall": "svelte-kit sync"
}
```

> El gate de lint del CI es **solo eslint** (`npm run lint`). Prettier se
> eliminó (#1257): no reintroducirlo sin un plan de formato para todo el árbol.

---

## 9. Configuración de Desarrollo

### 9.1 Hot Reload

```yaml
# docker-compose.dev.yml
frontend:
  volumes:
    - ./frontend/src:/app/src
    - ./frontend/static:/app/static
```

### 9.2 Environment

```env
VITE_API_URL=http://localhost:8000
```

### 9.3 Dev Mode

`localStorage["joidy-dev-mode"]` (store `devMode` en `stores/settings.ts`),
conmutable desde Settings. Las páginas en desarrollo muestran
"En Construcción" salvo que Dev Mode esté ON.

---

## 10. Tipos de Datos

Las interfaces canónicas están en `lib/api.ts` (junto a los namespaces que las
usan). Ejemplos:

```typescript
interface Note {
  id: number
  title: string
  content: string
  source: string
  source_path: string | null
  tags: string[]
  created_at: string
  updated_at: string
}

interface PersonalStreak {
  id: number
  name: string
  icon: string
  current_streak: number
  longest_streak: number
  today_checked: boolean
  // …
}
```

---

## 11. Flujo de Datos

```
Usuario ──► Componente Svelte ──► Store ──► api.ts ──► Backend (FastAPI)
                │                   │
                ▼                   ▼
            UI reactiva ($store)   caché/localStorage/offlineSync
```

1. El usuario interactúa con un componente.
2. El componente invoca una función de un store (p. ej. `createNote`).
3. La función del store llama al namespace correspondiente de `api`.
4. Si la respuesta es OK, el store actualiza su `writable`.
5. Los componentes suscritos (`$notes`, …) se re-renderizan.
6. `routeCache`/`offlineSync`/`localStorage` reducen llamadas y soportan
   operación offline; `sync.ts`/WebSocket empuja actualizaciones.

---

## 12. Convenciones

- **Componentes**: PascalCase (`NoteEditor.svelte`), un componente por archivo;
  prefijos de dominio (`Note*`, `Goal*`, `Streak*`, `Settings*`) en la raíz,
  carpetas por feature para features grandes.
- **Stores**: camelCase (`notes.ts`), un dominio por archivo; `.svelte.ts` solo
  cuando el módulo usa runes (`goalEditor.svelte.ts`).
- **Rutas**: SvelteKit, carpetas con `+page.svelte`; endpoints con `+server.ts`.
- **Iconos** (#257, pack-reactive): importar **siempre** desde `$lib/icons`
  (`import { Search } from '$lib/icons'`) — nunca `lucide-svelte` directo, así
  el pack activo (Lucide/Phosphor) se respeta. Para nombres dinámicos desde
  datos: `<DynamicIcon name={iconName} />` o `<StreakIcon name={streak.icon} />`
  (fallback emoji). Nunca `DynamicIcon` con un literal estático.
  `lucideSet.gen.ts`/`phosphorSet.gen.ts`/`wrappers/` son **generados**: tras
  añadir un icono nuevo, `python3 frontend/scripts/generate_icon_sets.py`.
- **Estilos**: variables CSS de `app.css`; `<style scoped>` por componente;
  respetar el estándar de bordes (7.3) y el motion system (7.4).
- **Errores/logging**: `logger` (`$lib/utils/logger`) para consola;
  `showNotification` para mensajes UI.
- **Lint**: eslint únicamente (`npm run lint`); sin prettier.

---

## 13. Cómo agregar una nueva página

1. Crear `src/routes/<nombre>/+page.svelte`.
2. Si debe aparecer en el sidebar, añadir la entrada en `NAV_ITEM_DEFS` de
   `src/lib/services/navItems.ts` (`path`, `labelKey`, `icon`, `status`) y su
   `nav.<key>` en `locales/`.
3. Si necesita tabs/controles en el header, publicarlos con `appHeaderTabs`
   (`$lib/stores/appHeader`).
4. Crear/actualizar stores en `src/lib/stores/` si necesita estado global.
5. Actualizar la tabla de la sección 2.0 de este documento.
