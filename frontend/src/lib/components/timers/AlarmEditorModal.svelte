<script lang="ts">
  import { fromAction } from 'svelte/attachments';
  import { untrack } from 'svelte';
  import { backdropIn, dialogIn } from '$lib/utils/motion';
  import { X } from '$lib/icons';
  import { t } from 'svelte-i18n';
  import { focusTrap } from '$lib/actions/focusTrap';
  import type { Alarm } from '$lib/stores/timers';
  import { ALARM_SOUNDS, type AlarmSoundId } from '$lib/utils/clockAlerts';
  import { use24HourClock } from '$lib/stores/settings';
  import PresetChips from './PresetChips.svelte';
  import TimeSpinBox from './TimeSpinBox.svelte';

  const {
    alarm = null,
    onSave,
    onClose,
  }: {
    alarm?: Alarm | null;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSave: (payload: Omit<Alarm, 'id'> & { id?: string }) => void;
    onClose: () => void;
  } = $props();

  // Monday-first order matching mobile clock apps.
  const DOW_ORDER = [1, 2, 3, 4, 5, 6, 0];
  const DOW_KEYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'];
  const SNOOZE_OPTIONS = [5, 10, 15];

  // The page remounts this modal per edit session ({#if editorOpen}), so the
  // form seeds from a one-time snapshot of the prop — live reactivity is
  // neither needed nor wanted here.
  const seed = untrack(() => alarm);

  let hour = $state(seed?.hour ?? 7);
  let minute = $state(seed?.minute ?? 0);
  let label = $state(seed?.label ?? '');
  let days = $state<number[]>(seed ? [...seed.days] : []);
  let snoozeMinutes = $state(seed?.snoozeMinutes ?? 10);
  let sound = $state<AlarmSoundId>(seed?.sound ?? 'beep');

  function toggleDay(d: number) {
    days = days.includes(d) ? days.filter((x) => x !== d) : [...days, d].sort();
  }

  // Repeat quick-sets rendered through the shared PresetChips primitive (#2092).
  const repeatPresets = $derived([
    { id: 'once', label: $t('timers.repeat.once'), days: [] as number[] },
    { id: 'daily', label: $t('timers.repeat.daily'), days: [0, 1, 2, 3, 4, 5, 6] },
    { id: 'weekdays', label: $t('timers.repeat.weekdays'), days: [1, 2, 3, 4, 5] },
    { id: 'weekends', label: $t('timers.repeat.weekends'), days: [0, 6] },
  ]);

  function clampHour() {
    const max = $use24HourClock ? 23 : 12;
    const min = $use24HourClock ? 0 : 1;
    if (!Number.isFinite(hour)) hour = 7;
    hour = Math.max(min, Math.min(max, Math.round(hour)));
  }
  function clampMinute() {
    if (!Number.isFinite(minute)) minute = 0;
    minute = Math.max(0, Math.min(59, Math.round(minute)));
  }

  function submit() {
    clampHour();
    clampMinute();
    onSave({
      id: alarm?.id,
      hour,
      minute,
      label: label.trim(),
      days,
      enabled: alarm?.enabled ?? true,
      snoozeMinutes,
      sound,
    });
  }

  function onKeydown(e: KeyboardEvent) {
    if (e.key === 'Enter' && (e.target as HTMLElement)?.tagName !== 'BUTTON') {
      e.preventDefault();
      submit();
    }
  }
</script>

