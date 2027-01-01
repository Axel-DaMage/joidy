<script lang="ts">
  /**
   * Time Hub main column: "Now" shows one countdown large with its controls and
   * keeps the others one tap away; the launcher below starts new ones. The
   * pomodoro engine is mirrored as just another countdown (#2092).
   */
  import { onMount } from 'svelte';
  import {
    FileText,
    Pause,
    Play,
    Plus,
    Repeat,
    RotateCcw,
    SkipForward,
    Sparkles,
    Target,
    Timer,
    Trash2,
  } from '$lib/icons';
  import { t } from 'svelte-i18n';
  import { api, type Goal, type Note } from '$lib/api';
  import { locale } from '$lib/stores/locale';
  import {
    phase as pomodoroPhase,
    resetTimer as resetPomodoro,
    running as pomodoroRunning,
    secondsLeft as pomodoroSecondsLeft,
    skipTimer as skipPomodoro,
    toggleTimer as togglePomodoro,
    totalSec as pomodoroTotalSec,
  } from '$lib/stores/pomodoro';
  import { use24HourClock } from '$lib/stores/settings';
  import {
    addMinuteToTimer,
    formatDurationShort,
    formatHMS,
    nextAlarm,
    now,
    pauseTimer,
    removeTimer,
    resetTimer,
    restartTimer,
    resumeTimer,
    timers,
    timersRemaining,
    type TimerItem,
    type TimerStatus,
  } from '$lib/stores/timers';
  import { logger } from '$lib/utils/logger';
  import { rise, staggerDelay } from '$lib/utils/motion';
  import Panel from './Panel.svelte';
  import ProgressRing from './ProgressRing.svelte';
  import TimerLauncher from './TimerLauncher.svelte';

  interface Countdown {
    key: string;
    label: string;
    remainingMs: number;
    totalMs: number;
    status: TimerStatus;
    /** Absent for the pomodoro mirror. */
    timer?: TimerItem;
  }

  const POMODORO_KEY = 'pomodoro';
  const STATUS_ORDER: Record<TimerStatus, number> = { done: 0, running: 1, paused: 2 };

  let goals = $state<Goal[]>([]);
  let notes = $state<Note[]>([]);
  let selectedKey = $state<string | null>(null);

  onMount(() => {
    // Linked-entity pickers are best-effort: offline/API errors just leave
    // them out (#1663).
    api.goals
      .list(0, 100, { state: 'ACTIVE' })
      .then((g) => (goals = g))
      .catch((e: unknown) => logger.warn('[timers] goal list unavailable:', e));
    api.notes
      .list(undefined, 60)
      .then((n) => (notes = n))
      .catch((e: unknown) => logger.warn('[timers] note list unavailable:', e));
  });

  const pomodoroActive = $derived($pomodoroRunning || $pomodoroSecondsLeft < $pomodoroTotalSec);

  // The strip renders in insertion order so cards never jump around when one
  // is selected or as countdowns tick (#2486).
  const countdowns = $derived.by(() => {
    const list: Countdown[] = $timers.map((timer) => ({
      key: timer.id,
      label: timer.label || $t('timers.timer.unnamed'),
      remainingMs: $timersRemaining.get(timer.id) ?? timer.remainingMs,
      totalMs: timer.totalMs,
      status: timer.status,
      timer,
    }));
    if (pomodoroActive) {
      list.push({
        key: POMODORO_KEY,
        label: $t('timers.timer.pomodoro'),
        remainingMs: $pomodoroSecondsLeft * 1000,
        totalMs: $pomodoroTotalSec * 1000,
        status: $pomodoroRunning ? 'running' : 'paused',
      });
    }
    return list;
  });
  // With nothing selected, surface the most actionable countdown — finished
  // first (they need an answer), then whatever ends soonest. A copy is sorted
  // so the strip keeps its insertion order.
  const defaultFeatured = $derived(
    [...countdowns].sort(
      (a, b) => STATUS_ORDER[a.status] - STATUS_ORDER[b.status] || a.remainingMs - b.remainingMs
    )[0] ?? null
  );
  const featured = $derived(countdowns.find((c) => c.key === selectedKey) ?? defaultFeatured);
  const others = $derived(countdowns.filter((c) => c !== featured));

  // The dial gives way when the panel gets shorter (options open, small
  // screens) instead of pushing its own controls out of view. Stacked layouts
  // have no fixed height to measure.
  let stageHeight = $state(0);
  let viewportWidth = $state(0);
  const dialSize = $derived.by(() => {
    if (viewportWidth <= 1100) return 280;
    // Controls plus the strip of other timers, reserved even while empty so
    // starting a second timer does not resize the dial.
    return Math.max(170, Math.min(360, stageHeight - 232));
  });

  const progress = (c: Countdown): number =>
    c.totalMs > 0 ? Math.max(0, Math.min(1, c.remainingMs / c.totalMs)) : 0;

  function toggle(c: Countdown): void {
    if (!c.timer) togglePomodoro();
    else if (c.status === 'done') restartTimer(c.key);
    else if (c.status === 'running') pauseTimer(c.key);
    else resumeTimer(c.key);
  }
  const TOGGLE = {
    running: { icon: Pause, label: 'timers.timer.pause' },
    paused: { icon: Play, label: 'timers.timer.resume' },
    done: { icon: RotateCcw, label: 'timers.timer.restart' },
  } as const;
  const STATUS_LABEL: Record<TimerStatus, string> = {
    running: 'timers.timer.running',
    paused: 'timers.timer.paused',
    done: 'timers.timer.done',
  };

  const clock = (at: number, seconds = false): string =>
    new Date(at).toLocaleTimeString($locale, {
      hour: '2-digit',
      minute: '2-digit',
      second: seconds ? '2-digit' : undefined,
      hour12: !$use24HourClock,
    });

  const goalTitle = $derived(goals.find((g) => g.id === featured?.timer?.goalId)?.title);
  const noteTitle = $derived(notes.find((n) => n.id === featured?.timer?.noteId)?.title);
