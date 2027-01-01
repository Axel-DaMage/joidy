<script lang="ts">
  import { SvelteDate } from 'svelte/reactivity';
  import { AlarmClock, Plus, Trash2 } from '$lib/icons';
  import { t } from 'svelte-i18n';
  import { locale as localeStore } from '$lib/stores/locale';
  import { use24HourClock } from '$lib/stores/settings';
  import {
    alarmGroups,
    alarms,
    deleteAlarm,
    formatDurationShort,
    now,
    toggleAlarm,
    type Alarm,
  } from '$lib/stores/timers';
  import Switch from '$lib/components/Switch.svelte';
  import { rise, staggerDelay } from '$lib/utils/motion';
  import Panel from './Panel.svelte';

  const {
    onEdit,
    onNew,
  }: {
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onEdit: (alarm: Alarm) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onNew: (draft?: Partial<Alarm>) => void;
  } = $props();

  // Teach by example: each one opens the editor already filled in.
  const suggestions = $derived(
    [
      { id: 'wake', hour: 7, minute: 0, days: [1, 2, 3, 4, 5] },
      { id: 'lunch', hour: 13, minute: 0, days: [0, 1, 2, 3, 4, 5, 6] },
      { id: 'sleep', hour: 22, minute: 30, days: [0, 1, 2, 3, 4, 5, 6] },
    ].map(({ id, ...draft }) => ({ ...draft, label: $t(`timers.alarm.suggest.${id}`) }))
  );

  const DOW_KEYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'];
  const DAY_MS = 24 * 3600_000;

  function formatTime(a: Pick<Alarm, 'hour' | 'minute'>): string {
    const d = new SvelteDate();
    d.setHours(a.hour, a.minute, 0, 0);
    return d.toLocaleTimeString($localeStore, {
      hour: '2-digit',
      minute: '2-digit',
      hour12: !$use24HourClock,
    });
  }

  function repeatSummary(a: Pick<Alarm, 'days'>): string {
    const days = [...a.days].sort();
    if (days.length === 0) return $t('timers.repeat.once');
    if (days.length === 7) return $t('timers.repeat.daily');
    if (days.length === 5 && days.every((d) => d >= 1 && d <= 5))
      return $t('timers.repeat.weekdays');
    if (days.length === 2 && days.includes(0) && days.includes(6))
      return $t('timers.repeat.weekends');
    return days.map((d) => $t(`timers.dow.${DOW_KEYS[d]}`)).join(', ');
  }

  /** "in 7h 23m" — or weekday + time once the fire date is beyond today
   *  (relative hour counts get unwieldy past ~24h). */
  function nextFireLabel(at: number): string {
    const delta = at - $now;
    if (delta < DAY_MS) {
      return $t('timers.alarm.nextIn', { values: { time: formatDurationShort(delta) } });
    }
    const d = new Date(at);
    const day = d.toLocaleDateString($localeStore, { weekday: 'short' });
    const time = d.toLocaleTimeString($localeStore, {
      hour: '2-digit',
      minute: '2-digit',
      hour12: !$use24HourClock,
    });
    return `${day} ${time}`;
  }
</script>

{#snippet row(a: Alarm, i: number, at?: number)}
  <li class={['alarm-row', { off: at === undefined }]} in:rise={{ delay: staggerDelay(i, { step: 40 }) }}>
    <button type="button" class="alarm-main" title={$t('timers.alarm.edit')} onclick={() => onEdit(a)}>
      <span class="alarm-time mono">{formatTime(a)}</span>
      <span class="alarm-meta">
        <span class="alarm-label">{a.label || $t('timers.alert.alarmTitle')}</span>
        <span class="caption">
          {repeatSummary(a)}{#if at !== undefined}&nbsp;· {nextFireLabel(at)}{/if}{#if a.snoozedUntil}&nbsp;·
            <span class="snoozed">{$t('timers.alarm.snoozed')}</span>{/if}
        </span>
      </span>
    </button>
    <Switch
      checked={a.enabled}
      title={$t('timers.alarm.toggle')}
      ariaLabel="{$t('timers.alarm.toggle')}: {formatTime(a)} {a.label}"
      onchange={(enabled) => toggleAlarm(a.id, enabled)}
    />
    <button
      type="button"
      class="btn btn-ghost btn-icon"
      title={$t('common.delete')}
      aria-label="{$t('common.delete')}: {formatTime(a)} {a.label}"
      onclick={() => deleteAlarm(a.id)}><Trash2 size={14} /></button
    >
  </li>
{/snippet}

<Panel icon={AlarmClock} title={$t('timers.sections.alarms')} order={2} fill>
  {#snippet actions()}
    <button type="button" class="btn btn-ghost" onclick={() => onNew()}>
      <Plus size={14} />
      {$t('timers.alarm.new')}
    </button>
  {/snippet}

  {#if $alarms.length === 0}
    <div class="empty">
      <ul class="alarm-list" aria-label={$t('timers.alarm.suggestions')}>
        {#each suggestions as s (s.label)}
          <li class="alarm-row">
            <button type="button" class="alarm-main" onclick={() => onNew(s)}>
              <span class="alarm-time mono">{formatTime(s)}</span>
              <span class="alarm-meta">
                <span class="alarm-label">{s.label}</span>
                <span class="caption">{repeatSummary(s)}</span>
              </span>
              <span class="add"><Plus size={15} /></span>
            </button>
          </li>
        {/each}
      </ul>
    </div>
  {:else}
    <ul class="alarm-list">
      {#each $alarmGroups.upcoming as entry, i (entry.alarm.id)}
        {@render row(entry.alarm, i, entry.at)}
      {/each}
    </ul>
    {#if $alarmGroups.inactive.length > 0}
      <h3 class="label">{$t('timers.alarm.inactive')}</h3>
      <ul class="alarm-list">
        {#each $alarmGroups.inactive as a, i (a.id)}
          {@render row(a, i)}
        {/each}
      </ul>
    {/if}
  {/if}
</Panel>

<style>
  .empty {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
  }
  h3 {
    margin: var(--s3) 0 var(--s1);
  }
  .alarm-list {
    margin: 0;
    padding: 0;
    list-style: none;
  }
  .alarm-row {
    display: flex;
    align-items: center;
    gap: var(--s1);
    border-bottom: 1px solid var(--border-light);
  }
  .alarm-row:last-child {
    border-bottom: none;
  }
  .alarm-row:hover {
    background: var(--hover);
  }
  .alarm-row.off .alarm-main {
    opacity: 0.55;
  }
  /* Chip-sized icon button (~32px) matching the other timers controls; the
     40px tap target survives as a transparent overlay (#2288). */
  .alarm-row .btn-icon {
    position: relative;
    width: 32px;
    height: 32px;
    flex-shrink: 0;
  }
  .alarm-row .btn-icon::before {
    content: '';
    position: absolute;
    inset: -4px;
  }
  .alarm-main {
    flex: 1;
    min-width: 0;
    display: flex;
    align-items: center;
    gap: var(--s3);
    padding: var(--s2_5) var(--s1);
    border: none;
    background: none;
    text-align: left;
    cursor: pointer;
  }
  .alarm-time {
    font-size: 20px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
    color: var(--text-primary);
  }
  .alarm-meta {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
  }
  .alarm-label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 13px;
    color: var(--text-primary);
  }
  .add {
    display: flex;
    margin-left: auto;
    color: var(--text-muted);
  }
  .alarm-main:hover .add {
    color: var(--xp-text);
  }
  .snoozed {
    color: var(--xp-text);
  }
</style>
