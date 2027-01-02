<script lang="ts">
  import '../app.css';
  // App-shell styles live in routes/layout.css (#1271) so the route component
  // stays under the ~800 LOC ceiling; imported after app.css to preserve the
  // cascade order the rules were written for.
  import './layout.css';
  import { browser } from '$app/env';
  import { page } from '$app/state';
  import { afterNavigate, beforeNavigate } from '$app/navigation';
  import { get } from 'svelte/store';
  import { resolve } from '$app/paths';
  import { onMount } from 'svelte';
  import { fade } from 'svelte/transition';
  import { rise, MOTION_DURATION } from '$lib/utils/motion';
  import { isOnline, wasOffline, initConnectionStore } from '$lib/stores/connection';
  import DynamicIcon from '$lib/components/DynamicIcon.svelte';
  import CommandPalette from '$lib/components/CommandPalette.svelte';
  import FocusMode from '$lib/components/FocusMode.svelte';
  import Toast from '$lib/components/Toast.svelte';
  import UpdateToast from '$lib/components/UpdateToast.svelte';
  import StatusBarGitHub from '$lib/components/StatusBarGitHub.svelte';
  import StatusBarTimers from '$lib/components/StatusBarTimers.svelte';
  import StickyNoteButton from '$lib/components/StickyNoteButton.svelte';
  import StickyNotePanel from '$lib/components/StickyNotePanel.svelte';
  import Login from '$lib/components/Login.svelte';
  import SetupWizard from '$lib/components/SetupWizard.svelte';
  import NotificationCenter from '$lib/components/NotificationCenter.svelte';
  import GoogleReconnectBanner from '$lib/components/GoogleReconnectBanner.svelte';
  import { initGoogleSessionWatch } from '$lib/stores/googleSession';
  import { initIntegrationHealthWatch } from '$lib/stores/integrationHealth';
  import { isAuthenticated } from '$lib/stores/session';
  import { appHeaderTabs } from '$lib/stores/appHeader';
  import {
    totalXP,
    globalLevel,
    xpToNextLevel,
    MAX_LEVEL,
    showNotification,
  } from '$lib/stores/gamification';
  import { initPomodoroSettings } from '$lib/stores/pomodoro';
  import { initTimersEngine } from '$lib/stores/timers';
  import {
    accentColors,
    activeIconPack,
    initTheme,
    devMode,
    themeMode,
  } from '$lib/stores/settings';
  import { initPalettes, syncPalettesFromSettings } from '$lib/stores/palettes';
  import {
    ensureUserSettingsHydrated,
    userSettingsHydrated,
  } from '$lib/utils/userSettings';
  import { initKeyboardNavigation } from '$lib/utils/keyboardNavigation';
  import { initPushNotifications } from '$lib/push';
  import { logger } from '$lib/utils/logger';
  import { onboarding } from '$lib/stores/onboarding';
  import {
    CloudDownload,
    RefreshCw,
    Settings,
    Share2,
    Sunrise,
    Target,
    TriangleAlert,
    X,
  } from '$lib/icons';
  import { initI18n } from '$lib/i18n';
  import { t } from 'svelte-i18n';
  import OnboardingTour from '$lib/components/OnboardingTour.svelte';
  import {
    setupWizardOpen,
    closeSetupWizard,
    maybeResumeSetupWizard,
  } from '$lib/stores/setupWizard';
  import { achievements } from '$lib/stores/achievements';
  import { syncStore } from '$lib/stores/sync';
  import { close as closeCommandPalette } from '$lib/stores/commandPalette';
  import ConflictResolutionModal from '$lib/components/ConflictResolutionModal.svelte';
  import RitualTakeover from '$lib/components/ritual/RitualTakeover.svelte';
  import CloseDayControls from '$lib/components/ritual/CloseDayControls.svelte';
  import {
    initRitualPolling,
    refreshRitual,
    requestStartup,
    ritualCloseAvailable,
    ritualDoStartupAvailable,
    ritualTakeoverOpen,
  } from '$lib/stores/ritual';

  import AlertOverlay from '$lib/components/timers/AlertOverlay.svelte';
  import { initOfflineSync } from '$lib/stores/offlineSync';
  import ShareAchievementModal from '$lib/components/ShareAchievementModal.svelte';
  import {
    initFocusModeConfig,
    startFocusMode,
    isActive as focusSessionActive,
    sessionMode as focusSessionMode,
    isFocusRouteAllowedNow,
    requestAbandon,
    recordDistraction,
    initFocusDistractionTracking,
  } from '$lib/stores/focusMode';
  import {
    initUsageTracking,
    trackPageView,
    trackSessionStart,
    trackSessionEnd,
  } from '$lib/stores/usage';
  import {
    chunkUpdateAvailable,
    initChunkErrorRecovery,
  } from '$lib/utils/chunkError';
  import {
    deferredPrompt,
    showInstallBanner,
    waitingWorker,
    showUpdateBanner,
    applyServiceWorkerUpdate,
  } from '$lib/stores/pwa';
  // Layout-owned services with explicit lifecycles (#1271): each init*()
  // call returns a cleanup invoked from the onMount teardown so HMR and
  // navigation cannot leak timers, listeners or sockets.
  import { currentTime, currentDate } from '$lib/stores/clock';
  import { buildNavItems, navItemVisible } from '$lib/services/navItems';
  import {
    initTodayDataPolling,
    refreshTodayData,
    todayProgress,
  } from '$lib/stores/todayProgress';
  import { onHeaderTabKeydown } from '$lib/services/headerTabs';
  import {
    initWebSocketClient,
    vaultSyncActive,
    vaultSyncPulse,
  } from '$lib/services/websocketClient';
  import {
    initFooterStats,
    pendingTasks,
    pendingStreaks,
    topStreak,
    displayStreak,
    streakTier,
    streakPillIcon,
  } from '$lib/services/footerStats';
  import { initGlobalErrorHandlers } from '$lib/services/globalErrors';
  import { initExternalLinkHandler } from '$lib/services/externalLinks';
  import { initPwaPrompts } from '$lib/services/pwaPrompts';
  import { initGlobalShortcuts } from '$lib/services/globalShortcuts';
  import {
    hasUnsharedMilestone,
    shareLevel,
  } from '$lib/services/levelShare';
  import {
    checkingSetup,
    needsSetup,
    setupCheckFailed,
    initSetupCheck,
    checkSetupStatus,
  } from '$lib/services/setupCheck';

  const { children }: { children?: import('svelte').Snippet } = $props();

  // Initialize i18n once — syncs svelte-i18n with the locale store (#370).
  initI18n();

  // Reactive so labels re-render when the locale changes. The visibility
  // predicate drops "Hoy" once the day resolved (#2520) — `dayResolved` is
  // fail-open (missing data or an unavailable ritual backend keeps it false),
  // so the tab never hides on gaps. Desktop rail and the mobile bottom bar
  // share this single list.
  const navItems = $derived(
    buildNavItems($t, (path) => navItemVisible(path, $todayProgress.dayResolved))
  );

  // Clock engine (#969): alarms must keep ticking wherever the user is in the
  // app. Only starts once authenticated — it pulls persisted alarms from the
  // API, which 401s (and force-logs-out) on the login screen otherwise.
  $effect(() => {
    if (browser && $isAuthenticated) initTimersEngine();
  });

  // Remote-backed UI preferences (#1764): hydrate the /user-settings blob
  // into the localStorage render cache before the app shell mounts, so
  // boot-time persistence effects cannot overwrite saved preferences with
  // defaults. Idempotent + non-blocking (settles on failure too).
  $effect(() => {
    if (browser && $isAuthenticated) void ensureUserSettingsHydrated();
  });
  // Palette boot uses the local render cache so the first paint is immediate;
  // once the remote ui-preferences blob has been reconciled, hot-apply the
  // authoritative palette instead of waiting for a reload or manual edit.
  let palettesSyncedAfterHydration = false;
  $effect(() => {
    if (!$isAuthenticated) palettesSyncedAfterHydration = false;
  });
  $effect(() => {
    if (
      browser &&
      $isAuthenticated &&
      $userSettingsHydrated &&
      !palettesSyncedAfterHydration
    ) {
      palettesSyncedAfterHydration = true;
      syncPalettesFromSettings();
    }
  });

  // The pomodoro stores initialize on mount for the login/setup screens too;
  // once the remote-backed blob has merged, re-read it so a fresher device
  // wins before any dependent mirror write or pomodoro UI renders (#1764).
  $effect(() => {
    if (browser && $isAuthenticated && $userSettingsHydrated) initPomodoroSettings();
  });

  // Daily Startup ritual lock (#1809): first read on init/login; refocus
  // polling is wired in onMount via initRitualPolling(). While the session
  // reports pending/in_progress only the takeover renders.
  $effect(() => {
    if (browser && $isAuthenticated) void refreshRitual();
  });

  // Day-state snapshot (#2520): the nav reads `dayResolved` on every route,
  // so the store needs a boot read before /today ever mounts — gated on auth
  // like the ritual read above. Focus/visibility/`streaks-updated` refresh
  // is wired in onMount via initTodayDataPolling().
  $effect(() => {
    if (browser && $isAuthenticated) void refreshTodayData();
  });

  // The palette must never navigate while the ritual takeover or the setup
  // wizard owns the screen — close it proactively when either engages.
  $effect(() => {
    if ($ritualTakeoverOpen || $setupWizardOpen) closeCommandPalette();
  });

  // Interrupted first-run resume (#1819): once the remote-backed settings
  // blob has hydrated, an `onboarding.pending` flag re-opens the wizard
  // overlay at its first unanswered step. One-shot per page load.
  $effect(() => {
    if (browser && $isAuthenticated && $userSettingsHydrated) maybeResumeSetupWizard();
  });

  // Push subscription sync (#1546): the push endpoints require auth, so
  // running this on the login screen 401s → forced logout + a spurious
  // "Sesión expirada" toast for anyone who once granted permission.
  $effect(() => {
    if (browser && $isAuthenticated) initPushNotifications();
  });

  // WebSocket + footer stats engines (#1927): both hit authenticated
  // endpoints, so starting them on the login screen floods the console —
  // the tokenless WS handshake 403s and the backoff loop re-spams every
  // few seconds, and the boot probes log one 401 per endpoint. Gated on
  // the session like every other engine above: login starts them, logout
  // tears them down via the effect cleanup.
  $effect(() => {
    if (!browser || !$isAuthenticated) return;
    // WebSocket client (#1271): socket + reconnect backoff + vault-sync
    // burst collapse; also wires the online/visibility reconnect hooks.
    const cleanupWs = initWebSocketClient();
    // Footer stats polling (#1271): 60s goals/streaks refresh loop +
    // focus / visibility / `joidy:streaks-updated` triggers.
    const cleanupFooterStats = initFooterStats();
    return () => {
      cleanupWs();
      cleanupFooterStats();
    };
  });

  // Track page views on route changes (foreground-only, debounced in the
  // store). This runs in afterNavigate — a legacy `$:` statement never
  // re-runs on $app/state changes, so SPA navigations were invisible (#1305).
  afterNavigate((nav) => {
    if ($isAuthenticated && nav.to?.url.pathname) {
      trackPageView(nav.to.url.pathname);
    }
  });

  // Focus Mode v2 navigation guard (#1912): while a session is active, any
  // navigation outside the session's route allowlist is cancelled, counted as
  // a `nav` distraction, and parked behind the explicit abandon confirmation
  // rendered inside the FocusMode overlay. Composition with the ritual lock
  // (#1809): the guard stands down whenever the takeover owns the shell — the
  // takeover already unmounts every navigable surface, so there is nothing to
  // double-guard. Widget-mode sessions (#2757) never gate navigation either —
  // the floating study card is meant to ride along while the user keeps using
  // the app.
  beforeNavigate((nav) => {
    if (!browser || !get(focusSessionActive) || get(ritualTakeoverOpen)) return;
    if (get(focusSessionMode) === 'widget') return;
    if (nav.willUnload) {
      // Hard navigation/tab close: no in-app confirm is possible — cancel()
      // surfaces the browser's native "leave site?" dialog instead.
      nav.cancel();
      return;
    }
    const toPath = nav.to?.url.pathname ?? null;
    if (toPath && isFocusRouteAllowedNow(toPath)) return;
    nav.cancel();
    requestAbandon(toPath);
    recordDistraction('nav', toPath ? { to: toPath } : undefined);
  });

  // Level-milestone share CTA (#1513): dashboard-only, driven by the
  // hasUnsharedMilestone store from levelShare.
  const showShareLevelCta = $derived(page.url.pathname === '/' && $hasUnsharedMilestone);
  const isSharedNoteRoute = $derived(page.url.pathname.startsWith('/shared/'));

  let mounted = $state(false);

  onMount(() => {
    mounted = true;

    // Setup-status probe with retry/backoff (#1459, #1488).
    const cleanupSetupCheck = initSetupCheck();

    accentColors.init();
    activeIconPack.init();
    themeMode.init();
    const cleanupTheme = initTheme();
    // Palette engine (#1820): resolves preset + theme (fixed/system/time/
    // weekday/rotate) and applies tokens. Runs after accentColors.init()
    // so legacy custom accent trios are detected before presets apply.
    const cleanupPalettes = initPalettes();
    initPomodoroSettings();
    initFocusModeConfig();
    // Focus Mode v2 (#1912): window blur/focus + tab-visibility distraction
    // tracking. Store-owned, lives for the app session like the other engines.
    const cleanupFocusTracking = initFocusDistractionTracking();
    const cleanupKeyboard = initKeyboardNavigation();
    onboarding.init();
    achievements.init();
    devMode.init();
    const cleanupConnection = initConnectionStore();
    const cleanupOfflineSync = initOfflineSync();
    // Google grant watch (#2237): detects connected → disconnected (Testing
    // consent refresh tokens die after ~7 days) and raises the reconnect
    // banner consumed by <GoogleReconnectBanner />. Session-gated internally
    // (#2686): inert on the login screen and public /shared/* pages, starts
    // on login, tears down on logout.
    const cleanupGoogleSession = initGoogleSessionWatch();
    // Integration health watch (#2515): holds the backend sweep's
    // per-provider snapshot, toasts once per degradation episode and feeds
    // the persistent disconnected indicators. Session-gated like the watch
    // above (#2686).
    const cleanupIntegrationHealth = initIntegrationHealthWatch();
    // Stale-chunk recovery (#1459): a deploy replaces hashed bundles while
    // open tabs still request the old ones — auto-reload once, then prompt.
    const cleanupChunkRecovery = initChunkErrorRecovery();

    // Internal usage tracking (#250) — only records while the app is in the
    // foreground. Starts a session on mount and ends it on cleanup.
    const cleanupUsage = initUsageTracking();

    // Ritual lock polling (#1809): re-reads /ritual/today on window focus and
    // tab-visible so completions on other devices unlock (or re-lock) here.
    const cleanupRitual = initRitualPolling();
    // "Hoy" tab lifecycle (#2520): re-reads the day-state snapshot on focus /
    // tab-visible / `joidy:streaks-updated` so the rail entry hides and
    // re-appears without a reload even when /today never mounts.
    const cleanupTodayData = initTodayDataPolling();
    if ($isAuthenticated) {
      trackSessionStart();
    }

    // First-use detection: start the onboarding tour for brand-new users.
    if ($isAuthenticated) {
      onboarding
        .shouldShowOnboarding()
        .then((show: boolean) => {
          if (show) onboarding.startTour();
        })
        .catch((e: unknown) => logger.warn('[layout] onboarding detection failed:', e));
    }

    // PWA prompts (#1271): service-worker registration + install/update
    // banner wiring.
    const cleanupPwa = initPwaPrompts();
    // Global error handlers (#1271): window.onerror + unhandledrejection →
    // unexpected-error toast (chunk-load errors excluded, owned by #1459).
    const cleanupGlobalErrors = initGlobalErrorHandlers();
    // Global shortcuts (#1271): Cmd/Ctrl+K palette toggle +
    // `joidy:open-settings` → /settings navigation.
    const cleanupGlobalShortcuts = initGlobalShortcuts();
    // Tauri desktop shell: external anchors open in the user's default
    // browser via tauri-plugin-opener. No-op in plain browser tabs.
    const cleanupExternalLinks = initExternalLinkHandler();

    return () => {
      cleanupPwa();
      cleanupGlobalErrors();
      cleanupGlobalShortcuts();
      cleanupExternalLinks();
      // Stop the setup-status retry chain (scheduled timers + any retry a
      // late in-flight response would trigger, #1488).
      cleanupSetupCheck();

      if (cleanupTheme) cleanupTheme();
      if (cleanupPalettes) cleanupPalettes();
      if (cleanupKeyboard) cleanupKeyboard();
      if (cleanupConnection) cleanupConnection();
      cleanupFocusTracking();
      cleanupRitual();
      cleanupTodayData();
      if (cleanupOfflineSync) cleanupOfflineSync();
      cleanupGoogleSession();
      cleanupIntegrationHealth();
      cleanupChunkRecovery();
      if (cleanupUsage) cleanupUsage();
      if ($isAuthenticated) {
        trackSessionEnd();
      }
      syncStore.stopPolling();
    };
  });

  // Connectivity feedback is a one-shot toast per transition, not a standing
  // pill: joidy is designed to run fully offline, so a persistent "you are
  // offline" banner is noise. The toast fires only on the true→false /
  // false→true edges (never on a cold load that is already offline), and the
  // wasOffline latch is still cleared for any consumer of the connection
  // store (#1305 latch semantics preserved).
  let prevOnline = $state<boolean | null>(null);
  $effect(() => {
    const online = $isOnline;
    if (prevOnline === null) {
      prevOnline = online;
      return;
    }
    if (prevOnline && !online) {
      showNotification($t('layout.offlineNotice'), 'info');
    } else if (!prevOnline && online) {
      showNotification($t('layout.onlineNotice'), 'success');
      wasOffline.set(false);
    }
    prevOnline = online;
  });
