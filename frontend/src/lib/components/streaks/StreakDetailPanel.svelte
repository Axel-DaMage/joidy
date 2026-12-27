<script lang="ts">
  import type { SvelteSet } from 'svelte/reactivity';
  import { X, Shuffle, CheckCheck, Share2, Ban, Calendar } from '$lib/icons';
  import StreakStatsPanel from '$lib/components/StreakStatsPanel.svelte';
  import StreakIcon from '$lib/components/StreakIcon.svelte';
  import type { PersonalStreak, StreakStats } from '$lib/api';
  import { locale as localeStore } from '$lib/stores/locale';
  import { openShare } from '$lib/stores/shareAchievement';
  import { parseLocalDate } from '$lib/utils/date';
  import { isStreakCompleted, isStreakMilestone } from '$lib/utils/streaksPage';
  import { rise, staggerDelay } from '$lib/utils/motion';
  import { t } from 'svelte-i18n';

  // Right-hand detail panel of /streaks (#1271, redesigned #2088): master/
  // detail pane composed like the goal editor — a .panel-head-style header
  // row (icon + name + .btn-icon actions, no absolute chrome), a metrics
  // strip (check-in ring hero + analytics-style stat blocks), a titled
  // activity-heatmap section, and a quiet caption footer — plus the
  // "no streak selected" welcome surface with one primary action.

  interface Props {
    selected: PersonalStreak | null;
    stats: StreakStats | null;
    busy: SvelteSet<number>;
    activeCheckinCandidates: PersonalStreak[];
    filteredStreaks: PersonalStreak[];
    // Lazy-loaded StreakHeatmap chunk — `null` while it loads/fails.
    heatmap: typeof import('$lib/components/StreakHeatmap.svelte').default | null;
    heatmapChunkError: boolean;
    onClose: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onCheckin: (id: number) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onAskFail: (id: number) => void;
    onCheckinAll: () => void;
    onOpenRandom: () => void;
    onRetryHeatmap: () => void;
  }

  const {
    selected,
    stats,
    busy,
    activeCheckinCandidates,
    filteredStreaks,
    heatmap: Heatmap,
    heatmapChunkError,
    onClose,
    onCheckin,
    onAskFail,
    onCheckinAll,
    onOpenRandom,
    onRetryHeatmap,
  }: Props = $props();

  function streakUnitLabel(s: PersonalStreak): string {
    if (s.frequency === 'weekly') return $t('streaks.unitWeeks');
    if (s.frequency === 'monthly') return $t('streaks.unitMonths');
    return $t('streaks.unitDays');
  }

  function shareStreak(s: PersonalStreak) {
    openShare({
      title: s.name,
      icon: 'Flame',
      value: `${s.current_streak}`,
      subtitle: $t('streaks.streakDays'),
      color: s.color || 'var(--xp)',
    });
  }

  // Footer caption row: "Start <date> · Target <date> · Created <date>" —
  // single quiet line, skipping dates the streak doesn't have (#2088).
  function dateItems(s: PersonalStreak): { label: string; value: string }[] {
    const fmt = (d: Date) =>
      d.toLocaleDateString($localeStore, {
        day: 'numeric',
        month: 'short',
        year: 'numeric',
      });
    const items: { label: string; value: string }[] = [];
    if (s.start_date) {
      items.push({
        label: $t('streaks.startDate'),
        value: fmt(parseLocalDate(s.start_date)),
      });
    }
    if (s.target_date) {
      items.push({
        label: $t('streaks.targetDate'),
        value: fmt(parseLocalDate(s.target_date)),
      });
    }
    items.push({
      label: $t('streaks.createdDate'),
      value: fmt(new Date(s.created_at)),
    });
    return items;
  }
</script>

