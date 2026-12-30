<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { page } from '$app/state';
  import { dev } from '$app/env';
  import PomodoroWidget from '$lib/components/PomodoroWidget.svelte';
  import MoodWidget from '$lib/components/MoodWidget.svelte';
  import TimeWidget from '$lib/components/TimeWidget.svelte';
  import WeatherWidget from '$lib/components/WeatherWidget.svelte';
  import Widget from '$lib/components/Widget.svelte';
  import GithubWidget from '$lib/components/GithubWidget.svelte';
  import GithubReconnectBanner from '$lib/components/GithubReconnectBanner.svelte';
  import SpotifyWidget from '$lib/components/spotify/DashboardWidget.svelte';
  import DailyRecap from '$lib/components/DailyRecap.svelte';
  import ModuleCarousel from '$lib/components/home/ModuleCarousel.svelte';
  import StatsRow from '$lib/components/home/StatsRow.svelte';
  import { MODULES } from '$lib/components/home/modules';
  import { notes, loadNotes, notesLoadedOnce } from '$lib/stores/notes';
  import { dashboardLayout } from '$lib/stores/layout';
  import { accentColors, devMode } from '$lib/stores/settings';
  import { api } from '$lib/api';
  import {
    getGithubStatus,
    isGithubReauthError,
    reportGithubReauth,
  } from '$lib/stores/github';
  import {
    loadUserSettings,
    patchUserSettings,
    userSettingsHydrated,
  } from '$lib/utils/userSettings';
  import { captureSnapshot, getSnapshot } from '$lib/stores/pageSnapshots';
  import {
    readGithubCache,
    writeGithubCache,
    clearGithubCache,
    type GithubCache,
  } from '$lib/utils/githubCache';
  import { loadPref } from '$lib/utils/persistedState';

  import { logger } from '$lib/utils/logger';

  // ── Module carousel ────────────────────────────────────────────────────────
  // moduleIdx/slideDir live here (bound into ModuleCarousel) because the page
  // snapshots them and persists the selected moduleId in UserSettings.
  let moduleIdx = $state(0);
  let slideDir = $state(1);
  let modulePrefsReady = $state(false);

  // ── Data ───────────────────────────────────────────────────────────────────
  let githubConnected = $state(false);
  let githubLoading = $state(false);
  let githubIssues = $state<{ id: number; number: number; title: string; repo: string; url: string; state?: string }[]>([]);
  let githubPRs = $state<{ id: number; number: number; title: string; repo: string; url: string; state?: string; merged_at?: string | null }[]>([]);
  let repoColors = $state<Record<string, string>>({});
  let issueStats = $state({ open: 0, total: 0 });
  let prStats = $state({ open: 0, total: 0 });
  let ghFilter = $state('created');
  // #1497 — default to issues+open (less noise); persisted user prefs still
  // override these on mount below.
  let ghType = $state('issues');
  // #1164 — ghState/ghSearch viven aquí (no en el widget) para persistirlos
  // en UserSettings junto a ghFilter/ghType y que sobrevivan a salir/entrar.
  let ghState = $state('open');
  let ghSearch = $state('');
  let activityTab = $state<'github' | 'recent-notes'>('recent-notes');
  // #1095 — sin tope artificial de 9: el backend devuelve hasta 30 (per_page)
  const GH_FETCH_LIMIT = 30;

  // #1949 — true when the widget is painting cached data older than the TTL
  // (revalidating in the background, or the last fetch failed). The widget
  // surfaces it as a small dot so "last known data" is never mistaken for live.
  let ghDataStale = $state(false);

  function applyGithubCache(cache: GithubCache) {
    githubConnected = cache.connected;
    ghFilter = cache.filter || ghFilter;
    ghType = cache.type || ghType;
    githubIssues = Array.isArray(cache.issues) ? cache.issues : [];
    githubPRs = Array.isArray(cache.prs) ? cache.prs : [];
    issueStats = cache.issueStats || { open: 0, total: 0 };
    prStats = cache.prStats || { open: 0, total: 0 };
    repoColors = cache.repoColors || {};
  }

  // Generation counter: a stale response must never overwrite the state of
  // a newer filter selection (rapid clicks race otherwise), and the 15s
  // abort guarantee keeps githubLoading — and the filters — from sticking
  // if a request stalls behind a busy API (#1512 follow-up).
  let ghReqSeq = 0;

  // #2489 — a 428 re-auth is a known state (reconnect banner handles it),
  // not an error: warn once per mount instead of logging the raw error on
  // every failed call.
  let githubReauthWarned = false;
  function handleGithubCallError(e: unknown, label: string) {
    if (isGithubReauthError(e)) {
      reportGithubReauth();
      if (!githubReauthWarned) {
        githubReauthWarned = true;
        logger.warn(`${label} GitHub re-auth required (missing read:org scope)`);
      }
      return;
    }
    logger.error(label, e);
  }

  /** Returns true when fresh data was applied to the widget state — the
   * dashboard mount uses it to decide whether the cache timestamp may be
   * refreshed (#1949). */
  async function loadGitHubData(filter: string = 'created'): Promise<boolean> {
    if (!githubConnected) return false;
    const seq = ++ghReqSeq;
    const signal = AbortSignal.timeout(15_000);
    githubLoading = true;
    try {
      const [issuesRes, pullsRes] = await Promise.all([
        api.github.issues(filter, GH_FETCH_LIMIT, 'all', { signal, silent: true }),
        api.github.pulls(filter, GH_FETCH_LIMIT, 'all', { signal, silent: true }),
      ]);
      if (seq !== ghReqSeq) return false;
      githubIssues = issuesRes.issues || [];
      issueStats = issuesRes.stats || { open: 0, total: 0 };
      githubPRs = pullsRes.pulls || [];
      prStats = pullsRes.stats || { open: 0, total: 0 };
      ghDataStale = false;
      writeGithubCache({
        connected: githubConnected,
        filter,
        type: ghType,
        issues: githubIssues,
        prs: githubPRs,
        issueStats,
        prStats,
        repoColors,
        ts: Date.now(),
      });
      return true;
    } catch (e) {
      if (seq !== ghReqSeq) return false;
      handleGithubCallError(e, 'GitHub error:');
      // #1949 — keep the last known data on screen: a transient GitHub
      // outage or rate-limit must not blank the widget when cached data
      // (fresh or stale) is available. The stale dot stays lit until a
      // fetch succeeds.
      return false;
    } finally {
      if (seq === ghReqSeq) githubLoading = false;
    }
  }

  function setGhFilter(f: string) {
    ghFilter = f;
    loadGitHubData(f);
  }

  function setGhType(t: string) {
    // Purely presentational: loadGitHubData already fetches issues AND pulls,
    // so switching type must be instant — no refetch (#1512 follow-up).
    ghType = t;
  }

  // #1164 — persistir los filtros de GitHub (sin TTL, a diferencia del
  // cache de datos). #1764 — gate on remote hydration so restored
  // preferences are never overwritten by boot defaults.
  $effect(() => {
    if (!$userSettingsHydrated) return;
    patchUserSettings({
      dashboard: {
        githubFilter: ghFilter,
        githubType: ghType,
        githubState: ghState,
      },
    });
  });

  // ghSearch escribe por tecla — debounce como goals.editorSearch para no
  // serializar el blob completo de user-settings por keystroke (#1311).
  $effect(() => {
    const query = ghSearch;
    if (!$userSettingsHydrated) return;
    const timer = setTimeout(() => {
      patchUserSettings({ dashboard: { githubSearch: query } });
    }, 300);
    return () => clearTimeout(timer);
  });

  function setActivityTab(tab: 'github' | 'recent-notes') {
    activityTab = tab;
    if (!$userSettingsHydrated) return;
    patchUserSettings({ dashboard: { activityTab: tab } });
  }

  const recentNotes = $derived(
    [...$notes].sort((a, b) => {
      const dateA = new Date(a.updated_at || a.created_at).getTime();
      const dateB = new Date(b.updated_at || b.created_at).getTime();
      return dateB - dateA;
    })
  );

  /** Re-check GitHub connection status and reload data (used when the user
   *  connects/disconnects GitHub from the Settings panel). */
  async function refreshGithubFromEvent() {
    try {
      // The dispatcher (Settings panel) always force-refreshes the shared
      // status cache before emitting joidy:github-*, so this is a cache hit
      // with the fresh state — no extra request (#1545).
      const status = await getGithubStatus();
      githubConnected = status.connected;
      if (githubConnected) {
        const [reposRes] = await Promise.all([
          api.github.repos({ silent: true }),
          loadGitHubData(ghFilter),
        ]);
        repoColors = Object.fromEntries(
          (reposRes.repos || []).map((r) => [r.full_name, r.color || 'var(--accent)'])
        );
      } else {
        githubIssues = [];
        githubPRs = [];
        clearGithubCache();
        ghDataStale = false;
        activityTab = 'recent-notes';
      }
    } catch (e) {
      handleGithubCallError(e, 'GitHub refresh error:');
    }
  }

  let githubStatusChecked = false;
  let ttiMeasured = false;

  onMount(() => {
    if (typeof performance !== 'undefined') {
      performance.mark('dashboard-mount');
    }
    // #1949 — stale entries are painted too (flagged), not dropped: the
    // widget shows the last known issues/PRs while the refetch below runs.
    const cached = readGithubCache();
    if (cached) {
      applyGithubCache(cached.cache);
      ghDataStale = !cached.fresh;
    }

    const snap = getSnapshot('/');
    if (snap) {
      moduleIdx = snap.state.moduleIdx ?? 0;
      slideDir = snap.state.slideDir ?? 1;
    }

    const savedUserSettings = loadUserSettings();
    // Notes-list panel width, shared with the notes/streaks pages (#1673).
    const savedPanelWidth = loadPref<number | undefined>('notes', 'panelWidth', undefined, {
      isValid: (v) => Number.isFinite(Number(v)),
    });
    if (savedPanelWidth !== undefined) {
      panelWidth = Number(savedPanelWidth);
    }
    const savedActivityTab = savedUserSettings.dashboard?.activityTab;
    if (savedActivityTab) {
      activityTab = savedActivityTab;
    }
    // #1164 — restaurar filtros de GitHub guardados (después del cache de
    // datos: las prefs del usuario tienen prioridad sobre el cache TTL).
    const savedDash = savedUserSettings.dashboard;
    const savedModuleIdx = MODULES.findIndex((m) => m.id === savedDash?.moduleId);
    if (savedModuleIdx >= 0) moduleIdx = savedModuleIdx;
    if (savedDash?.githubFilter) ghFilter = savedDash.githubFilter;
    if (savedDash?.githubType) ghType = savedDash.githubType;
    if (savedDash?.githubState) ghState = savedDash.githubState;
    if (savedDash?.githubSearch !== undefined) ghSearch = savedDash.githubSearch;
    modulePrefsReady = true;

    // #1662 — deep-link from the status-bar GitHub pills:
    // /?activity=github&ghType=issues|prs&ghFilter=assigned&ghState=open.
    // Params win over persisted dashboard prefs and are consumed once.
    const ghParams = page.url.searchParams;
    if (ghParams.get('activity') === 'github') {
      activityTab = 'github';
    }
    const qpType = ghParams.get('ghType');
    if (qpType === 'issues' || qpType === 'prs' || qpType === 'all') ghType = qpType;
    const qpFilter = ghParams.get('ghFilter');
    if (qpFilter === 'assigned' || qpFilter === 'created') ghFilter = qpFilter;
    // A fresh cache was fetched with the OLD filter — if the URL overrides
    // it, the cached payload is for the wrong assignment scope and must be
    // refetched below instead of skipped.
    const ghFilterOverride =
      (qpFilter === 'assigned' || qpFilter === 'created') && qpFilter !== cached?.cache.filter;
    const qpState = ghParams.get('ghState');
    if (qpState === 'open' || qpState === 'closed' || qpState === 'merged' || qpState === 'all') {
      ghState = qpState;
    }
    if (ghParams.get('activity') || qpType || qpFilter || qpState) {
      const clean = new URL(page.url.href);
      for (const key of ['activity', 'ghType', 'ghFilter', 'ghState']) {
        clean.searchParams.delete(key);
      }
      window.history.replaceState(window.history.state, '', clean);
    }

    if (!$notesLoadedOnce) {
      loadNotes();
    }

    requestAnimationFrame(async () => {
      try {
        // Shared cached status — the always-mounted status bar probes the
        // same endpoint on load; this rides its result instead of firing a
        // second request (#1545).
        const status = await getGithubStatus();
        githubConnected = status.connected;
        if (githubConnected) {
          const needsFetch = !cached || !cached.fresh || ghFilterOverride;
          const [reposRes, fetched] = await Promise.all([
            api.github.repos({ silent: true }),
            needsFetch ? loadGitHubData(ghFilter) : Promise.resolve(true),
          ]);
          repoColors = Object.fromEntries(
            (reposRes.repos || []).map((r) => [r.full_name, r.color || 'var(--accent)'])
          );
          // #1949 — only stamp the cache when data was actually fetched (or a
          // fresh cache was deliberately kept): marking stale data as fresh
          // after a failed fetch would skip the next revalidation.
          if (!needsFetch || fetched) {
            writeGithubCache({
              connected: githubConnected,
              filter: ghFilter,
              type: ghType,
              issues: githubIssues,
              prs: githubPRs,
              issueStats,
              prStats,
              repoColors,
              ts: Date.now(),
            });
          }
          if (!savedActivityTab) {
            activityTab = 'github';
          }
        } else {
          clearGithubCache();
          ghDataStale = false;
          activityTab = 'recent-notes';
        }
      } catch (e) {
        handleGithubCallError(e, 'GitHub error:');
      } finally {
        githubStatusChecked = true;
      }
    });

    window.addEventListener('beforeunload', handleBeforeUnload);
    window.addEventListener('joidy:github-connected', refreshGithubFromEvent);
    window.addEventListener('joidy:github-disconnected', refreshGithubFromEvent);
  });

  // #1512, #2024 — without this, every SPA navigation back to `/` stacked
  // another listener set (beforeunload + github connect/disconnect).
  onDestroy(() => {
    window.removeEventListener('beforeunload', handleBeforeUnload);
    window.removeEventListener('joidy:github-connected', refreshGithubFromEvent);
    window.removeEventListener('joidy:github-disconnected', refreshGithubFromEvent);
  });

  function handleBeforeUnload() {
    const scrollEls = document.querySelectorAll('[id^="panel-"]');
    captureSnapshot(
      '/',
      { moduleIdx, slideDir },
      Array.from(scrollEls).map((el) => ({ id: el.id, scrollTop: (el as HTMLElement).scrollTop }))
    );
    window.removeEventListener('joidy:github-connected', refreshGithubFromEvent);
    window.removeEventListener('joidy:github-disconnected', refreshGithubFromEvent);
  }

  $effect(() => {
    if (modulePrefsReady && $userSettingsHydrated && MODULES[moduleIdx]) {
      patchUserSettings({
        dashboard: {
          moduleId: MODULES[moduleIdx].id,
        },
      });
    }
  });

  $effect(() => {
    if (!ttiMeasured && githubStatusChecked && $notesLoadedOnce) {
      ttiMeasured = true;
      if (typeof performance !== 'undefined') {
        performance.mark('dashboard-interactive');
        performance.measure('dashboard-tti', 'dashboard-mount', 'dashboard-interactive');
        const entry = performance.getEntriesByName('dashboard-tti').slice(-1)[0];
        if (entry) {
          try {
            if (typeof localStorage !== 'undefined') {
              localStorage.setItem('joidy_dashboard_tti_ms', Math.round(entry.duration).toString());
            }
          } catch {
            // Ignore storage failures
          }
          if (dev) {
            logger.info(`Dashboard TTI: ${Math.round(entry.duration)}ms`);
          }
        }
      }
    }
  });

  // Resizable panel synced with notes
  let panelWidth = $state(260);