<div class="modal-backdrop" role="presentation" transition:backdropIn={{ duration: 150 }} onclick={onClose}>
  <div
    class="alarm-modal"
    role="dialog"
    aria-modal="true"
    tabindex="-1"
    aria-label={$t('timers.alarm.editorTitle')}
    transition:dialogIn={{ duration: 200 }}
    {@attach fromAction(focusTrap, () => ({ onEscape: onClose }))}
    onclick={(e) => e.stopPropagation()}
    onkeydown={onKeydown}
  >
    <div class="modal-head">
      <h3>{alarm ? $t('timers.alarm.edit') : $t('timers.alarm.new')}</h3>
      <button type="button" class="btn btn-ghost btn-icon" aria-label={$t('common.close')} onclick={onClose}>
        <X size={16} />
      </button>
    </div>

    <div class="time-picker">
      <TimeSpinBox
        bind:value={hour}
        min={$use24HourClock ? 0 : 1}
        max={$use24HourClock ? 23 : 12}
        ariaLabel={$t('timers.alarm.hour')}
        stepUpLabel={$t('timers.timer.stepUp')}
        stepDownLabel={$t('timers.timer.stepDown')}
        pad
      />
      <span class="time-sep mono">:</span>
      <TimeSpinBox
        bind:value={minute}
        max={59}
        ariaLabel={$t('timers.alarm.minute')}
        stepUpLabel={$t('timers.timer.stepUp')}
        stepDownLabel={$t('timers.timer.stepDown')}
        pad
      />
    </div>

    <label class="field">
      <span class="label">{$t('timers.alarm.label')}</span>
      <input
        class="input"
        type="text"
        maxlength="80"
        placeholder={$t('timers.alarm.labelPlaceholder')}
        bind:value={label}
      />
    </label>

    <div class="field">
      <span class="label">{$t('timers.alarm.repeat')}</span>
      <div class="dow-row" role="group" aria-label={$t('timers.alarm.repeat')}>
        {#each DOW_ORDER as d (d)}
          <button
            type="button"
            class={['dow-chip', { on: days.includes(d) }]}
            aria-pressed={days.includes(d)}
            onclick={() => toggleDay(d)}>{$t(`timers.dow.${DOW_KEYS[d]}`)}</button
          >
        {/each}
      </div>
      <PresetChips
        options={repeatPresets}
        ariaLabel={$t('timers.alarm.repeat')}
        onSelect={(opt) => (days = [...opt.days])}
      />
    </div>

    <div class="field-grid">
      <label class="field">
        <span class="label">{$t('timers.alarm.snooze')}</span>
        <select class="input" bind:value={snoozeMinutes}>
          {#each SNOOZE_OPTIONS as m (m)}
            <option value={m}>{$t('timers.alarm.snoozeMins', { values: { minutes: m } })}</option>
          {/each}
        </select>
      </label>
      <label class="field">
        <span class="label">{$t('timers.alarm.sound')}</span>
        <select class="input" bind:value={sound}>
          {#each ALARM_SOUNDS as s (s)}
            <option value={s}>{$t(`timers.sounds.${s}`)}</option>
          {/each}
        </select>
      </label>
    </div>

    <div class="modal-actions">
      <button type="button" class="btn btn-ghost" onclick={onClose}
        >{$t('common.cancel')}</button
      >
      <button type="button" class="btn btn-primary" onclick={submit}>{$t('common.save')}</button>
    </div>
  </div>
</div>

<style>
  .modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.6);
    backdrop-filter: blur(2px);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: var(--z-modal);
    padding: var(--s4);
  }
  /* Modal conventions from ModalDialog: elevated surface, large radius,
     drop shadow, hairline header/footer separators. */
  .alarm-modal {
    width: 100%;
    max-width: 400px;
    max-height: 90vh;
    overflow-y: auto;
    padding: var(--s4);
    display: flex;
    flex-direction: column;
    gap: var(--s4);
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r-xl);
    box-shadow: 0 20px 50px rgba(0, 0, 0, 0.5);
  }
  .modal-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding-bottom: var(--s3);
    border-bottom: 1px solid var(--border);
  }
  .modal-head h3 {
    margin: 0;
    font-size: 15px;
    font-weight: 600;
    color: var(--text-primary);
  }
  .time-picker {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--s2);
  }
  .time-sep {
    font-size: 20px;
    font-weight: 600;
    color: var(--text-muted);
  }
  .field {
    display: flex;
    flex-direction: column;
    gap: var(--s1_5);
  }
  .field-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: var(--s2_5);
  }
  .dow-row {
    display: flex;
    gap: var(--s1_5);
    flex-wrap: wrap;
  }
  .dow-chip {
    width: 38px;
    height: 38px;
    border-radius: 50%;
    border: 1px solid var(--border);
    background: transparent;
    color: var(--text-muted);
    font-size: 11px;
    cursor: pointer;
    transition:
      background var(--t-fast),
      border-color var(--t-fast),
      color var(--t-fast);
  }
  .dow-chip:hover {
    color: var(--text-primary);
    border-color: var(--text-muted);
  }
  .dow-chip:focus-visible {
    outline: 1px solid var(--xp);
    outline-offset: 2px;
  }
  .dow-chip.on {
    background: var(--xp);
    border-color: var(--xp);
    color: var(--xp-contrast-text, var(--bg));
    font-weight: 600;
  }
  .modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: var(--s2);
    padding-top: var(--s3);
    border-top: 1px solid var(--border);
  }
  @media (prefers-reduced-motion: reduce) {
    .dow-chip {
      transition: none;
    }
  }
</style>
