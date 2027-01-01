<script lang="ts">
  // /today (#1909 → day-state machine #2519) — a day checklist that drains:
  // each section resolves, unmounts and the grid reflows around what is left;
  // quick capture demotes to a compact bar once it is the only unresolved
  // section, and a fully closed + drained day yields to the completion state.
  // All state comes from `todayProgress` (the contract nav visibility #2520
  // consumes); derivation lives in `$lib/utils/today.ts`.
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
    PartyPopper,
  } from '$lib/icons';
  import { api, type ApiRequestError, type Goal } from '$lib/api';
  import {
    applyRitualSession,
    refreshRitual,
    requestStartup,
    ritualDoStartupAvailable,
    ritualLoadState,
    ritualSession,
  } from '$lib/stores/ritual';
  import {
    applyGoalUpdate,
    applyStreakUpdate,
    markDayChecksUnsupported,
    markGoalChecked,
    markGoalUnchecked,
    refreshTodayData,
    todayData,
    todayProgress,
  } from '$lib/stores/todayProgress';
  import { appHeaderTabs } from '$lib/stores/appHeader';
  import QuickCaptureWidget from '$lib/components/QuickCaptureWidget.svelte';
  import StreakIcon from '$lib/components/StreakIcon.svelte';
  import { showNotification } from '$lib/stores/notifications';
  import { formatDate, localDayKey } from '$lib/utils/date';
  import { popIn, rise, staggerDelay, staggerStyle } from '$lib/utils/motion';
  import {
    selectTodayGoals,
    streakCheckinEnabled,
    streakHealth,
    todayStreaks,
  } from '$lib/utils/today';
  import { logger } from '$lib/utils/logger';

  let loading = $state(true);
  let refreshing = $state(false);
  let skipping = $state(false);
  const checkingIn = new SvelteSet<number>();
  const checkingGoals = new SvelteSet<number>();

  const progress = $derived($todayProgress);
  const data = $derived($todayData);
  const eligibleStreaks = $derived(
    todayStreaks(data?.streaks ?? [], Number.POSITIVE_INFINITY)
  );
  const streakList = $derived(eligibleStreaks.slice(0, 5));
  const goalSelection = $derived(
    selectTodayGoals({
      goals: data?.goals ?? [],
      plan: $ritualSession?.session.plan ?? null,
      assignmentIds: data?.assignmentIds ?? [],
    })
  );
  const checkedGoals = $derived(new Set(data?.checkedGoalIds ?? []));
  const goalChecksSupported = $derived(data?.dayChecksSupported === true);

  // ── Panel lifecycle — a <section> renders only while its state is
  // unresolved; resolved sections unmount and the grid reflows. Totals of 0
  // keep the streaks/goals panels mounted as empty-state hints.
  const ritualResolved = $derived(progress.ritual !== 'pending');
  const streaksResolved = $derived(progress.streaksDone >= progress.streaksTotal);
  const goalsResolved = $derived(progress.goalsDone >= progress.goalsTotal);
  const ritualPanelVisible = $derived($ritualLoadState !== 'ready' || !ritualResolved);
  const streaksPanelVisible = $derived(progress.streaksTotal === 0 || !streaksResolved);
  const goalsPanelVisible = $derived(progress.goalsTotal === 0 || !goalsResolved);
  // Quick capture demotion: full panel while any section is still pending;
  // once it is the ONLY unresolved section it shrinks to a single-row bar;
  // `dayResolved` removes it entirely.
  const captureCompact = $derived(
    progress.captureVisible && ritualResolved && streaksResolved && goalsResolved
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
          onClick: () => void load(true),
          spinning: refreshing,
        },
      ],
    });
  });
  onDestroy(() => appHeaderTabs.set(null));

  async function load(force = false) {
    if (refreshing) return;
    refreshing = true;
    try {
      await refreshTodayData(force);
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
      applyStreakUpdate(updated);
      notifyStreaksUpdated();
    } catch (e) {
      logger.error('[today] checkin error:', e);
      showNotification($t('streaks.connectionError'), 'error');
    } finally {
      checkingIn.delete(id);
    }
  }

  /** Quiet dismiss → server-side startup skip: skipping is a decision, so the
   * card unmounts outright (never collapsible). The "Do Startup" entry in the
   * header still re-opens the takeover until the day resolves. */
  async function skipRitual() {
    if (skipping) return;
    skipping = true;
    try {
      const session = await api.ritual.startupSkip();
      applyRitualSession(session);
      void refreshRitual();
    } catch (e) {
      logger.error('[today] ritual skip failed:', e);
      showNotification($t('ritual.skipError'), 'error');
    } finally {
      skipping = false;
    }
  }

  /** Daily goal check-off (#2518): toggles the per-day check. The button is
   * feature-gated — a 404 means the check-in API is not deployed yet and the
   * panel falls back to display-only until the next refresh re-probes. */
  async function toggleGoalCheck(goal: Goal) {
    if (!goalChecksSupported || checkingGoals.has(goal.id)) return;
    checkingGoals.add(goal.id);
    const wasChecked = checkedGoals.has(goal.id);
    try {
      const res = wasChecked
        ? await api.goals.uncheckDay(goal.id, localDayKey(new Date()))
        : await api.goals.checkinDay(goal.id, localDayKey(new Date()));
      applyGoalUpdate(res.goal);
      if (res.checked_today) markGoalChecked(goal.id);
      else markGoalUnchecked(goal.id);
    } catch (e) {
      if ((e as ApiRequestError).status === 404) {
        markDayChecksUnsupported();
      } else {
        logger.error('[today] goal check-off failed:', e);
        showNotification($t('streaks.connectionError'), 'error');
      }
    } finally {
      checkingGoals.delete(goal.id);
    }
  }

  function onStreaksUpdated() {
    // A check-in from another surface (streaks page, widget) — re-sync the
    // slice so tickets update live.
    void refreshTodayData();
  }

  onMount(() => {
    void load();
    // The store is already fed by the layout's focus polling; force one read
    // so the panel never renders a stale session from an earlier route.
    void refreshRitual();
    window.addEventListener('joidy:streaks-updated', onStreaksUpdated);
    return () => window.removeEventListener('joidy:streaks-updated', onStreaksUpdated);
  });