</script>

{#if !mounted || $checkingSetup}
  <!-- Real loading indicator during SSR or the setup check — the old empty
       div left a blank viewport on hung requests (#1459). -->
  <div class="boot-screen" role="status" aria-live="polite">
    <div class="boot-spinner" aria-hidden="true"></div>
    <span class="boot-text">{$t('layout.loading')}</span>
  </div>
{:else if $setupCheckFailed}
  <div class="boot-screen">
    <TriangleAlert size={28} color="var(--warning, #f59e0b)" />
    <span class="boot-text">{$t('layout.setupCheckFailed')}</span>
    <button class="btn btn-primary" onclick={checkSetupStatus}>{$t('common.retry')}</button>
  </div>
{:else if isSharedNoteRoute}
  {@render children?.()}
  <Toast />
{:else if $needsSetup}
  <SetupWizard />
  <Toast />
{:else if !$isAuthenticated}
  <Login />
  <Toast />
{:else if !$userSettingsHydrated}
  <!-- #1764 — hold the shell until remote-backed UI preferences are merged
       into the localStorage render cache; mounting earlier lets boot-time
       persistence effects write defaults over remotely-saved settings. -->
  <div class="boot-screen" role="status" aria-live="polite">
    <div class="boot-spinner" aria-hidden="true"></div>
    <span class="boot-text">{$t('layout.loading')}</span>
  </div>
{:else}
  {#if $ritualTakeoverOpen && $setupWizardOpen}
    <!-- Onboarding beats the ritual lock (#1819): an interrupted first-run /
         re-run wizard owns the screen — the lock stays engaged underneath
         and the takeover renders again as soon as the wizard closes. -->
    <SetupWizard mode="rerun" onClose={closeSetupWizard} />
    <Toast />
  {:else if $ritualTakeoverOpen}
    <!-- Ritual lock (#1809): the takeover replaces the ENTIRE app shell —
         sidebar, header tabs, status-bar actions, palette and the routed
         page are all unmounted, so no navigation is reachable by mouse,
         keyboard shortcut, command palette or direct URL. -->
    <RitualTakeover />
    <Toast />
  {:else}
  <div class="app-shell">
    <!-- Skip link: first tab stop on every route (#1268). The click handler
         moves focus explicitly because SPA hash navigation does not reliably
         focus the target. -->
    <a
      href="#main-content"
      class="skip-link"
      onclick={(e) => {
        e.preventDefault();
        document.getElementById('main-content')?.focus();
      }}>{$t('layout.skipToContent')}</a
    >

    <!-- Header -->
    <header class="app-header">
      <span class="logo mono">JOIDY</span>

      <!-- #1809/#1819 — persistent "Do Startup" entry: after a skip, or
           while the session is pending/in_progress with the startup lock
           disabled — until completed or day rollover. The ritual day
           actions stay hidden until the header is hovered/focused
           (see .header-ritual-actions in app.css). -->
      {#if $ritualDoStartupAvailable || $ritualCloseAvailable}
        <div class="header-ritual-actions">
          {#if $ritualDoStartupAvailable}
            <button
              type="button"
              class="btn btn-primary ritual-resume"
              onclick={() => requestStartup()}
            >
              <Sunrise size={13} />
              {$t('ritual.doStartup')}
            </button>
          {/if}

          <!-- #1813 — manual close stays reachable from every route once the
               Startup is completed/skipped; the component also owns confirm and
               end-of-day summary modals. -->
          <CloseDayControls />
        </div>
      {/if}

      {#if $appHeaderTabs}
        <div
          class="header-tabs"
          role="tablist"
          aria-label={$appHeaderTabs.label}
          tabindex={-1}
          onkeydown={onHeaderTabKeydown}
        >
          {#each $appHeaderTabs.tabs as tab (tab.id)}
            {const Icon = $derived(tab.icon)}
            {#if tab.href}
              <!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- tab.href is a dynamic route string; resolve() only accepts route literals -->
              <a class="header-tab" href={tab.href}>
                <Icon size={14} /><span class="header-tab-label">{tab.label}</span>
              </a>
            {:else}
              <button
                type="button"
                class={['header-tab', { active: $appHeaderTabs.activeId === tab.id }]}
                role="tab"
                aria-selected={$appHeaderTabs.activeId === tab.id}
                tabindex={$appHeaderTabs.activeId === tab.id ? 0 : -1}
                onclick={() => $appHeaderTabs?.onSelect(tab.id)}
              >
                <Icon size={14} /><span class="header-tab-label">{tab.label}</span>
                {#if tab.badge && tab.badge > 0}
                  <span class="header-tab-badge">{tab.badge}</span>
                {/if}
              </button>
            {/if}
          {/each}
        </div>
      {/if}

      {#if $showInstallBanner}
        <div class="pwa-banner" transition:fade={{ duration: MOTION_DURATION.fade }}>
          <CloudDownload size={13} />
          <span>{$t('pwa.installPrompt')}</span>
          <div class="pwa-actions">
            <button
              class="pwa-btn pwa-install"
              onclick={async () => {
                if ($deferredPrompt) {
                  $deferredPrompt.prompt();
                  const { outcome } = await $deferredPrompt.userChoice;
                  if (outcome === 'accepted') {
                    showInstallBanner.set(false);
                  }
                  deferredPrompt.set(null);
                }
              }}>{$t('common.install')}</button
            >
            <button
              class="pwa-btn pwa-dismiss"
              aria-label={$t('pwa.closeInstallNotice')}
              onclick={() => {
                showInstallBanner.set(false);
                localStorage.setItem('joidy-pwa-dismissed', 'true');
              }}
            >
              <X size={12} />
            </button>
          </div>
        </div>
      {/if}

      {#if !$appHeaderTabs}
        <div style="flex:1;"></div>
      {/if}

      {#if $appHeaderTabs?.trailing}
        <div class="header-trailing">
          {#each $appHeaderTabs.trailing as control, ci (ci)}
            {#if control.type === 'segmented'}
              <div class="segctl header-seg" role="group" aria-label={control.label}>
                {#each control.options as opt (opt.id)}
                  <button
                    type="button"
                    class={['segctl-btn', { active: control.activeId === opt.id }]}
                    aria-pressed={control.activeId === opt.id}
                    title={opt.title}
                    onclick={() => control.onSelect(opt.id)}>{opt.label}</button
                  >
                {/each}
              </div>
            {:else}
              {const ActionIcon = $derived(control.icon)}
              <button
                type="button"
                class={['header-action', { spinning: control.spinning }]}
                title={control.title}
                aria-label={control.title}
                disabled={control.disabled}
                onclick={control.onClick}
              >
                <ActionIcon size={14} />
              </button>
            {/if}
          {/each}
        </div>
      {/if}


      <!-- Vault sync indicator (#73) -->
      {#if $vaultSyncActive || $vaultSyncPulse}
        <div
          class={['vault-sync-indicator', { syncing: $vaultSyncActive, pulse: $vaultSyncPulse }]}
          transition:fade={{ duration: MOTION_DURATION.fade }}
          title={$t('sync.syncedFromVault', { values: { title: '' } }).trim() ||
            $t('sync.syncingVault')}
        >
          <RefreshCw size={12} />
          <span>{$vaultSyncActive ? $t('sync.syncingVault') : $t('sync.syncedVault')}</span>
        </div>
      {/if}


      <span
        class="mono header-xp"
      >
        <span>
          {$totalXP.toLocaleString()}
          <span style="font-size:10px; color: var(--text-muted);">
            {#if $xpToNextLevel !== null}
              {$t('gamification.xpToLevel', {
                values: {
                  xp: $xpToNextLevel.toLocaleString(),
                  level: Math.min($globalLevel + 1, MAX_LEVEL),
                },
              })}
            {:else}
              · {$t('gamification.maxLevel')}
            {/if}
          </span>
        </span>
        <span
          style="font-size:11px; color: var(--text-primary); background: var(--surface); border: 1px solid var(--border); padding: 2px 6px; border-radius: var(--r);"
          >{$t('common.level')} {$globalLevel}</span
        >
        {#if showShareLevelCta}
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
      </span>
      <!-- Notification center (#1900): bell + persistent history panel. -->
      <NotificationCenter />
      <button
        class="btn btn-ghost btn-icon"
        title={$t('common.settings')}
        aria-label={$t('common.settings')}
        data-tour="settings"
        style="color: var(--text-muted);"
        onclick={() => window.dispatchEvent(new CustomEvent('joidy:open-settings'))}
      >
        <Settings size={14} />
      </button>
    </header>

    <!-- Google session-expired reconnect (#2237): self-hides unless the
         grant watch saw a live connection drop. -->
    <GoogleReconnectBanner />

    <!-- Sidebar -->
    <nav class="app-sidebar">
      {#each navItems as { href, label, icon, status, pinned } (href)}
        {#if pinned && (status === 'ready' || $devMode)}
          <div class="nav-separator" aria-hidden="true"></div>
        {/if}
        {#if status === 'ready' || $devMode}
          {const active =
            $derived(page.url.pathname === href || (page.url.pathname.startsWith(href) && href !== '/'))}
          <!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- navItems[] hrefs are already wrapped in resolve() above -->
          <a {href}
            class={['nav-item', { active, 'nav-dev': status === 'dev', 'nav-placeholder': status === 'placeholder' }]}
            title={label}
            aria-current={active ? 'page' : undefined}
          >
            <DynamicIcon name={icon} size={16} />
            {#if status === 'dev'}
              <span class="nav-dev-dot" title={$t('status.requiresDevMode')}></span>
            {:else if status === 'placeholder'}
              <!-- No status badge for placeholder routes. -->
            {/if}
            <span class="tooltip">{label}</span>
          </a>
        {/if}
      {/each}
    </nav>

    <!-- Main content — keyed on the pathname so every route change replays
         the shared page-entrance beat (intro only; exits stay instant
         so two pages never overlap in the layout). -->
    {#key page.url.pathname}
      <main
        class="app-main"
        id="main-content"
        tabindex="-1"
        in:rise={{ y: 6 }}
      >
        {@render children?.()}
      </main>
    {/key}

    <!-- Status bar -->
    <footer class="app-statusbar">
      <!-- #2087 — the version is display-only text; the click-to-test-
           notifications easter egg only exists while dev mode is on. -->
      {#if $devMode}
        <button
          type="button"
          class="statusbar-version-btn"
          title={$t('layout.testNotification')}
          aria-label={$t('layout.testNotification')}
          onclick={() => {
            showNotification($t('layout.testNotifInfo'), 'info');
            // intentional: one-shots target the notification store, not
            // component state — safe to outlive the layout (#1003)
            setTimeout(() => showNotification($t('layout.testNotifSuccess'), 'success'), 600);
            setTimeout(() => showNotification($t('layout.testNotifLevel'), 'level'), 1200);
          }}>joidy v{__APP_VERSION__}{#if __GIT_SHA__}&nbsp;<span class="mono">({__GIT_SHA__})</span>{/if}</button
        >
      {:else}
        <span class="statusbar-version">joidy v{__APP_VERSION__}</span>
      {/if}

      <!-- #1662 — every status-bar pill is a real link: nothing in the
           footer stays dead. Each lands on its canonical view. -->
      <div class="status-live" role="group" aria-label={$t('layout.currentStatus')}>
        <a
          href={resolve('/timers')}
          class="status-pill status-time mono status-nav"
          title={$t('layout.openTimers')}
          aria-label="{$currentTime} — {$t('layout.openTimers')}">{$currentTime}</a
        >
        <a
          href={resolve('/calendar')}
          class="status-pill status-date status-nav"
          title={$t('layout.openCalendar')}
          aria-label="{$currentDate} — {$t('layout.openCalendar')}">{$currentDate}</a
        >
        <a
          href={resolve('/goals')}
          class={['status-pill status-tasks status-nav', { 'has-pending': $pendingTasks > 0, 'is-completed': $pendingTasks === 0 }]}
          title={$t('layout.openTasks')}
          aria-label="{$pendingTasks} {$t('common.tasks')} — {$t('layout.openTasks')}"
          >{$pendingTasks} {$t('common.tasks')}</a
        >
        <a
          href="{resolve('/streaks')}{$topStreak ? `?streak=${$topStreak.id}` : ''}"
          class={[['status-pill status-streak status-nav tier-', $streakTier].join(''), { 'has-pending': $pendingStreaks > 0 }]}
          title={$t('layout.openStreaks')}
          aria-label="{$t('status.streakDays', {
            values: { days: $displayStreak },
          })}{$pendingStreaks > 0
            ? ` — ${$t('status.pendingStreaks')}: ${$pendingStreaks}`
            : ''} — {$t('layout.openStreaks')}"
        >
          <DynamicIcon name={$streakPillIcon.name} size={$streakPillIcon.size} />
          <span class="streak-days">{$displayStreak}</span>
          {#if $pendingStreaks > 0}
            <!-- Corner notification badge: the count is NOT part of the
                 streak readout — floating it off the pill edge (unread-count
                 pattern) keeps "42" = days and "3" = pending check-ins
                 unambiguous. -->
            <span
              class="streak-pending-badge"
              title={$t('layout.pendingStreaksToday', {
                values: { count: $pendingStreaks },
              })}
              >{$pendingStreaks}</span
            >
          {/if}
        </a>
      </div>

      <!-- Spacer: keeps the right cluster (GitHub widget, pomodoro, focus)
           pinned to the right edge regardless of $appHeaderTabs — the header
           tabs render in <header>, never inside the statusbar (#1656) -->
      <div style="flex:1;"></div>

      <!-- Assigned GitHub PRs / Issues (#792) -->
      <StatusBarGitHub />

      <!-- Live timers/stopwatch/alarm/pomodoro widget (#1661, #2485) -->
      <StatusBarTimers />

      <!-- Sticky quick-capture note (#2468): toggles the floating scratch pad. -->
      <StickyNoteButton />

      <!-- Focus Mode trigger -->
      <button
        class="mini-focus-btn"
        onclick={() => startFocusMode()}
        aria-label={$t('home.startFocusMode')}
        title={$t('home.focusMode')}
      >
        <Target size={14} />
      </button>
    </footer>
  </div>

  <CommandPalette />
  <FocusMode />
  <Toast />
  <!-- Sticky quick-capture note panel (#2468): fixed above the statusbar,
       mounted top-level so it stays usable when the footer is hidden on
       narrow viewports. -->
  <StickyNotePanel />
  <!-- Full-screen clock alert (#1663): the engine is session-global, so the
       overlay must render from any route, not only /timers. -->
  <AlertOverlay />
  <OnboardingTour />
  <!-- Setup wizard re-run (#1819): Settings re-entry point + auto-resume of
       a first-run interrupted after the core setup POST. -->
  {#if $setupWizardOpen}
    <SetupWizard mode="rerun" onClose={closeSetupWizard} />
  {/if}
  <ConflictResolutionModal />
  <ShareAchievementModal />
  {/if}
{/if}

<!-- Update notifications (#2087): the SW update CTA and the stale-chunk
     prompt (#1459) share one sticky stack anchored bottom-left, above the
     status bar. Top-level so they overlay every branch — boot screen, setup
     wizard, login and the app shell. Dismissal is session-only (in-memory
     store flags); a new waiting-SW event re-shows the update toast. -->
{#if ($showUpdateBanner && $waitingWorker) || $chunkUpdateAvailable}
  <div class="update-toast-stack">
    {#if $showUpdateBanner && $waitingWorker}
      <UpdateToast
        message={$t('pwa.updateAvailable')}
        actionLabel={$t('pwa.update')}
        onAction={() => applyServiceWorkerUpdate()}
        dismissLabel={$t('pwa.closeUpdateNotice')}
        onDismiss={() => showUpdateBanner.set(false)}
      />
    {/if}
    {#if $chunkUpdateAvailable}
      <UpdateToast
        role="alert"
        message={$t('pwa.staleChunk')}
        actionLabel={$t('common.reload')}
        onAction={() => window.location.reload()}
        dismissLabel={$t('common.close')}
        onDismiss={() => chunkUpdateAvailable.set(false)}
      />
    {/if}
  </div>
{/if}