</script>

{#snippet renderWidget(wid: string)}
  {#if wid === 'plant-carousel'}
    <ModuleCarousel bind:moduleIdx bind:slideDir />
  {:else if wid === 'stats-xp'}
    <StatsRow />
  {:else if wid === 'time-widget'}
    <TimeWidget />
  {:else if wid === 'weather-widget'}
    <WeatherWidget />
  {:else if wid === 'pomodoro'}
    <PomodoroWidget />
  {:else if wid === 'quick-capture'}
    <!-- Ignored if present in a persisted layout. -->
  {:else if wid === 'mood-tracker'}
    <MoodWidget />
  {:else if wid === 'recent-notes'}
    <!-- Ignored if present in a persisted layout. -->
  {:else if wid === 'github-issues'}
    <!-- #2489 — self-hides unless the status probe saw a 428 re-auth. -->
    <GithubReconnectBanner />
    <GithubWidget
      accentColor={$accentColors[1]}
      {githubConnected}
      {githubLoading}
      {ghDataStale}
      {githubIssues}
      {githubPRs}
      {repoColors}
      {issueStats}
      {prStats}
      {ghFilter}
      {ghType}
      bind:ghState
      bind:ghSearch
      onSetFilter={setGhFilter}
      onSetType={setGhType}
      activeTab={activityTab}
      onTabChange={setActivityTab}
      {recentNotes}
    />
  {:else if wid === 'spotify-now-playing'}
    <SpotifyWidget />
  {/if}
{/snippet}

<div class="dashboard" style="--panel-w: {panelWidth}px">
  <DailyRecap />

  <!-- ── Left panel ─────────────────────────────────────────────────────────── -->
  <!-- role=list: child <Widget> elements expose role=listitem (#1309) -->
  <section class="plant-section" role="list">
    {#each $dashboardLayout.left as wid, i (wid)}
      <Widget id={wid} index={i}>
        {@render renderWidget(wid)}
      </Widget>
    {/each}
  </section>

  <!-- ── Resize handle ─────────────────────────────────────────────────────── -->
  <div class="resize-handle static"></div>

  <!-- ── Right panel ────────────────────────────────────────────────────────── -->
  <section class="activity-section" role="list">
    {#each $dashboardLayout.right as wid, i (wid)}
      <!-- spotify-now-playing is dev-gated like the /spotify nav item (#1492) -->
      {#if wid !== 'spotify-now-playing' || $devMode}
        <Widget id={wid} index={i}>
          {@render renderWidget(wid)}
        </Widget>
      {/if}
    {/each}
  </section>
</div>

<style>
  /* ── Layout — identical to original ── */
  .dashboard {
    display: grid;
    grid-template-columns: var(--panel-w) 5px 1fr;
    height: 100%;
    position: relative;
  }

  /* ── Left panel — identical to original ── */
  .plant-section {
    display: flex;
    flex-direction: column;
    align-items: center;
    padding: var(--s4) var(--s5) var(--s4);
    gap: 10px;
    overflow: hidden;
    background: var(--bg);
  }

  /* Mobile: allow natural flow */
  @media (max-width: 768px) {
    .plant-section {
      overflow: visible;
      padding: var(--s3) var(--s3) var(--s4);
    }
    .activity-section {
      overflow: visible;
    }
  }

  /* ── Right panel — view-body spacing per the Panel Border Standard:
       boxed widget panels get --s3 breathing room and a uniform gap (#1670) ── */
  .activity-section {
    display: flex;
    flex-direction: column;
    overflow-y: auto;
    padding: var(--s3);
    gap: var(--s3);
  }

  /* #1095 — el widget de GitHub estira su contenedor para que el cuerpo
     (.github-body) pueda llenar el espacio disponible y hacer scroll */
  .activity-section :global(.widget:has(.github-body)) {
    display: flex;
    flex-direction: column;
    flex: 1 1 auto;
    min-height: 0;
  }
  .activity-section :global(.widget:has(.github-body) .widget-content) {
    display: flex;
    flex-direction: column;
    flex: 1 1 auto;
    min-height: 0;
  }
  /* #1670 — while the widget's filter popover is open it must escape the
     .widget clip (Widget.svelte sets overflow: hidden), otherwise short
     panels cut the menu off. */
  .activity-section :global(.widget:has(.gh-filter-menu)) {
    overflow: visible;
  }

  /* ── Responsive ── */

  /* Tablet — narrow the left panel and reduce gaps */
  @media (max-width: 1024px) {
    .dashboard {
      grid-template-columns: minmax(180px, 220px) 5px 1fr;
    }
    .plant-section {
      padding: var(--s3) var(--s4) var(--s3);
    }
  }

  @media (max-width: 768px) {
    .dashboard {
      grid-template-columns: 1fr;
      grid-template-rows: auto;
    }

    .plant-section {
      padding: var(--s3) var(--s3) var(--s2);
      gap: var(--s2);
      overflow: visible;
    }

    .resize-handle.static {
      display: none;
    }

    .activity-section {
      overflow: visible;
    }
  }

  @media (max-width: 480px) {
    .plant-section {
      padding: var(--s2);
    }
  }
</style>
