<script lang="ts">
  // /today (#1909) — single-screen "what do I need to do today?" dashboard:
  // ritual status + CTA, streak health with inline check-in, quick capture
  // and today's goals. The classic home launcher stays untouched — this is
  // an additional, zero-decision entry point.
  import { onMount, onDestroy } from 'svelte';
  import { SvelteSet } from 'svelte/reactivity';
  import { t } from 'svelte-i18n';
  import { resolve } from '$app/paths';
  import {
    Sunrise,
    Flame,
    PenLine,
    Target,
    RefreshCw,
    Check,
    Snowflake,
    AlertTriangle,
    CircleCheck,
    ArrowRight,
  } from '$lib/icons';
  import { api, type Goal, type PersonalStreak } from '$lib/api';
  import {
    refreshRitual,
    requestStartup,
    ritualDoStartupAvailable,
    ritualLoadState,
    ritualSession,
  } from '$lib/stores/ritual';
  import { appHeaderTabs } from '$lib/stores/appHeader';
  import QuickCaptureWidget from '$lib/components/QuickCaptureWidget.svelte';
  import StreakIcon from '$lib/components/StreakIcon.svelte';
  import { showNotification } from '$lib/stores/notifications';
  import { formatDate, localDayKey } from '$lib/utils/date';
  import { rise, staggerDelay, staggerStyle } from '$lib/utils/motion';
  import {
    selectTodayGoals,
    streakCheckinEnabled,
    streakHealth,
    todayStreaks,
  } from '$lib/utils/today';
  import { logger } from '$lib/utils/logger';

  let streaks = $state<PersonalStreak[]>([]);
  let goals = $state<Goal[]>([]);
  let assignmentIds = $state<number[]>([]);
  let loading = $state(true);
  let refreshing = $state(false);
  const checkingIn = new SvelteSet<number>();

  const eligibleStreaks = $derived(todayStreaks(streaks, Number.POSITIVE_INFINITY));
  const streakList = $derived(eligibleStreaks.slice(0, 5));
  const doneCount = $derived(eligibleStreaks.filter((s) => s.today_checked).length);
  const activeStreakCount = $derived(eligibleStreaks.length);
  const goalSelection = $derived(
    selectTodayGoals({
      goals,
      plan: $ritualSession?.session.plan ?? null,
      assignmentIds,
    })
  );

  // Page identity in the global app header + a refresh action; cleared on
  // unmount so the next route owns the strip.
  $effect(() => {
    appHeaderTabs.set({
      label: $t('today.title'),
      activeId: 'today',
      onSelect: () => {},
      tabs: [{ id: 'today', label: $t('today.title'), icon: Sunrise }],
      trailing: [
        {
          type: 'action',
          icon: RefreshCw,
          title: $t('today.refresh'),
          onClick: () => void load(),
          spinning: refreshing,
        },
      ],
    });
  });
  onDestroy(() => appHeaderTabs.set(null));

  async function load() {
    if (refreshing) return;
    refreshing = true;
    try {
      const assignmentsPromise = api.planning
        .getAssignments(localDayKey(new Date()))
        .then((res) => res.goal_ids)
        .catch((e) => {
          logger.warn('[today] planning assignments unavailable:', e);
          return [];
        });
      const [streaksRes, goalsRes, assignmentIdsRes] = await Promise.all([
        api.personalStreaks.list(),
        api.goals.list(0, 200),
        assignmentsPromise,
      ]);
      streaks = streaksRes;
      goals = goalsRes;
      assignmentIds = assignmentIdsRes;
    } catch (e) {
      logger.error('[today] load error:', e);
    } finally {
      loading = false;
      refreshing = false;
    }
  }

  function notifyStreaksUpdated() {
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new Event('joidy:streaks-updated'));
    }
  }

  async function checkin(id: number) {
    if (checkingIn.has(id)) return;
    checkingIn.add(id);
    try {
      // Local day key, never toISOString — the UTC date drifts a day near
      // midnight (#1306).
      const updated = await api.personalStreaks.checkin(id, {
        check_date: localDayKey(new Date()),
      });
      streaks = streaks.map((s) => (s.id === id ? updated : s));
      notifyStreaksUpdated();
    } catch (e) {
      logger.error('[today] checkin error:', e);
      showNotification($t('streaks.connectionError'), 'error');
    } finally {
      checkingIn.delete(id);
    }
  }

  onMount(() => {
    void load();
    // The store is already fed by the layout's focus polling; force one read
    // so the panel never renders a stale session from an earlier route.
    void refreshRitual();
  });
</script>

<svelte:head>
  <title>{$t('today.pageTitle')}</title>
</svelte:head>

