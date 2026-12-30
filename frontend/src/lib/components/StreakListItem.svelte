<script lang="ts">
  import { fromAction } from 'svelte/attachments';
  import { Ban, Check, Lock, Settings, X } from '$lib/icons';
        import StreakIcon from './StreakIcon.svelte';
  import { liquidGlass } from '$lib/actions/liquidGlass';
  import { t } from 'svelte-i18n';
  import type { PersonalStreak } from '$lib/api';

  interface Props {
    streak: PersonalStreak;
    selected?: boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    streakLabel: (n: number) => string;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    freqLabel: (s: PersonalStreak) => string;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    isStreakCompleted: (s: PersonalStreak) => boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    getDaysForCompletion: (s: PersonalStreak) => string;
    // Runes-style callback props — the Svelte 5 replacement for
    // component event dispatching (#1271).
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSelect?: (id: number) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onEdit?: (streak: PersonalStreak) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onDelete?: (id: number) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onFail?: (id: number) => void;
  }

  const {
    streak,
    selected = false,
    streakLabel,
    freqLabel,
    isStreakCompleted,
    getDaysForCompletion,
    onSelect = undefined,
    onEdit = undefined,
    onDelete = undefined,
    onFail = undefined,
  }: Props = $props();

  function emitSelect() {
    onSelect?.(streak.id);
  }

  function emitEdit() {
    onEdit?.(streak);
  }

  function emitDelete() {
    onDelete?.(streak.id);
  }

  function emitFail() {
    onFail?.(streak.id);
  }
</script>

<div
  class={[
    'streak-item',
    {
      'theme-gradient': streak.theme === 'gradient',
      'theme-glow': streak.theme === 'glow',
      'theme-minimal': streak.theme === 'minimal',
      'theme-lcd': streak.theme === 'lcd',
      'theme-neon': streak.theme === 'neon',
      'theme-glass': streak.theme === 'glass',
      'theme-sketch': streak.theme === 'sketch',
      'theme-solid': !streak.theme || streak.theme === 'solid',
      selected,
      checked: streak.today_checked,
      archived: streak.is_archived,
      system: streak.is_system,
      completed: isStreakCompleted(streak),
    },
  ]}
  data-system={streak.is_system ? 'true' : undefined}
  style="--theme-ac: {streak.color || 'var(--xp)'};"
  {@attach fromAction(liquidGlass, () => ({ enabled: streak.theme === 'glass' }))}