</script>

<svelte:head>
  <title>{$t('today.pageTitle')}</title>
</svelte:head>

<div class="today-page">
  {#if progress.dayResolved}
    <!-- Day complete (#2519): the checklist drained and the day closed.
         Metrics deliberately stay in the analytics tab. -->
    <div class="day-complete" role="status" in:popIn>
      <span class="day-complete-icon"><PartyPopper size={30} strokeWidth={1.6} /></span>
      <h1 class="day-complete-title">{$t('today.complete.title')}</h1>
      <p class="day-complete-summary muted">
        {$t('today.complete.summary', {
          values: { streaks: progress.streaksDone, goals: progress.goalsDone },
        })}
      </p>
    </div>
  {:else}
    <div class="today-grid">
      <!-- Ritual suggestion card — pending → value prop + CTA + quiet
           server-side skip; skipped/completed/closed unmount the section.
           'unavailable'/loading keep graceful placeholders. -->
      {#if ritualPanelVisible}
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

          <div class="ritual-body">
            {#if $ritualLoadState === 'unavailable'}
              <p class="muted">{$t('today.ritual.unavailable')}</p>
            {:else if !$ritualSession}
              <p class="muted">{$t('today.ritual.loading')}</p>
            {:else}
              <p class="ritual-prop muted">{$t('today.ritual.valueProp')}</p>
              <div class="ritual-actions">
                {#if $ritualDoStartupAvailable}
                  <button
                    type="button"
                    class="btn btn-primary ritual-cta"
                    onclick={() => requestStartup()}
                  >
                    <Sunrise size={14} />
                    {$t('ritual.doStartup')}
                  </button>
                {/if}
                <button
                  type="button"
                  class="ritual-skip"
                  disabled={skipping}
                  onclick={() => void skipRitual()}
                >
                  {$t('today.ritual.skipToday')}
                </button>
              </div>
            {/if}
          </div>
        </section>
      {/if}

      <!-- Streaks — unchecked first (at-risk → grace), checked rows stamped.
           n/m counts cover ALL eligible streaks; unmounts at total>0 && n/m. -->
      {#if streaksPanelVisible}
        <section
          class="panel card"
          aria-label={$t('today.streaks.title')}
          in:rise={{ delay: staggerDelay(1) }}
        >
          <header class="panel-head">
            <span class="head-side head-left">
              {#if progress.streaksTotal > 0}
                <span class="head-meta">
                  {$t('streakList.todayProgress', {
                    values: { done: progress.streaksDone, total: progress.streaksTotal },
                  })}
                </span>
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
                <li
                  class={['streak-row', 'm-rise', { stamped: s.today_checked }]}
                  style={staggerStyle(i, { step: 40 })}
                >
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
                  {:else if s.today_checked}
                    <span class="stamp-check" in:popIn><Check size={14} /></span>
                  {/if}
                </li>
              {/each}
            </ul>
          {/if}
        </section>
      {/if}

      <!-- Quick capture — full panel while other sections are pending. The
           compact single-row bar below takes over once it is the only
           unresolved section. -->
      {#if progress.captureVisible && !captureCompact}
        <section
          class="panel card"
          aria-label={$t('today.capture.title')}
          in:rise={{ delay: staggerDelay(2) }}
        >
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
      {/if}

      <!-- Today's goals — ritual plan first, planning assignments next,
           top active goals as the plain fallback. Per-row daily check-off
           (#2518) rides on the same checkin-btn anatomy, feature-gated until
           the API ships. -->
      {#if goalsPanelVisible}
        <section
          class="panel card"
          aria-label={$t('today.goals.title')}
          in:rise={{ delay: staggerDelay(3) }}
        >
          <header class="panel-head">
            <span class="head-side head-left">
              {#if goalSelection.goals.length > 0}
                <span class="head-meta">
                  {$t(`today.goals.source.${goalSelection.source}`)}{#if progress.goalsTotal > 0}
                    · {$t('streakList.todayProgress', {
                      values: { done: progress.goalsDone, total: progress.goalsTotal },
                    })}{/if}
                </span>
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
                {const checked = $derived(checkedGoals.has(g.id))}
                <li
                  class={['goal-row', 'm-rise', { stamped: checked }]}
                  style={staggerStyle(i, { step: 40 })}
                >
                  {#if goalSelection.primaryGoalId === g.id}
                    <span class="primary-badge">{$t('today.goals.primary')}</span>
                  {/if}
                  <span class="goal-title">{g.title}</span>
                  {#if g.measurement_type !== 'BOOLEAN'}
                    <span class="goal-pct">{Math.round(g.progress_pct)}%</span>
                  {/if}
                  {#if goalChecksSupported}
                    {#key checked}
                      <button
                        type="button"
                        class={['checkin-btn', { checked }]}
                        in:popIn
                        disabled={checkingGoals.has(g.id)}
                        onclick={() => void toggleGoalCheck(g)}
                        aria-label={checked
                          ? $t('today.goals.uncheckLabel', { values: { name: g.title } })
                          : $t('today.goals.checkLabel', { values: { name: g.title } })}
                        title={checked
                          ? $t('today.goals.uncheckLabel', { values: { name: g.title } })
                          : $t('today.goals.checkLabel', { values: { name: g.title } })}
                      >
                        <Check size={14} />
                      </button>
                    {/key}
                  {/if}
                </li>
              {/each}
            </ul>
          {/if}
        </section>
      {/if}

      <!-- Quick capture demoted — compact single-row bar for the rest of the
           open day once every other section resolved. -->
      {#if progress.captureVisible && captureCompact}
        <div class="capture-bar" in:rise aria-label={$t('today.capture.title')}>
          <PenLine size={15} strokeWidth={1.8} />
          <QuickCaptureWidget compact />
        </div>
      {/if}
    </div>
  {/if}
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
    /* Single-column layout: center the grid block vertically when it is
       shorter than the viewport. `safe` falls back to top-aligned when the
       content overflows, so the top row can never be clipped unreachable. */
    justify-content: safe center;
  }

  /* Mobile-first: single column; two balanced columns on wider screens.
     Rows size to content (`auto`) so the grid reflows naturally as resolved
     panels unmount — no reserved empty cells (#2519). */
  .today-grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: var(--s2);
    align-items: stretch;
    align-content: start;
    /* ≥900px the grid is flex:1 (full viewport height) while rows stay
       content-sized — center the row group vertically instead of pinning it
       to the top with dead space below. `safe` degrades to `start` on
       overflow or older engines, matching the previous behavior. */
    align-content: safe center;
  }
  @media (min-width: 900px) {
    .today-grid {
      flex: 1;
      min-height: 0;
      grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    }
  }

  /* Day-complete state — replaces the grid once `dayResolved`. */
  .day-complete {
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--s2);
    text-align: center;
  }
  .day-complete-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 56px;
    height: 56px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--xp, #8bc34a);
  }
  .day-complete-title {
    margin: 0;
    font-size: 18px;
    font-weight: 600;
    color: var(--text-primary);
  }
  .day-complete-summary {
    max-width: 34ch;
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
  .ritual-prop {
    text-align: center;
  }
  /* Body fills the card below the header and centers its content — the
     .today-grid stretch leaves the card taller than the short value-prop
     block when it sits next to a longer sibling panel. */
  .ritual-body {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: var(--s2);
  }
  .ritual-actions {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s1);
  }
  .ritual-cta {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  /* Quiet dismiss: plain text-level button, no chrome. */
  .ritual-skip {
    border: none;
    background: none;
    padding: 4px 8px;
    font-size: 11px;
    color: var(--text-muted);
    cursor: pointer;
    border-radius: var(--r);
  }
  .ritual-skip:not(:disabled):hover {
    color: var(--text-primary);
  }
  .ritual-skip:disabled {
    opacity: 0.5;
    cursor: not-allowed;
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
  /* Stamped rows — a completed ticket reads as settled, not actionable. */
  .streak-row.stamped .streak-name,
  .goal-row.stamped .goal-title {
    color: var(--text-muted);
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
  /* Checked goal day-check — same button, stamped in xp tint. */
  .checkin-btn.checked {
    color: var(--xp, #8bc34a);
    border-color: var(--xp, #8bc34a);
  }
  .stamp-check {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 26px;
    height: 26px;
    color: var(--xp, #8bc34a);
    flex-shrink: 0;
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
  /* Push the check-off button to the row's right edge; when the pct already
     owns the auto margin the pair stays flush together. */
  .goal-row > .checkin-btn {
    margin-left: auto;
  }
  .goal-pct + .checkin-btn {
    margin-left: 0;
  }

  /* Compact capture bar — single row, spans the full grid width. */
  .capture-bar {
    grid-column: 1 / -1;
    display: flex;
    align-items: center;
    gap: var(--s2);
    padding: var(--s1) var(--s2);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--text-secondary);
  }
  .capture-bar :global(.quick-capture) {
    flex: 1;
    min-width: 0;
  }
</style>
