<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { goto } from '$app/navigation';
  import { page } from '$app/state';
  import { dev } from '$app/env';
  import { fly } from 'svelte/transition';
  import { ChevronLeft, ChevronRight } from '$lib/icons';
  import Plant from '$lib/components/Plant.svelte';
  import GalaxyModule from '$lib/components/GalaxyModule.svelte';
  import MountainModule from '$lib/components/MountainModule.svelte';
  import CityModule from '$lib/components/CityModule.svelte';
  import OrbitModule from '$lib/components/OrbitModule.svelte';
  import XPBar from '$lib/components/XPBar.svelte';
  import PomodoroWidget from '$lib/components/PomodoroWidget.svelte';
  import MoodWidget from '$lib/components/MoodWidget.svelte';
  import TimeWidget from '$lib/components/TimeWidget.svelte';
  import WeatherWidget from '$lib/components/WeatherWidget.svelte';
  import Widget from '$lib/components/Widget.svelte';
  import GithubWidget from '$lib/components/GithubWidget.svelte';
  import SpotifyWidget from '$lib/components/spotify/DashboardWidget.svelte';
  import DailyRecap from '$lib/components/DailyRecap.svelte';
  import {
    totalXP,
    currentStreak,
    lastActivity,
    nextStageXP,
    globalLevel,
  } from '$lib/stores/gamification';
  import { openShare } from '$lib/stores/shareAchievement';
  import { Share2 } from '$lib/icons';
  import { notes, loadNotes, notesLoadedOnce } from '$lib/stores/notes';
  import { dashboardLayout } from '$lib/stores/layout';
  import { accentColors, devMode } from '$lib/stores/settings';
  import { api } from '$lib/api';
  import { getGithubStatus } from '$lib/stores/github';
  import {
    loadUserSettings,
    patchUserSettings,
    userSettingsHydrated,
  } from '$lib/utils/userSettings';
  import { captureSnapshot, getSnapshot } from '$lib/stores/pageSnapshots';
  import { routeCache } from '$lib/stores/routeCache';
  import { loadPref, savePref } from '$lib/utils/persistedState';
  import { logger } from '$lib/utils/logger';
  import { t } from 'svelte-i18n';

  // ── Module carousel ────────────────────────────────────────────────────────
  // Labels are resolved via i18n at render time; `label` here is the i18n key suffix.
  const MODULES = [
    { id: 'planta', label: 'planta' },
    { id: 'galaxia', label: 'galaxia' },
    { id: 'montana', label: 'montana' },
    { id: 'ciudad', label: 'ciudad' },
    { id: 'orbita', label: 'orbita' },
  ];

  let moduleIdx = $state(0);
  let slideDir = $state(1);
  let modulePrefsReady = $state(false);
  // #1822 — dev-mode stage preview: force any module stage (0-6, incl. max)
  // without needing the XP. null = real progression.
  let previewStage = $state<number | null>(null);

  function prevModule() {
    slideDir = -1;
    moduleIdx = (moduleIdx - 1 + MODULES.length) % MODULES.length;
  }
  function nextModule() {
    slideDir = 1;
    moduleIdx = (moduleIdx + 1) % MODULES.length;
  }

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
  const GH_CACHE_KEY = 'joidy_github_cache_v2';
  const GH_CACHE_TTL_MS = 1000 * 60 * 10;

  type GithubCache = {
    connected: boolean;
    filter: string;
    type: string;
    issues: { id: number; number: number; title: string; repo: string; url: string; state?: string }[];
    prs: { id: number; number: number; title: string; repo: string; url: string; state?: string; merged_at?: string | null }[];
    issueStats: { open: number; total: number };
    prStats: { open: number; total: number };
    repoColors: Record<string, string>;
    ts: number;
  };

  function readGithubCache(): GithubCache | null {
    try {
      if (typeof localStorage === 'undefined') return null;
      const raw = localStorage.getItem(GH_CACHE_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw) as GithubCache;
      if (!parsed || typeof parsed !== 'object') return null;
      if (!isGithubCacheFresh(parsed)) {
        localStorage.removeItem(GH_CACHE_KEY);
        return null;
      }
      return parsed;
    } catch {
      return null;
    }
  }

  function writeGithubCache(cache: GithubCache) {
    try {
      if (typeof localStorage === 'undefined') return;
      localStorage.setItem(GH_CACHE_KEY, JSON.stringify(cache));
    } catch {
      // Ignore cache write failures (private mode, quota, etc.)
    }
  }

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

  function isGithubCacheFresh(cache: GithubCache) {
    return Date.now() - cache.ts < GH_CACHE_TTL_MS;
  }

  function clearGithubCache() {
    try {
      if (typeof localStorage === 'undefined') return;
      localStorage.removeItem(GH_CACHE_KEY);
    } catch {
      // Ignore clear failures
    }
  }

  // Generation counter: a stale response must never overwrite the state of
  // a newer filter selection (rapid clicks race otherwise), and the 15s
  // abort guarantee keeps githubLoading — and the filters — from sticking
  // if a request stalls behind a busy API (#1512 follow-up).
  let ghReqSeq = 0;

  async function loadGitHubData(filter: string = 'created') {
    if (!githubConnected) return;
    const seq = ++ghReqSeq;
    const signal = AbortSignal.timeout(15_000);
    githubLoading = true;
    try {
      const [issuesRes, pullsRes] = await Promise.all([
        api.github.issues(filter, GH_FETCH_LIMIT, 'all', { signal, silent: true }),
        api.github.pulls(filter, GH_FETCH_LIMIT, 'all', { signal, silent: true }),
      ]);
      if (seq !== ghReqSeq) return;
      githubIssues = issuesRes.issues || [];
      issueStats = issuesRes.stats || { open: 0, total: 0 };
      githubPRs = pullsRes.pulls || [];
      prStats = pullsRes.stats || { open: 0, total: 0 };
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
    } catch (e) {
      if (seq !== ghReqSeq) return;
      logger.error('GitHub error:', e);
      githubIssues = [];
      githubPRs = [];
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
          (reposRes.repos || []).map((r: any) => [r.full_name, r.color || 'var(--accent)'])
        );
      } else {
        githubIssues = [];
        githubPRs = [];
        clearGithubCache();
        activityTab = 'recent-notes';
      }
    } catch (e) {
      logger.error('GitHub refresh error:', e);
    }
  }

  const isWilted = $derived.by(() => {
    if (!$lastActivity) return false;
    const last = new Date($lastActivity);
    if (isNaN(last.getTime())) return false;
    return (Date.now() - last.getTime()) / 86400000 > 2;
  });

  let githubStatusChecked = false;
  let ttiMeasured = false;

  onMount(() => {
    if (typeof performance !== 'undefined') {
      performance.mark('dashboard-mount');
    }
    const cached = readGithubCache();
    if (cached) {
      applyGithubCache(cached);
    }

    const snap = getSnapshot('/');
    if (snap) {
      moduleIdx = snap.state.moduleIdx ?? 0;
      slideDir = snap.state.slideDir ?? 1;
    }

    const savedUserSettings = loadUserSettings();
    const savedNotesUi = savedUserSettings.notesUi;
    if (savedNotesUi?.panelWidth !== undefined) {
      panelWidth = Number(savedNotesUi.panelWidth);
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
      (qpFilter === 'assigned' || qpFilter === 'created') && qpFilter !== cached?.filter;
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
          const [reposRes] = await Promise.all([
            api.github.repos({ silent: true }),
            !cached || !isGithubCacheFresh(cached) || ghFilterOverride
              ? loadGitHubData(ghFilter)
              : Promise.resolve(),
          ]);
          repoColors = Object.fromEntries(
            (reposRes.repos || []).map((r: any) => [r.full_name, r.color || 'var(--accent)'])
          );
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
          if (!savedActivityTab) {
            activityTab = 'github';
          }
        } else {
          clearGithubCache();
          activityTab = 'recent-notes';
        }
      } catch (e) {
        logger.error('GitHub error:', e);
      } finally {
        githubStatusChecked = true;
      }
    });

    window.addEventListener('beforeunload', handleBeforeUnload);
    window.addEventListener('joidy:github-connected', refreshGithubFromEvent);
    window.addEventListener('joidy:github-disconnected', refreshGithubFromEvent);
  });

  // #1512 — without this, every SPA navigation back to `/` stacked another
  // listener pair and connect events re-fetched the GitHub fan-out N times.
  onDestroy(() => {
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

  // Widget renderers per panel
  function leftWidgets(layout: typeof $dashboardLayout) {
    return layout.left;
  }
  function rightWidgets(layout: typeof $dashboardLayout) {
    return layout.right;
  }

  // Resizable panel synced with notes
  let panelWidth = $state(260);

  // Responsive module size — smaller on narrow viewports
  let moduleSize = $state(160);
  function updateModuleSize() {
    if (typeof window === 'undefined') return;
    moduleSize = window.innerWidth <= 480 ? 110 : window.innerWidth <= 768 ? 130 : 160;
  }
  $effect(() => {
    if (typeof window === 'undefined') return;
    updateModuleSize();
    window.addEventListener('resize', updateModuleSize);
    return () => window.removeEventListener('resize', updateModuleSize);
  });

  // Level milestones that warrant a shareable achievement card.
  const LEVEL_MILESTONES = [10, 25, 50, 75, 100];
  // #1513 follow-up — keep the share CTA visible for the highest milestone the
  // user has reached until it is shared once (device-level pref, #1673 utils).
  let lastSharedMilestone = $state(
    loadPref<number>('dashboard', 'sharedLevelMilestone', 0, {
      isValid: (v) => typeof v === 'number' && v >= 0,
    })
  );
  const highestMilestoneReached = $derived(
    LEVEL_MILESTONES.reduce((max, m) => ($globalLevel >= m ? m : max), 0)
  );
  const hasUnsharedMilestone = $derived(highestMilestoneReached > lastSharedMilestone);

  function shareLevel() {
    lastSharedMilestone = highestMilestoneReached;
    savePref('dashboard', 'sharedLevelMilestone', lastSharedMilestone);
    openShare({
      title: $t('home.levelReached'),
      icon: 'TrendingUp',
      value: `NVL ${$globalLevel}`,
      subtitle: `${$totalXP.toLocaleString()} XP`,
      color: 'var(--xp)',
    });
  }
</script>

{#snippet renderWidget(wid: string)}
  {#if wid === 'plant-carousel'}
    <div class="widget-centered">
      <div class="module-nav">
        <button
          class="nav-arrow"
          onclick={prevModule}
          title={$t('common.previous')}
          aria-label={$t('common.previous')}><ChevronLeft size={14} /></button
        >
        <span class="module-label mono"
          >{$t(`home.modules.${MODULES[moduleIdx].label}`).toUpperCase()}</span
        >
        <button
          class="nav-arrow"
          onclick={nextModule}
          title={$t('common.next')}
          aria-label={$t('common.next')}><ChevronRight size={14} /></button
        >
      </div>
      <div class="module-viewport">
        {#key moduleIdx}
          <div class="module-slide" in:fly={{ x: slideDir * 40, duration: 220, opacity: 0 }}>
            {#if MODULES[moduleIdx].id === 'planta'}
              <Plant size={moduleSize} wilted={isWilted} {previewStage} />
            {:else if MODULES[moduleIdx].id === 'galaxia'}
              <GalaxyModule size={moduleSize} {previewStage} />
            {:else if MODULES[moduleIdx].id === 'montana'}
              <MountainModule size={moduleSize} {previewStage} />
            {:else if MODULES[moduleIdx].id === 'ciudad'}
              <CityModule size={moduleSize} {previewStage} />
            {:else if MODULES[moduleIdx].id === 'orbita'}
              <OrbitModule size={moduleSize} {previewStage} />
            {/if}
          </div>
        {/key}
      </div>
      <div class="module-dots">
        {#each MODULES as _, idx (idx)}
          <button
            class="dot"
            class:active={idx === moduleIdx}
            onclick={() => {
              slideDir = idx > moduleIdx ? 1 : -1;
              moduleIdx = idx;
            }}
            aria-label={$t(`home.modules.${MODULES[idx].label}`)}
          ></button>
        {/each}
      </div>
      {#if $devMode}
        <!-- #1822 — dev-only stage preview, incl. the max stage (6) -->
        <div class="stage-preview">
          <span class="stage-preview-label mono">{$t('home.stagePreview')}</span>
          {#each [0, 1, 2, 3, 4, 5, 6] as s (s)}
            <button
              class="stage-btn mono"
              class:active={previewStage === s}
              onclick={() => (previewStage = previewStage === s ? null : s)}
              aria-label={$t('home.stagePreviewLabel', { values: { n: s } })}
              title={$t('home.stagePreviewLabel', { values: { n: s } })}
            >{s}</button>
          {/each}
        </div>
      {/if}
    </div>
  {:else if wid === 'stats-xp'}
    <div class="widget-centered">
      <div class="stats-row">
        <div class="stat">
          <span class="stat-value mono">{$currentStreak}</span>
          <span class="stat-label label">{$t('home.days')}</span>
        </div>
        <div class="stat-divider"></div>
        <div class="stat">
          {#if $nextStageXP}
            <span class="stat-value mono">{$totalXP.toLocaleString()}</span>
            <span class="stat-label label">{$t('home.xp')}</span>
          {:else}
            <span class="stat-value mono" style="color: var(--text-primary);">MAX</span>
            <span class="stat-label label">{$t('home.xp')}</span>
          {/if}
        </div>
        <div class="stat-divider"></div>
        <div class="stat">
          <span class="stat-value mono">{$notes.length}</span>
          <span class="stat-label label">{$t('home.notes')}</span>
        </div>
      </div>
      {#if hasUnsharedMilestone}
        <button
          class="level-share-btn"
          onclick={shareLevel}
          title={$t('home.shareLevel')}
          aria-label="{$t('home.shareLevel')} {$globalLevel}"
        >
          <Share2 size={11} />
          <span>{$t('home.shareLevel')}</span>
        </button>
      {/if}
    </div>
  {:else if wid === 'time-widget'}
    <TimeWidget />
  {:else if wid === 'weather-widget'}
    <WeatherWidget />
  {:else if wid === 'pomodoro'}
    <PomodoroWidget />
  {:else if wid === 'quick-capture'}
    <!-- quick-capture widget moved to notes page -->
  {:else if wid === 'mood-tracker'}
    <MoodWidget />
  {:else if wid === 'recent-notes'}
    <!-- recent-notes widget removed from dashboard per user request -->
  {:else if wid === 'github-issues'}
    <GithubWidget
      accentColor={$accentColors[1]}
      {githubConnected}
      {githubLoading}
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

  /* ── Module navigation ── */
  .module-nav {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
    justify-content: center;
  }

  .module-label {
    font-size: 10px;
    color: var(--text-muted);
    letter-spacing: 0.1em;
    min-width: 80px;
    text-align: center;
  }

  .nav-arrow {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 24px;
    height: 24px;
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    cursor: pointer;
    transition: all var(--t-fast);
    flex-shrink: 0;
  }
  .nav-arrow:hover {
    border-color: var(--text-muted);
    color: var(--text-secondary);
  }
  .nav-arrow:active {
    transform: scale(0.93);
  }

  .module-viewport {
    width: 170px;
    height: 170px;
    position: relative;
    overflow: hidden;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .module-slide {
    position: absolute;
    inset: 0;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .module-dots {
    display: flex;
    gap: 6px;
    align-items: center;
  }

  .dot {
    width: 5px;
    height: 5px;
    border-radius: 50%;
    background: color-mix(in srgb, var(--text-primary) 20%, transparent);
    border: none;
    padding: 0;
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .dot.active {
    background: var(--text-secondary);
    width: 14px;
    border-radius: 3px;
  }

  /* #1822 — dev-mode stage preview row */
  .stage-preview {
    display: flex;
    align-items: center;
    gap: 4px;
  }

  .stage-preview-label {
    font-size: 8px;
    color: var(--text-muted);
    letter-spacing: 0.08em;
    margin-right: 2px;
    text-transform: uppercase;
  }

  .stage-btn {
    width: 16px;
    height: 16px;
    display: flex;
    align-items: center;
    justify-content: center;
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    font-size: 8px;
    padding: 0;
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .stage-btn:hover {
    border-color: var(--text-muted);
    color: var(--text-secondary);
  }
  .stage-btn.active {
    border-color: var(--text-secondary);
    color: var(--text-primary);
  }


  .widget-centered {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 10px 0;
  }


  .stats-row {
    display: flex;
    align-items: center;
    gap: var(--s4);
    width: 100%;
    max-width: 240px;
  }

  .level-share-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 3px 8px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: transparent;
    color: var(--text-muted);
    font-size: 10px;
    font-family: var(--font-sans);
    cursor: pointer;
    transition: all var(--t-fast);
  }

  .level-share-btn:hover {
    border-color: var(--xp);
    color: var(--xp);
  }

  .stat {
    display: flex;
    flex-direction: column;
    align-items: center;
    flex: 1;
    gap: 2px;
  }
  .stat-value {
    font-size: 20px;
    font-weight: 300;
    color: var(--text-primary);
    line-height: 1;
  }
  .stat-divider {
    width: 1px;
    height: 32px;
    background: var(--border);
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
    .module-viewport {
      width: 140px;
      height: 140px;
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

    .stats-row {
      gap: var(--s2);
      max-width: 100%;
    }

    .stat-value {
      font-size: 16px;
    }

    .stat-divider {
      height: 24px;
    }

    .module-viewport {
      width: 130px;
      height: 130px;
    }
  }

  @media (max-width: 480px) {
    .plant-section {
      padding: var(--s2);
    }

    .stats-row {
      gap: var(--s1);
    }

    .stat-value {
      font-size: 14px;
    }

    .module-viewport {
      width: 110px;
      height: 110px;
    }

    .module-label {
      min-width: 60px;
      font-size: 9px;
    }
  }
</style>
