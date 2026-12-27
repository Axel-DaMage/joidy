<script lang="ts">
  import type { SvelteSet } from 'svelte/reactivity';
  import { X, ChevronRight, Shuffle, CheckCheck, Share2, Ban } from '$lib/icons';
  import StreakStatsPanel from '$lib/components/StreakStatsPanel.svelte';
  import type { PersonalStreak, StreakStats } from '$lib/api';
  import { locale as localeStore } from '$lib/stores/locale';
  import { openShare } from '$lib/stores/shareAchievement';
  import { parseLocalDate } from '$lib/utils/date';
  import { isStreakCompleted, isStreakMilestone } from '$lib/utils/streaksPage';
  import { t } from 'svelte-i18n';

  // Right-hand detail panel of /streaks (#1271): check-in ring, per-streak
  // stats, lazy-loaded activity heatmap, date footer — plus the "no streak
  // selected" state with the bulk/random action pills and the stats panel.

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
</script>

<div class="detail-panel">
  {#if selected}
    <div
      class="detail-content"
      class:completed={isStreakCompleted(selected)}
      style="--theme-ac: {selected.color || 'var(--xp)'};"
    >
      <button
        class="detail-exit-btn"
        onclick={onClose}
        title={$t('streaks.backToMenu')}
        aria-label={$t('streaks.backToMenu')}
      >
        <X size={14} />
      </button>

      {#if !isStreakCompleted(selected) && isStreakMilestone(selected)}
        <button
          class="streak-share-btn"
          onclick={() => shareStreak(selected)}
          title={$t('streaks.shareMilestone')}
          aria-label={$t('streaks.shareStreak', { values: { name: selected.name } })}
        >
          <Share2 size={13} />
          <span>{$t('streaks.share')}</span>
        </button>
      {/if}

      <div class="top-metrics">
        <!-- Streak counter -->
        <div class="counter-section">
          <div class="counter-stack">
            <h2
              class="counter-title mono"
              style="--title-accent: {isStreakCompleted(selected)
                ? 'var(--target)'
                : selected.color || 'var(--xp)'};"
              title={selected.name}
            >
              {selected.name}
            </h2>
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
                   check-in so reminders stop nagging for this day. -->
              <button
                class="counter-fail-btn"
                onclick={() => onAskFail(selected.id)}
                disabled={busy.has(selected.id)}
                title={$t('streaks.failDay')}
                aria-label={$t('streaks.failDayName', { values: { name: selected.name } })}
              >
                <Ban size={10} />
                <span>{$t('streaks.failDay')}</span>
              </button>
            {/if}
          </div>
        </div>

        <!-- Vertical stats panel -->
        <div class="detail-stats">
          <div class="dstat-row">
            <span class="dstat-lbl">{$t('streaks.current')}</span>
            <span class="dstat-val mono">{selected.current_streak}</span>
          </div>
          <div class="dstat-row">
            <span class="dstat-lbl">{$t('streaks.best')}</span>
            <span class="dstat-val mono">{selected.longest_streak}</span>
          </div>
          <div class="dstat-row">
            <span class="dstat-lbl">{$t('streaks.checkIns')}</span>
            <span class="dstat-val mono">{selected.total_checkins}</span>
          </div>
        </div>
      </div>

      <!-- Activity calendar -->
      <div class="heatmap-section">
        {#if Heatmap}
          <Heatmap
            history={selected.history}
            color={selected.color || 'var(--xp)'}
            startDate={selected.start_date}
            targetDate={selected.target_date}
          />
        {:else if heatmapChunkError}
          <div
            class="caption"
            style="padding: 24px; text-align: center; color: var(--text-muted); display: flex; flex-direction: column; align-items: center; gap: 10px;"
          >
            <span>{$t('common.loadFailed')}</span>
            <button class="btn btn-ghost" onclick={onRetryHeatmap}
              >{$t('common.retry')}</button
            >
          </div>
        {:else}
          <div
            class="caption"
            style="padding: 24px; text-align: center; color: var(--text-muted);"
          >
            {$t('streaks.loadingCalendar')}
          </div>
        {/if}
      </div>

      <!-- Footer: dates + actions, sticky at bottom -->
      <div class="detail-footer">
        <div class="dates-info">
          {#if selected.start_date}
            <div class="date-item">
              <span class="date-label">{$t('streaks.startDate')}</span>
              <span class="date-val mono"
                >{parseLocalDate(selected.start_date).toLocaleDateString($localeStore, {
                  day: 'numeric',
                  month: 'short',
                  year: 'numeric',
                })}</span
              >
            </div>
          {/if}
          {#if selected.target_date}
            <div class="date-item">
              <span class="date-label">{$t('streaks.targetDate')}</span>
              <span class="date-val mono"
                >{parseLocalDate(selected.target_date).toLocaleDateString($localeStore, {
                  day: 'numeric',
                  month: 'short',
                  year: 'numeric',
                })}</span
              >
            </div>
          {/if}
          <div class="date-item">
            <span class="date-label">{$t('streaks.createdDate')}</span>
            <span class="date-val mono"
              >{new Date(selected.created_at).toLocaleDateString($localeStore, {
                day: 'numeric',
                month: 'short',
                year: 'numeric',
              })}</span
            >
          </div>
        </div>
      </div>
    </div>
  {:else}
    <!-- No selection state -->
    <div class="no-selection">
      {#if stats}
        <div class="no-selection-actions">
          <button
            class="action-pill"
            onclick={onCheckinAll}
            disabled={activeCheckinCandidates.length === 0}
            title={$t('streaks.checkInAll')}
          >
            <CheckCheck size={14} />
            <span>{$t('streaks.checkInAllBtn')}</span>
          </button>
          <button
            class="action-pill"
            onclick={onOpenRandom}
            disabled={filteredStreaks.length === 0}
            title={$t('streaks.randomStreak')}
          >
            <Shuffle size={14} />
            <span>{$t('streaks.randomStreakBtn')}</span>
          </button>
        </div>
        <StreakStatsPanel {stats} />
      {/if}
      <div class="no-sel-hint">
        <ChevronRight size={14} />
        <span>{$t('streaks.selectStreakHint')}</span>
      </div>
    </div>
  {/if}
</div>

<style>
  .detail-panel {
    height: 100%;
    overflow: hidden;
  }

  .detail-content {
    padding: 0 20px 2px;
    display: flex;
    flex-direction: column;
    gap: 2px;
    height: 100%;
    overflow: hidden;
    position: relative;
    isolation: isolate;
  }

  .detail-content.completed {
    --theme-ac: var(--target);
  }

  .detail-exit-btn {
    position: absolute;
    top: 16px;
    right: 16px;
    width: 28px;
    height: 28px;
    display: flex;
    align-items: center;
    justify-content: center;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--text-muted);
    cursor: pointer;
    transition: all 0.15s;
    z-index: var(--z-base);
  }

  .detail-exit-btn:hover {
    color: var(--text-primary);
    border-color: var(--text-muted);
    background: var(--elevated);
    transform: scale(1.04);
  }

  /* Top metrics */
  .top-metrics {
    width: 100%;
    max-width: 520px;
    margin: 0 auto;
    margin-top: -8px;
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    aspect-ratio: 2 / 0.68;
    gap: 0;
    flex-shrink: 0;
  }

  /* Counter */
  .counter-section {
    display: flex;
    align-items: center;
    justify-content: center;
    height: 100%;
  }

  .counter-stack {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 5px;
    width: min(220px, 100%);
  }

  .streak-share-btn {
    position: absolute;
    bottom: 16px;
    left: 16px;
    z-index: var(--z-base);
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 4px 10px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--text-secondary);
    font-size: 11px;
    font-family: var(--font-sans);
    cursor: pointer;
    transition: all var(--t-fast);
  }

  .streak-share-btn:hover {
    border-color: var(--theme-ac, var(--xp));
    color: var(--text-primary);
  }

  /* Secondary "mark day as failed" action under the check-in ring (#1901). */
  .counter-fail-btn {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 3px 8px;
    border: 1px solid var(--border);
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

  .counter-title {
    margin: 0;
    width: 100%;
    font-size: 10px;
    line-height: 1.1;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--title-accent);
    text-align: center;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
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

  /* Stats panel */
  .detail-stats {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    justify-content: center;
    height: 100%;
    gap: 0;
    padding: 0 20px;
    background: transparent;
  }

  .dstat-row {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 12px;
    padding: 0;
    min-height: 28px;
  }
  .dstat-row + .dstat-row {
    border-top: 1px solid color-mix(in srgb, var(--border) 70%, transparent);
  }
  .dstat-val {
    font-size: 17px;
    font-weight: 600;
    color: var(--text-primary);
    line-height: 1;
  }
  .dstat-lbl {
    font-size: 9px;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }

  /* Heatmap section */
  .heatmap-section {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 4px;
    width: 100%;
    flex: 1;
    min-height: 0;
  }

  /* Footer (dates + actions) */
  .detail-footer {
    margin-top: auto;
    display: flex;
    flex-direction: column;
    gap: 4px;
    border-top: 1px solid var(--border-light);
    padding-top: 4px;
  }

  /* Dates */
  .dates-info {
    display: flex;
    gap: 16px;
    flex-wrap: wrap;
    justify-content: center;
  }

  .date-item {
    display: flex;
    flex-direction: column;
    gap: 2px;
    align-items: center;
  }
  .date-label {
    font-size: 9px;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }
  .date-val {
    font-size: 11px;
    color: var(--text-secondary);
  }

  /* No selection */
  .no-selection {
    height: 100%;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    padding: 40px;
    gap: 24px;
  }

  .no-selection-actions {
    width: min(360px, 100%);
    display: flex;
    gap: 10px;
    justify-content: center;
    flex-wrap: wrap;
    margin-bottom: -8px;
  }

  .action-pill {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 10px 14px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text-primary);
    font-size: 12px;
    cursor: pointer;
    transition: all 0.15s;
  }

  .action-pill:hover {
    background: var(--elevated);
    border-color: var(--text-muted);
    transform: translateY(-1px);
  }

  .action-pill:disabled {
    opacity: 0.45;
    cursor: not-allowed;
    transform: none;
  }

  .no-sel-hint {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
    color: var(--text-muted);
    animation: pulse-hint 2s ease-in-out infinite;
  }

  @keyframes pulse-hint {
    0%,
    100% {
      opacity: 0.4;
    }
    50% {
      opacity: 0.8;
    }
  }

  /* ── Responsive ── */

  @media (max-width: 768px) {
    .detail-content {
      padding: 0 var(--s3) var(--s2);
    }

    .top-metrics {
      max-width: 100%;
      grid-template-columns: 1fr;
      aspect-ratio: unset;
      gap: var(--s3);
    }

    .counter-section {
      padding-top: var(--s3);
    }

    .counter-ring {
      width: 80px;
      height: 80px;
    }

    .counter-num {
      font-size: 28px;
    }

    .detail-stats {
      flex-direction: row;
      justify-content: space-around;
      padding: var(--s2) 0;
      gap: var(--s3);
    }

    .dstat-row + .dstat-row {
      border-top: none;
      border-left: 1px solid color-mix(in srgb, var(--border) 70%, transparent);
      padding-left: var(--s3);
    }

    .no-selection {
      padding: var(--s4) var(--s3);
    }

    .no-selection-actions {
      width: 100%;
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

    .counter-title {
      font-size: 9px;
    }

    .detail-stats {
      gap: var(--s2);
      padding: var(--s1) 0;
    }

    .dstat-val {
      font-size: 14px;
    }

    .no-selection {
      padding: var(--s3) var(--s2);
      gap: var(--s3);
    }

    .action-pill {
      padding: var(--s2) var(--s3);
      font-size: 11px;
    }
  }

  @media (max-width: 360px) {
    .no-selection {
      padding: var(--s3) var(--s2);
      gap: var(--s3);
    }
    .counter-ring {
      width: 60px;
      height: 60px;
    }
    .counter-num {
      font-size: 18px;
    }
  }
</style>