>
  <button
    class="streak-item-main"
    onclick={emitSelect}
    aria-label={$t('streakList.selectStreak', { values: { name: streak.name } })}
  >
    <div class="item-icon">
      {#if streak.icon && streak.icon.length > 0}
        <StreakIcon name={streak.icon} size={18} color={streak.color || undefined} />
      {:else}
        <span class="item-emoji">{streak.emoji || '🔥'}</span>
      {/if}
    </div>
    <div class="item-info">
      <span class="item-name">{streak.name}</span>
      <span class="item-meta mono">
        {#if streak.is_system}
          <span class="system-badge">{$t('streakList.systemBadge')}</span>
        {/if}
        {#if isStreakCompleted(streak)}
          {$t('streaks.completedDays', { values: { progress: getDaysForCompletion(streak) } })}
        {:else}
          {freqLabel(streak)}
        {/if}
      </span>
    </div>
    <div class="item-count" style="color: {streak.color || 'var(--xp)'};">
      <div class="count-box">
        <span class="item-num mono">{streakLabel(streak.current_streak)}</span>
        {#if streak.target_date && !isStreakCompleted(streak)}
          <span class="item-rem mono">{streak.days_remaining}d</span>
        {/if}
      </div>
      {#if streak.today_checked}
        <Check size={10} style="color: {streak.color || 'var(--xp)'};" />
      {/if}
    </div>
  </button>
  <div class="item-actions">
    <button
      class="item-action-btn"
      onclick={(e) => { e.stopPropagation(); emitEdit(); }}
      title={$t('streakList.editStreak')}
      aria-label={$t('streakList.editStreakName', { values: { name: streak.name } })}
    >
      <Settings size={12} />
    </button>
    {#if streak.is_system}
      <!-- System streaks are permanent — the lock signals a disabled
           delete with an explanatory tooltip (#1815). -->
      <button
        class="item-action-btn locked"
        disabled
        title={$t('streakList.systemNoDelete')}
        aria-label={$t('streakList.systemNoDelete')}
      >
        <Lock size={12} />
      </button>
    {:else}
      <!-- Manual per-day fail (#1901): only shown while today's check-in is
           still pending — checked/archived days can't be retro-failed here. -->
      {#if !streak.is_archived && !streak.today_checked}
        <button
          class="item-action-btn fail"
          onclick={(e) => { e.stopPropagation(); emitFail(); }}
          title={$t('streaks.failDay')}
          aria-label={$t('streaks.failDayName', { values: { name: streak.name } })}
        >
          <Ban size={12} />
        </button>
      {/if}
      <button
        class="item-action-btn danger"
        onclick={(e) => { e.stopPropagation(); emitDelete(); }}
        title={$t('streakList.deleteStreak')}
        aria-label={$t('streakList.deleteStreakName', { values: { name: streak.name } })}
      >
        <X size={12} />
      </button>
    {/if}
  </div>
</div>

<style>
  .streak-item {
    display: flex; align-items: center; gap: 10px;
    padding: var(--s2_5) var(--s3);
    background: var(--surface); border: 1px solid var(--border);
    border-radius: var(--r); cursor: pointer;
    transition: all var(--t-fast); text-align: left; width: 100%;
    position: relative;
    overflow: hidden;
    isolation: isolate;
  }

  .streak-item > * {
    position: relative;
    z-index: 1;
  }

  .streak-item::before {
    content: '';
    position: absolute;
    inset: 0;
    pointer-events: none;
    opacity: 0;
    transition: opacity var(--t-fast);
    z-index: 0;
  }

  .streak-item.theme-gradient {
    border-color: color-mix(in srgb, var(--theme-ac) 30%, var(--border));
  }

  .streak-item.theme-gradient::before {
    opacity: 1;
    background:
      linear-gradient(
        125deg,
        color-mix(in srgb, var(--theme-ac) 16%, transparent) 0%,
        transparent 45%,
        color-mix(in srgb, var(--theme-ac) 10%, transparent) 100%
      );
  }

  .streak-item.theme-glow {
    border-color: color-mix(in srgb, var(--theme-ac) 22%, var(--border));
    box-shadow:
      0 0 14px color-mix(in srgb, var(--theme-ac) 12%, transparent),
      inset 0 0 0 1px color-mix(in srgb, var(--theme-ac) 14%, transparent);
  }

  .streak-item.theme-glow::before {
    opacity: 1;
    background:
      radial-gradient(
        120% 90% at 50% 50%,
        color-mix(in srgb, var(--theme-ac) 12%, transparent) 0%,
        transparent 70%
      );
  }

  .streak-item.theme-minimal {
    background: color-mix(in srgb, var(--theme-ac) 8%, transparent);
    border: 1px solid transparent;
  }

  .streak-item.theme-lcd {
    background-color: var(--theme-ac);
    background-image:
      linear-gradient(rgba(0, 0, 0, 0.1) 1px, transparent 1px),
      linear-gradient(90deg, rgba(0, 0, 0, 0.1) 1px, transparent 1px);
    background-size: 3px 3px;
    border: 1px solid color-mix(in srgb, var(--theme-ac) 70%, black);
    box-shadow: inset 0 0 10px rgba(0,0,0,0.15);
  }
  .streak-item.theme-lcd .item-num {
    font-family: var(--font-mono); color: color-mix(in srgb, var(--theme-ac) 20%, black); text-shadow: none;
  }
  .streak-item.theme-lcd .item-name {
    color: color-mix(in srgb, var(--theme-ac) 20%, black); opacity: 0.9;
  }
  .streak-item.theme-lcd .item-meta,
  .streak-item.theme-lcd .item-rem {
    color: color-mix(in srgb, var(--theme-ac) 20%, black); opacity: 0.7;
  }
  .streak-item.theme-lcd .item-emoji,
  .streak-item.theme-lcd .item-icon {
    filter: grayscale(1) brightness(0) opacity(0.8);
  }
  .streak-item.theme-lcd .item-count :global(svg) {
    color: color-mix(in srgb, var(--theme-ac) 20%, black);
  }

  .streak-item.theme-neon {
    background: radial-gradient(ellipse at 30% 50%, color-mix(in srgb, var(--theme-ac) 14%, transparent) 0%, transparent 75%), var(--surface);
    border: 1px solid color-mix(in srgb, var(--theme-ac) 50%, var(--border));
    box-shadow: 0 0 16px color-mix(in srgb, var(--theme-ac) 20%, transparent);
  }
  .streak-item.theme-neon .item-name {
    color: var(--text-primary);
    text-shadow: 0 0 8px color-mix(in srgb, var(--theme-ac) 45%, transparent);
  }
  .streak-item.theme-neon .item-num {
    color: var(--text-primary);
    text-shadow: 0 0 8px color-mix(in srgb, var(--theme-ac) 45%, transparent);
  }
  .streak-item.theme-neon .item-meta {
    color: var(--text-muted);
  }

  .streak-item.theme-glass {
    border: 1px solid transparent;
  }
  .streak-item.theme-solid {
    background: transparent;
    border: 1px solid var(--theme-ac);
  }

  .streak-item.theme-sketch {
    border: 1px dashed var(--theme-ac);
  }

  .streak-item.theme-sketch .item-action-btn {
    border: 1px dashed var(--theme-ac);
    background: transparent;
  }

  .streak-item.theme-sketch .item-action-btn:hover {
    background: color-mix(in srgb, var(--theme-ac) 10%, transparent);
  }

  .streak-item.theme-glow .item-action-btn,
  .streak-item.theme-gradient .item-action-btn,
  .streak-item.theme-neon .item-action-btn {
    border-color: transparent;
    background: transparent;
  }
  .streak-item.theme-glow .item-action-btn:hover,
  .streak-item.theme-gradient .item-action-btn:hover,
  .streak-item.theme-neon .item-action-btn:hover {
    border-color: transparent;
    background: color-mix(in srgb, var(--theme-ac) 10%, transparent);
  }

  .streak-item:hover { background: var(--elevated); }
  .streak-item.selected { background: var(--elevated); }
  .streak-item.completed {
    border-color: var(--target);
    background: color-mix(in srgb, var(--target) 5%, transparent);
  }
  .streak-item.completed .item-count { color: var(--target); }

  .streak-item.archived { opacity: 0.5; }

  /* System streaks (e.g. daily_ritual) — pinned first, distinct accent
     edge so they read as built-in rather than user-created (#1815). */
  .streak-item.system {
    /* Inset shadow instead of a wider border-left: the border box stays
       1px on every edge so is_system never shifts the layout (#1892). */
    box-shadow: inset 3px 0 0 var(--theme-ac);
    background: color-mix(in srgb, var(--theme-ac) 6%, var(--surface));
  }
  .streak-item.system:hover { background: color-mix(in srgb, var(--theme-ac) 10%, var(--surface)); }

  .system-badge {
    display: inline-block;
    padding: 0 4px;
    margin-right: 4px;
    font-size: 8px;
    letter-spacing: 0.08em;
    color: var(--theme-ac);
    border: 1px solid color-mix(in srgb, var(--theme-ac) 45%, transparent);
    border-radius: var(--r-xs);
    vertical-align: middle;
  }

  .item-action-btn.locked {
    cursor: not-allowed;
    opacity: 0.55;
  }
  .item-action-btn.locked:hover {
    border-color: var(--border);
    color: var(--text-muted);
  }

  .streak-item.theme-gradient:hover,
  .streak-item.theme-glow:hover,
  .streak-item.theme-minimal:hover {
    background: var(--surface);
  }

  .streak-item.theme-gradient.selected,
  .streak-item.theme-glow.selected {
    background: var(--surface);
  }

  .streak-item.theme-lcd:hover,
  .streak-item.theme-lcd.selected {
    background-color: color-mix(in srgb, var(--theme-ac) 95%, black);
    background-image:
      linear-gradient(rgba(0, 0, 0, 0.1) 1px, transparent 1px),
      linear-gradient(90deg, rgba(0, 0, 0, 0.1) 1px, transparent 1px);
    background-size: 3px 3px;
    box-shadow: inset 0 0 15px rgba(0,0,0,0.25);
  }

  .streak-item.theme-lcd .item-action-btn {
    border-color: color-mix(in srgb, var(--theme-ac) 70%, black);
    background: transparent;
    color: color-mix(in srgb, var(--theme-ac) 20%, black);
  }
  .streak-item.theme-lcd .item-action-btn:hover {
    border-color: color-mix(in srgb, var(--theme-ac) 20%, black);
    color: color-mix(in srgb, var(--theme-ac) 20%, black);
    background: color-mix(in srgb, black 15%, transparent);
  }
  .streak-item.theme-lcd .item-action-btn.danger:hover {
    border-color: color-mix(in srgb, var(--theme-ac) 20%, black);
    color: color-mix(in srgb, var(--theme-ac) 20%, black);
    background: color-mix(in srgb, black 30%, transparent);
  }

  .streak-item.theme-minimal.selected {
    background: var(--bg);
  }

  .streak-item.theme-minimal {
    filter: saturate(0.9) brightness(0.95);
  }

  .item-icon { font-size: 20px; flex-shrink: 0; width: 28px; text-align: center; }
  .item-emoji { font-size: 20px; }

  .item-info { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 1px; }
  .item-name { font-size: 13px; font-weight: 500; color: var(--text-primary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .item-meta { font-size: 9px; color: var(--text-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

  .item-count {
    display: flex; align-items: center; gap: 6px; flex-shrink: 0;
    padding-right: 24px;
  }

  .count-box {
    display: flex; flex-direction: column; align-items: flex-end; line-height: 1;
  }

  .item-rem {
    font-size: 8px; opacity: 0.6; margin-top: 1px;
  }
  .item-num { font-size: 18px; font-weight: 700; line-height: 1; }

  .item-actions {
    display: flex; flex-direction: column; gap: 3px;
    position: absolute; top: 6px; right: 6px;
    transition: opacity var(--t-fast);
    z-index: 2;
  }

  @media (hover: hover) {
    .item-actions {
      opacity: 0; pointer-events: none;
    }
    .streak-item:hover .item-actions,
    .streak-item:focus-within .item-actions {
      opacity: 1;
      pointer-events: auto;
    }
  }

  @media (hover: none) {
    .item-actions {
      opacity: 0.5;
    }
    .item-action-btn {
      width: 24px; height: 24px;
    }
  }

  .item-action-btn {
    width: 20px; height: 20px;
    display: flex; align-items: center; justify-content: center;
    border: 1px solid var(--border); border-radius: var(--r-md);
    background: var(--surface); color: var(--text-muted);
    padding: 0; cursor: pointer;
    transition: all var(--t-fast);
  }

  .item-action-btn:hover {
    border-color: var(--text-muted);
    color: var(--text-primary);
  }

  .item-action-btn.danger:hover {
    border-color: var(--error);
    color: var(--error);
  }

  .item-action-btn.fail:hover {
    border-color: var(--error);
    color: var(--error);
  }

  @media (max-width: 768px) {
    .streak-item {
      flex-wrap: wrap;
      gap: 8px;
      padding: var(--s2_5);
    }

    .streak-item .item-count {
      padding-right: 0;
      margin-left: auto;
    }

    .streak-item .item-actions {
      position: static;
      opacity: 1;
      pointer-events: auto;
      flex-direction: row;
      width: 100%;
      justify-content: flex-end;
      gap: 6px;
    }
  }

  .streak-item-main {
    display: flex;
    align-items: center;
    gap: 10px;
    flex: 1;
    min-width: 0;
    background: none;
    border: none;
    padding: 0;
    cursor: pointer;
    text-align: left;
    color: inherit;
    font: inherit;
}
</style>