<div class="detail-panel">
  {#if selected}
    <!-- #key re-runs the rise entrances when the selection changes, matching
         the list-panel's .streak-slot animation language (#1657). -->
    {#key selected.id}
      <div
        class="detail-content"
        class:completed={isStreakCompleted(selected)}
        style="--theme-ac: {selected.color || 'var(--xp)'};"
      >
        <!-- Header: streak identity + chrome (icon buttons, no absolute
             positioning — the .panel-head dialect). -->
        <header class="detail-head" in:rise={{ duration: 260 }}>
          <div class="detail-identity">
            <span class="detail-icon" aria-hidden="true">
              {#if selected.icon && selected.icon.length > 0}
                <StreakIcon
                  name={selected.icon}
                  size={16}
                  color={isStreakCompleted(selected)
                    ? 'var(--target)'
                    : selected.color || 'var(--xp)'}
                />
              {:else}
                <span class="detail-emoji">{selected.emoji || '🔥'}</span>
              {/if}
            </span>
            <h2 class="detail-title" title={selected.name}>{selected.name}</h2>
          </div>
          <div class="detail-actions">
            {#if !isStreakCompleted(selected) && isStreakMilestone(selected)}
              <button
                class="btn btn-icon"
                onclick={() => shareStreak(selected)}
                title={$t('streaks.shareMilestone')}
                aria-label={$t('streaks.shareStreak', {
                  values: { name: selected.name },
                })}
              >
                <Share2 size={14} />
              </button>
            {/if}
            <button
              class="btn btn-icon"
              onclick={onClose}
              title={$t('streaks.backToMenu')}
              aria-label={$t('streaks.backToMenu')}
            >
              <X size={14} />
            </button>
          </div>
        </header>

        <!-- Metrics strip: check-in ring hero + analytics-style stat blocks
             (mono micro-label captions, larger value type). -->
        <section
          class="metrics-strip"
          in:rise={{ delay: staggerDelay(1, { step: 40 }), duration: 260 }}
        >
          <div class="ring-hero">
            <button
              class="counter-ring"
              style="--ring-color: {isStreakCompleted(selected)
                ? 'var(--target)'
                : selected.color || 'var(--xp)'};"
              onclick={() =>
                !selected.is_archived &&
                !selected.is_system &&
                !selected.today_checked &&
                !isStreakCompleted(selected) &&
                onCheckin(selected.id)}
              disabled={selected.is_archived ||
                selected.is_system ||
                selected.today_checked ||
                busy.has(selected.id) ||
                isStreakCompleted(selected)}
              title={selected.is_system
                ? $t('streaks.systemCheckinBlocked')
                : isStreakCompleted(selected)
                  ? $t('streaks.streakCompleted')
                  : selected.today_checked
                    ? $t('streaks.alreadyCheckedIn')
                    : $t('streaks.checkIn')}
              aria-label={selected.is_system
                ? $t('streaks.systemCheckinBlocked')
                : isStreakCompleted(selected)
                  ? $t('streaks.streakCompleted')
                  : selected.today_checked
                    ? $t('streaks.alreadyCheckedIn')
                    : $t('streaks.checkIn')}
            >
              {#if isStreakCompleted(selected)}
                <span class="counter-num mono" style="color: var(--target);">✓</span>
                <span class="counter-label mono">{$t('streaks.finished')}</span>
              {:else}
                <span class="counter-num mono">{selected.current_streak}</span>
                <span class="counter-label mono">{streakUnitLabel(selected)}</span>
              {/if}
            </button>
            {#if !selected.is_archived && !selected.is_system && !selected.today_checked && !isStreakCompleted(selected)}
              <!-- Manual per-day fail (#1901): rejects today's pending
                   check-in so reminders stop nagging for this day. Kept
                   quiet/secondary next to the primary ring check-in. -->
              <button
                class="counter-fail-btn"
                onclick={() => onAskFail(selected.id)}
                disabled={busy.has(selected.id)}
                title={$t('streaks.failDay')}
                aria-label={$t('streaks.failDayName', {
                  values: { name: selected.name },
                })}
              >
                <Ban size={10} />
                <span>{$t('streaks.failDay')}</span>
              </button>
            {/if}
          </div>

          <div class="metrics">
            <div
              class="metric"
              in:rise={{ delay: staggerDelay(2, { step: 25 }), duration: 260 }}
            >
              <span class="metric-val mono">{selected.current_streak}</span>
              <span class="label">{$t('streaks.current')}</span>
            </div>
            <div
              class="metric"
              in:rise={{ delay: staggerDelay(3, { step: 25 }), duration: 260 }}
            >
              <span class="metric-val mono">{selected.longest_streak}</span>
              <span class="label">{$t('streaks.best')}</span>
            </div>
            <div
              class="metric"
              in:rise={{ delay: staggerDelay(4, { step: 25 }), duration: 260 }}
            >
              <span class="metric-val mono">{selected.total_checkins}</span>
              <span class="label">{$t('streaks.checkIns')}</span>
            </div>
          </div>
        </section>

        <!-- Activity calendar: titled section, keeps its own
             loading/error-retry fallbacks. -->
        <section
          class="heatmap-section"
          in:rise={{ delay: staggerDelay(3, { step: 40 }), duration: 260 }}
        >
          <header class="section-head">
            <Calendar size={11} />
            <span class="label">{$t('streaks.activity')}</span>
          </header>
          <div class="heatmap-body">
            {#if Heatmap}
              <Heatmap
                history={selected.history}
                color={selected.color || 'var(--xp)'}
                startDate={selected.start_date}
                targetDate={selected.target_date}
              />
            {:else if heatmapChunkError}
              <div class="heatmap-fallback caption">
                <span>{$t('common.loadFailed')}</span>
                <button class="btn btn-ghost" onclick={onRetryHeatmap}
                  >{$t('common.retry')}</button
                >
              </div>
            {:else}
              <div class="heatmap-fallback caption">
                {$t('streaks.loadingCalendar')}
              </div>
            {/if}
          </div>
        </section>

        <!-- Footer: dates as one quiet caption row. -->
        <footer
          class="detail-footer"
          in:rise={{ delay: staggerDelay(4, { step: 40 }), duration: 260 }}
        >
          <p class="dates-row caption">
            {#each dateItems(selected) as d, i (d.label)}
              {#if i > 0}<span class="dates-sep" aria-hidden="true">·</span>{/if}
              <span class="date-seg"
                >{d.label} <span class="mono date-val">{d.value}</span></span
              >
            {/each}
          </p>
        </footer>
      </div>
    {/key}
  {:else}
    <!-- No selection: intentional welcome surface — eyebrow, one primary
         action + one ghost, the global stats card, and an integrated hint
         caption (no floating pulsing chevron). -->
    <div class="no-selection">
      <div class="welcome">
        <header class="welcome-head" in:rise={{ duration: 260 }}>
          <span class="label">{$t('streakList.title')}</span>
        </header>
        {#if stats}
          <div
            class="welcome-actions"
            in:rise={{ delay: staggerDelay(1, { step: 40 }), duration: 260 }}
          >
            <button
              class="btn btn-primary"
              onclick={onCheckinAll}
              disabled={activeCheckinCandidates.length === 0}
              title={$t('streaks.checkInAll')}
            >
              <CheckCheck size={14} />
              <span>{$t('streaks.checkInAllBtn')}</span>
            </button>
            <button
              class="btn btn-ghost"
              onclick={onOpenRandom}
              disabled={filteredStreaks.length === 0}
              title={$t('streaks.randomStreak')}
            >
              <Shuffle size={14} />
              <span>{$t('streaks.randomStreakBtn')}</span>
            </button>
          </div>
          <div
            class="welcome-stats"
            in:rise={{ delay: staggerDelay(2, { step: 40 }), duration: 260 }}
          >
            <StreakStatsPanel {stats} />
          </div>
        {/if}
        <p
          class="welcome-hint caption"
          in:rise={{ delay: staggerDelay(3, { step: 40 }), duration: 260 }}
        >
          {$t('streaks.selectStreakHint')}
        </p>
      </div>
    </div>
  {/if}
</div>

<style>
  .detail-panel {
    height: 100%;
    min-height: 0;
    overflow: hidden;
  }

  .detail-content {
    padding: 0 var(--s4_5) var(--s2);
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    height: 100%;
    overflow-y: auto;
    overflow-x: hidden;
  }

  .detail-content.completed {
    --theme-ac: var(--target);
  }

  /* ── Header (panel-head dialect) ── */
  .detail-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s3);
    padding: var(--s4_5) 0 var(--s3);
    border-bottom: 1px solid var(--border-light);
    flex-shrink: 0;
    min-width: 0;
  }

  .detail-identity {
    display: flex;
    align-items: center;
    gap: var(--s2_5);
    min-width: 0;
  }

  .detail-icon {
    width: 32px;
    height: 32px;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    border: 1px solid color-mix(in srgb, var(--theme-ac, var(--xp)) 35%, transparent);
    border-radius: var(--r);
    background: color-mix(in srgb, var(--theme-ac, var(--xp)) 12%, transparent);
  }

  .detail-emoji {
    font-size: 16px;
    line-height: 1;
  }

  .detail-title {
    margin: 0;
    font-size: 15px;
    font-weight: 600;
    color: var(--text-primary);
    letter-spacing: -0.01em;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .detail-actions {
    display: flex;
    align-items: center;
    gap: var(--s1_5);
    flex-shrink: 0;
  }

  /* ── Metrics strip ── */
  .metrics-strip {
    display: flex;
    align-items: center;
    gap: var(--s5);
    flex-shrink: 0;
    min-width: 0;
  }

  .ring-hero {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s2);
    flex-shrink: 0;
  }

  .counter-ring {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    width: 96px;
    height: 96px;
    border-radius: 50%;
    border: 2px solid var(--ring-color);
    box-shadow:
      0 0 30px color-mix(in srgb, var(--ring-color) 15%, transparent),
      inset 0 0 20px color-mix(in srgb, var(--ring-color) 5%, transparent);
    background: var(--surface);
    cursor: pointer;
    padding: 0;
    appearance: none;
    -webkit-appearance: none;
    transition:
      opacity 0.3s ease,
      border-color 0.3s ease,
      box-shadow 0.3s ease;
  }
  .counter-ring:disabled {
    cursor: default;
    opacity: 0.95;
  }
  .counter-ring:focus-visible {
    outline: 1px solid var(--ring-color);
    outline-offset: 3px;
  }

  .counter-num {
    font-size: 36px;
    font-weight: 700;
    color: var(--text-primary);
    line-height: 1;
    transition:
      opacity 0.25s ease,
      transform 0.25s ease;
  }
  .counter-label {
    font-size: 9px;
    color: var(--text-muted);
    letter-spacing: 0.15em;
    margin-top: 2px;
  }

  /* Secondary "mark day as failed" action under the check-in ring (#1901). */
  .counter-fail-btn {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 3px 8px;
    border: 1px solid transparent;
    border-radius: var(--r);
    background: transparent;
    color: var(--text-muted);
    font-size: 9px;
    font-family: var(--font-mono);
    letter-spacing: 0.04em;
    cursor: pointer;
    transition: all var(--t-fast);
  }

  .counter-fail-btn:hover {
    border-color: var(--error);
    color: var(--error);
  }

  .counter-fail-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  /* Analytics-style stat blocks (.ac-card / stat-block dialect). */
  .metrics {
    flex: 1;
    min-width: 0;
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: var(--s2);
  }

  .metric {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s1);
    padding: var(--s3) var(--s2);
    background: var(--elevated);
    border: 1px solid var(--border-light);
    border-radius: var(--r);
    min-width: 0;
  }

  .metric-val {
    font-size: 20px;
    font-weight: 600;
    color: var(--text-primary);
    line-height: 1;
  }

  /* ── Heatmap section ── */
  .heatmap-section {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    flex: 1;
    min-height: 0;
  }

  .section-head {
    display: flex;
    align-items: center;
    gap: var(--s1_5);
    color: var(--text-muted);
    flex-shrink: 0;
  }

  .heatmap-body {
    flex: 1;
    min-height: 160px;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .heatmap-fallback {
    padding: var(--s5);
    text-align: center;
    color: var(--text-muted);
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s2_5);
  }

  /* ── Footer caption row ── */
  .detail-footer {
    margin-top: auto;
    border-top: 1px solid var(--border-light);
    padding-top: var(--s2);
    flex-shrink: 0;
  }

  .dates-row {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--s2);
    flex-wrap: wrap;
    margin: 0;
  }

  .date-seg {
    white-space: nowrap;
  }

  .date-val {
    color: var(--text-secondary);
  }

  .dates-sep {
    opacity: 0.4;
  }

  /* ── No selection: welcome surface ── */
  .no-selection {
    height: 100%;
    overflow-y: auto;
    display: flex;
    justify-content: center;
    padding: var(--s6) var(--s5);
  }

  .welcome {
    width: min(380px, 100%);
    margin: auto 0;
    display: flex;
    flex-direction: column;
    gap: var(--s4);
  }

  .welcome-head {
    display: flex;
    align-items: center;
    gap: var(--s2);
  }

  .welcome-actions {
    display: flex;
    gap: var(--s2);
    flex-wrap: wrap;
  }

  .welcome-stats {
    min-width: 0;
  }

  .welcome-hint {
    margin: 0;
    text-align: center;
  }

  /* ── Responsive ── */

  @media (max-width: 768px) {
    .detail-content {
      padding: 0 var(--s3) var(--s2);
    }

    .detail-head {
      padding: var(--s3) 0 var(--s2_5);
    }

    .metrics-strip {
      flex-direction: column;
      align-items: stretch;
      gap: var(--s3);
    }

    .ring-hero {
      align-self: center;
    }

    .counter-ring {
      width: 80px;
      height: 80px;
    }

    .counter-num {
      font-size: 28px;
    }

    .metrics {
      grid-template-columns: repeat(3, minmax(0, 1fr));
    }

    .metric-val {
      font-size: 17px;
    }

    .heatmap-body {
      min-height: 140px;
    }

    .no-selection {
      padding: var(--s4) var(--s3);
    }
  }

  @media (max-width: 480px) {
    .detail-content {
      padding: 0 var(--s2) var(--s2);
    }

    .counter-ring {
      width: 68px;
      height: 68px;
    }

    .counter-num {
      font-size: 22px;
    }

    .metric {
      padding: var(--s2) var(--s1);
    }

    .metric-val {
      font-size: 14px;
    }

    .no-selection {
      padding: var(--s3) var(--s2);
    }
  }

  @media (max-width: 360px) {
    .counter-ring {
      width: 60px;
      height: 60px;
    }
    .counter-num {
      font-size: 18px;
    }
  }
</style>