</script>

<svelte:window bind:innerWidth={viewportWidth} />

<div class="timers-col">
  <Panel icon={Timer} title={$t('timers.now.title')} fill bind:bodyHeight={stageHeight}>
    <div class="stage" style:--dial="{dialSize}px">
      {#if featured}
        {const main = $derived(TOGGLE[featured.status])}
        {#key featured.key}
          <div class="focus" in:rise>
            <ProgressRing
              size={dialSize}
              stroke={2.4}
              progress={featured.status === 'done' ? 1 : progress(featured)}
              color={featured.timer?.color || null}
              finished={featured.status === 'done'}
            >
              <div class="dial">
                <span class="label">{$t(STATUS_LABEL[featured.status])}</span>
                <span class={['dial-time mono', { long: featured.remainingMs >= 3600_000 }]}
                  >{formatHMS(featured.remainingMs)}</span
                >
                {#if featured.status === 'running'}
                  <span class="caption"
                    >{$t('timers.now.endsAt', {
                      values: { time: clock($now + featured.remainingMs) },
                    })}</span
                  >
                {/if}
              </div>
            </ProgressRing>

            <div class="focus-text">
              <strong>{featured.label}</strong>
              <div class="chips">
                {#if !featured.timer}
                  <span class="tag-chip">{$t(`executionPage.phase.${$pomodoroPhase}`)}</span>
                {/if}
                {#if goalTitle}<span class="tag-chip"><Target size={11} />{goalTitle}</span>{/if}
                {#if noteTitle}<span class="tag-chip"><FileText size={11} />{noteTitle}</span>{/if}
                {#if featured.timer?.awardXp}
                  <span class="tag-chip" title={$t('timers.timer.awardXpHint')}
                    ><Sparkles size={11} />XP</span
                  >
                {/if}
                {#if featured.timer?.repeat}
                  <span class="tag-chip" title={$t('timers.timer.repeatHint')}
                    ><Repeat size={11} />{$t('timers.timer.repeat')}</span
                  >
                {/if}
              </div>
            </div>

            <div class="controls">
              <button type="button" class="btn btn-primary" onclick={() => toggle(featured)}>
                <main.icon size={15} />
                {$t(main.label)}
              </button>
              {#if featured.timer}
                <button type="button" class="btn" onclick={() => addMinuteToTimer(featured.key)}>
                  <Plus size={14} />
                  {$t('timers.timer.plusOne')}
                </button>
              {:else}
                <button type="button" class="btn" onclick={skipPomodoro}>
                  <SkipForward size={14} />
                  {$t('timers.timer.skip')}
                </button>
              {/if}
              {#if featured.status !== 'done'}
                <button
                  type="button"
                  class="btn btn-ghost btn-icon"
                  title={$t('timers.timer.reset')}
                  aria-label={$t('timers.timer.reset')}
                  onclick={() => (featured.timer ? resetTimer(featured.key) : resetPomodoro())}
                >
                  <RotateCcw size={15} />
                </button>
              {/if}
              {#if featured.timer}
                <button
                  type="button"
                  class="btn btn-ghost btn-icon"
                  title={$t('common.delete')}
                  aria-label={$t('common.delete')}
                  onclick={() => removeTimer(featured.key)}
                >
                  <Trash2 size={15} />
                </button>
              {/if}
            </div>
          </div>
        {/key}
      {:else}
        <div class="focus" in:rise>
          <ProgressRing size={dialSize} stroke={2.4} progress={new Date($now).getSeconds() / 60}>
            <div class="dial">
              <span class={['dial-time mono', { long: !$use24HourClock }]}>{clock($now)}</span>
              <span class="caption">
                {new Date($now).toLocaleDateString($locale, {
                  weekday: 'long',
                  day: 'numeric',
                  month: 'long',
                })}
              </span>
            </div>
          </ProgressRing>
          {#if $nextAlarm}
            <div class="focus-text">
              <span class="muted">
                {$t('timers.now.nextAlarm', {
                  values: {
                    time: clock($nextAlarm.at),
                    in: formatDurationShort($nextAlarm.at - $now),
                  },
                })}
              </span>
            </div>
          {/if}
        </div>
      {/if}

      {#if featured}
        <ul class="others" aria-label={$t('timers.now.others')}>
          {#each others as c, i (c.key)}
            {const action = $derived(TOGGLE[c.status])}
            <li class="other" in:rise={{ delay: staggerDelay(i, { step: 40 }) }}>
              <button
                type="button"
                class="other-main"
                title={$t('timers.now.feature')}
                onclick={() => (selectedKey = c.key)}
              >
                <ProgressRing
                  size={36}
                  progress={c.status === 'done' ? 1 : progress(c)}
                  color={c.timer?.color || null}
                  finished={c.status === 'done'}
                />
                <span class="other-text">
                  <span class="mono">{formatHMS(c.remainingMs)}</span>
                  <span class="caption">{c.label}</span>
                </span>
              </button>
              <button
                type="button"
                class="btn btn-ghost btn-icon"
                title={$t(action.label)}
                aria-label="{$t(action.label)}: {c.label}"
                onclick={() => toggle(c)}><action.icon size={14} /></button
              >
            </li>
          {/each}
        </ul>
      {/if}
    </div>
  </Panel>

  <TimerLauncher quiet={featured !== null} onStarted={(id) => (selectedKey = id)} />
</div>

<style>
  .timers-col {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    min-width: 0;
    min-height: 0;
  }
  .stage {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    min-height: 100%;
  }
  .focus {
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--s4);
  }
  .dial {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--s2);
    text-align: center;
  }
  .dial-time {
    font-size: calc(var(--dial) * 0.21);
    font-weight: 600;
    line-height: 1;
    font-variant-numeric: tabular-nums;
    color: var(--text-primary);
  }
  .dial-time.long {
    font-size: calc(var(--dial) * 0.155);
  }
  .focus-text {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s2);
    max-width: 100%;
    font-size: 13px;
    text-align: center;
  }
  .focus-text strong {
    font-size: 16px;
    font-weight: 600;
    color: var(--text-primary);
    overflow-wrap: anywhere;
  }
  .chips {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: var(--s1_5);
  }
  .chips:empty {
    display: none;
  }
  .chips .tag-chip {
    cursor: default;
  }
  .controls {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: center;
    gap: var(--s2);
  }
  /* Chip-sized controls (~28px) matching the slimmed .segctl-btn scale; the
     40px tap target survives as a transparent overlay (#2288). */
  .controls .btn {
    position: relative;
    min-height: 28px;
    padding: 0 var(--s3);
  }
  .controls .btn::before {
    content: '';
    position: absolute;
    inset: -6px;
  }
  .controls .btn-icon {
    width: 28px;
    height: 28px;
  }
  .others {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
    gap: var(--s2);
    min-height: 56px;
    margin: 0;
    padding: 0;
    list-style: none;
  }
  .other {
    display: flex;
    align-items: center;
    padding-right: var(--s1);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }
  .other:hover {
    background: var(--hover);
  }
  .other-main {
    flex: 1;
    min-width: 0;
    display: flex;
    align-items: center;
    gap: var(--s2_5);
    padding: var(--s2);
    border: none;
    background: none;
    color: var(--text-primary);
    font-size: 14px;
    text-align: left;
    cursor: pointer;
  }
  .other-text {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }
  .other .btn-icon {
    position: relative;
    width: 28px;
    height: 28px;
    flex-shrink: 0;
  }
  /* 40px tap target (#2288). */
  .other .btn-icon::before {
    content: '';
    position: absolute;
    inset: -6px;
  }
  .other-text .caption {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
</style>