<div class="today-page">
  <div class="today-grid">
    <!-- Ritual status (#1807) — graceful placeholder while the backend is
         absent (ritualLoadState 'unavailable'). -->
    <section class="panel card" aria-label={$t('today.ritual.title')} in:rise>
      <header class="panel-head">
        <span class="head-side head-left"></span>
        <span class="head-center">
          <Sunrise size={15} strokeWidth={1.8} />
          <h2>{$t('today.ritual.title')}</h2>
          <span class="head-meta today-date">{formatDate(new Date())}</span>
        </span>
        <span class="head-side head-right">
          {#if $ritualSession}
            <span class="ritual-badge" data-status={$ritualSession.session.startup_status}>
              {$t(`today.ritual.status.${$ritualSession.session.startup_status}`)}
            </span>
          {/if}
        </span>
      </header>

      {#if $ritualLoadState === 'unavailable'}
        <p class="muted">{$t('today.ritual.unavailable')}</p>
      {:else if !$ritualSession}
        <p class="muted">{$t('today.ritual.loading')}</p>
      {:else}
        {const s = $derived($ritualSession.session)}
        {#if s.closed_at}
          <p class="muted">{$t('today.ritual.closed')}</p>
        {:else if s.startup_status === 'completed'}
          <p class="muted">{$t('today.ritual.completed')}</p>
        {:else if s.startup_status === 'skipped'}
          <p class="muted">{$t('today.ritual.skipped')}</p>
        {:else}
          <p class="muted">{$t(`today.ritual.${s.startup_status}`)}</p>
        {/if}
        {#if $ritualDoStartupAvailable}
          <button type="button" class="btn btn-primary ritual-cta" onclick={() => requestStartup()}>
            <Sunrise size={14} />
            {$t('ritual.doStartup')}
          </button>
        {/if}
      {/if}
    </section>

    <!-- Streaks — at-risk / grace indication + inline check-in. -->
    <section class="panel card" aria-label={$t('today.streaks.title')} in:rise={{ delay: staggerDelay(1) }}>
      <header class="panel-head">
        <span class="head-side head-left">
          {#if activeStreakCount > 0}
            <span class="head-meta">{$t('streakList.todayProgress', { values: { done: doneCount, total: activeStreakCount } })}</span>
          {/if}
        </span>
        <span class="head-center">
          <Flame size={15} strokeWidth={1.8} />
          <h2>{$t('today.streaks.title')}</h2>
        </span>
        <span class="head-side head-right">
          <a class="head-link" href={resolve('/streaks')}>
            {$t('today.viewAll')}<ArrowRight size={12} />
          </a>
        </span>
      </header>

      {#if loading}
        <p class="muted">{$t('streakList.loading')}</p>
      {:else if streakList.length === 0}
        <p class="muted">{$t('today.streaks.empty')}</p>
      {:else}
        <ul class="streak-list">
          {#each streakList as s, i (s.id)}
            {const health = $derived(streakHealth(s))}
            <li class="streak-row m-rise" style={staggerStyle(i, { step: 40 })}>
              <StreakIcon name={s.icon || s.emoji} size={18} color={s.color || undefined} />
              <div class="streak-main">
                <span class="streak-name">{s.name}</span>
                <span class="streak-meta">
                  <Flame size={11} />{s.current_streak}
                </span>
              </div>
              <span class="health health-{health}">
                {#if health === 'healthy'}<CircleCheck size={12} />{/if}
                {#if health === 'grace'}<Snowflake size={12} />{/if}
                {#if health === 'at-risk'}<AlertTriangle size={12} />{/if}
                {$t(`today.streaks.health.${health}`)}
              </span>
              {#if streakCheckinEnabled(s)}
                <button
                  type="button"
                  class="checkin-btn"
                  disabled={checkingIn.has(s.id)}
                  onclick={() => checkin(s.id)}
                  aria-label={$t('today.streaks.checkInLabel', { values: { name: s.name } })}
                  title={$t('streaks.checkIn')}
                >
                  <Check size={14} />
                </button>
              {/if}
            </li>
          {/each}
        </ul>
      {/if}
    </section>

    <!-- Quick capture — inline note creation, no navigation (#1309 widget). -->
    <section class="panel card" aria-label={$t('today.capture.title')} in:rise={{ delay: staggerDelay(2) }}>
      <header class="panel-head">
        <span class="head-side head-left"></span>
        <span class="head-center">
          <PenLine size={15} strokeWidth={1.8} />
          <h2>{$t('today.capture.title')}</h2>
        </span>
        <span class="head-side head-right"></span>
      </header>
      <QuickCaptureWidget />
    </section>

    <!-- Today's goals — ritual plan first, planning assignments next,
         top active goals as the plain fallback. -->
    <section class="panel card" aria-label={$t('today.goals.title')} in:rise={{ delay: staggerDelay(3) }}>
      <header class="panel-head">
        <span class="head-side head-left">
          {#if goalSelection.goals.length > 0}
            <span class="head-meta">{$t(`today.goals.source.${goalSelection.source}`)}</span>
          {/if}
        </span>
        <span class="head-center">
          <Target size={15} strokeWidth={1.8} />
          <h2>{$t('today.goals.title')}</h2>
        </span>
        <span class="head-side head-right">
          <a class="head-link" href={resolve('/goals')}>
            {$t('today.viewAll')}<ArrowRight size={12} />
          </a>
        </span>
      </header>

      {#if loading}
        <p class="muted">{$t('streakList.loading')}</p>
      {:else if goalSelection.goals.length === 0}
        <p class="muted">{$t('today.goals.empty')}</p>
      {:else}
        <ul class="goal-list">
          {#each goalSelection.goals as g, i (g.id)}
            <li class="goal-row m-rise" style={staggerStyle(i, { step: 40 })}>
              {#if goalSelection.primaryGoalId === g.id}
                <span class="primary-badge">{$t('today.goals.primary')}</span>
              {/if}
              <span class="goal-title">{g.title}</span>
              {#if g.measurement_type !== 'BOOLEAN'}
                <span class="goal-pct">{Math.round(g.progress_pct)}%</span>
              {/if}
            </li>
          {/each}
        </ul>
      {/if}
    </section>
  </div>
</div>

<style>
  .today-page {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    padding: var(--s3);
    box-sizing: border-box;
    height: 100%;
    overflow-y: auto;
  }

  /* Mobile-first: single column; two balanced columns on wider screens.
     On desktop the 2×2 grid stretches to fill the whole viewport height so
     the dashboard uses the full screen instead of clustering at the top. */
  .today-grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: var(--s2);
    align-items: stretch;
  }
  @media (min-width: 900px) {
    .today-grid {
      flex: 1;
      min-height: 0;
      grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
      grid-template-rows: repeat(2, minmax(0, 1fr));
    }
  }

  .panel {
    padding: var(--s2) var(--s3);
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    min-width: 0;
    min-height: 0;
  }
  /* Three-zone header: side meta left, icon+title centered, actions right —
     the equal 1fr side tracks keep the title truly centered. */
  .panel-head {
    display: grid;
    grid-template-columns: 1fr auto 1fr;
    align-items: center;
    column-gap: var(--s2);
    color: var(--text-secondary);
  }
  .head-side {
    display: flex;
    align-items: center;
    gap: var(--s2);
    min-width: 0;
  }
  .head-left {
    justify-content: flex-start;
  }
  .head-right {
    justify-content: flex-end;
  }
  .head-center {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--s2);
    min-width: 0;
  }
  .panel-head h2 {
    margin: 0;
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.01em;
    color: var(--text-primary);
    white-space: nowrap;
  }
  .head-meta {
    font-size: 11px;
    color: var(--text-muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    min-width: 0;
  }
  .head-link {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 11px;
    color: var(--text-muted);
    text-decoration: none;
    white-space: nowrap;
  }
  .head-link:hover {
    color: var(--text-primary);
  }
  /* The date lives inside the ritual panel header — the standalone page
     header row is gone so the grid owns the full viewport height. */
  .today-date {
    font-weight: 400;
  }
  /* Quick capture fills its panel's remaining vertical space: the widget is
     content-sized by default, which left dead space under the textarea. */
  .panel :global(.quick-capture) {
    flex: 1;
    min-height: 0;
  }
  .panel :global(.quick-capture > textarea) {
    flex: 1;
    min-height: 44px;
    max-height: none;
  }
  .muted {
    margin: 0;
    font-size: 12px;
    color: var(--text-muted);
    line-height: 1.5;
  }

  .ritual-badge {
    font-size: 10px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    padding: 2px 7px;
    border-radius: var(--r);
    border: 1px solid var(--border);
    color: var(--text-muted);
  }
  .ritual-badge[data-status='completed'] {
    color: var(--xp, #8bc34a);
    border-color: var(--xp, #8bc34a);
  }
  .ritual-cta {
    align-self: flex-start;
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }

  .streak-list,
  .goal-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: var(--s1);
    flex: 1;
    min-height: 0;
    overflow-y: auto;
  }
  .streak-row,
  .goal-row {
    display: flex;
    align-items: center;
    gap: var(--s2);
    padding: var(--s1) var(--s2);
    border-radius: var(--r);
  }
  .streak-row:hover,
  .goal-row:hover {
    background: var(--hover);
  }
  .streak-main {
    display: flex;
    align-items: baseline;
    gap: var(--s2);
    min-width: 0;
    flex: 1;
  }
  .streak-name {
    font-size: 13px;
    color: var(--text-primary);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .streak-meta {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    font-size: 11px;
    color: var(--text-muted);
    flex-shrink: 0;
  }
  .health {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 10px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    flex-shrink: 0;
  }
  .health-healthy {
    color: var(--xp, #8bc34a);
  }
  .health-grace {
    color: var(--info, #64b5f6);
  }
  .health-at-risk {
    color: var(--warning, #f59e0b);
  }
  .checkin-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 26px;
    height: 26px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--text-secondary);
    cursor: pointer;
    flex-shrink: 0;
  }
  .checkin-btn:not(:disabled):hover {
    color: var(--xp, #8bc34a);
    border-color: var(--xp, #8bc34a);
  }
  .checkin-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .goal-title {
    font-size: 13px;
    color: var(--text-primary);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    min-width: 0;
  }
  .primary-badge {
    font-size: 10px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--xp, #8bc34a);
    flex-shrink: 0;
  }
  .goal-pct {
    margin-left: auto;
    font-size: 11px;
    color: var(--text-muted);
    flex-shrink: 0;
  }
</style>
