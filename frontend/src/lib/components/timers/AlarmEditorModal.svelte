<script lang="ts">
  import { untrack } from 'svelte';
  import { t } from 'svelte-i18n';
  import ModalDialog from '$lib/components/ModalDialog.svelte';
  import type { Alarm } from '$lib/stores/timers';
  import { ALARM_SOUNDS, type AlarmSoundId } from '$lib/utils/clockAlerts';
  import { use24HourClock } from '$lib/stores/settings';
  import PresetChips from './PresetChips.svelte';
  import TimeSpinBox from './TimeSpinBox.svelte';
  import { clampSpinValue } from './primitives';

  const {
    alarm = null,
    draft = {},
    onSave,
    onClose,
  }: {
    /** Alarm being edited; null creates one. */
    alarm?: Alarm | null;
    /** Starting values for a new alarm. */
    draft?: Partial<Alarm>;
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
  const seed = untrack(() => alarm ?? draft);
  const seedHour = seed.hour ?? 7;
  const twelveHour = untrack(() => !$use24HourClock);
  const formId = $props.id();

  let hour = $state(twelveHour ? seedHour % 12 || 12 : seedHour);
  let pm = $state(seedHour >= 12);
  const hourMin = twelveHour ? 1 : 0;
  const hourMax = twelveHour ? 12 : 23;
  let minute = $state(seed.minute ?? 0);
  let label = $state(seed.label ?? '');
  let days = $state<number[]>([...(seed.days ?? [])]);
  let snoozeMinutes = $state(seed.snoozeMinutes ?? 10);
  let sound = $state<AlarmSoundId>(seed.sound ?? 'beep');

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

  const activeRepeat = $derived(
    repeatPresets.find((p) => p.days.length === days.length && p.days.every((d) => days.includes(d)))?.id ?? null
  );

  function submit() {
    // The spin boxes clamp on blur; Enter can submit before that.
    const h = clampSpinValue(hour, hourMin, hourMax, 7);
    onSave({
      id: alarm?.id,
      hour: twelveHour ? (h % 12) + (pm ? 12 : 0) : h,
      minute: clampSpinValue(minute, 0, 59),
      label: label.trim(),
      days,
      enabled: alarm?.enabled ?? true,
      snoozeMinutes,
      sound,
    });
  }
</script>

<ModalDialog
  open
  size="sm"
  title={alarm ? $t('timers.alarm.edit') : $t('timers.alarm.new')}
  {onClose}
>
  <form
    id={formId}
    class="alarm-form"
    onsubmit={(e) => {
      e.preventDefault();
      submit();
    }}
  >
    <div class="time-picker">
      <TimeSpinBox
        bind:value={hour}
        min={hourMin}
        max={hourMax}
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
      {#if twelveHour}
        <PresetChips
          options={[
            { id: 'am', label: 'AM' },
            { id: 'pm', label: 'PM' },
          ]}
          activeId={pm ? 'pm' : 'am'}
          ariaLabel="AM / PM"
          onSelect={(opt) => (pm = opt.id === 'pm')}
        />
      {/if}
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
      <PresetChips
        options={repeatPresets}
        activeId={activeRepeat}
        ariaLabel={$t('timers.alarm.repeat')}
        onSelect={(opt) => (days = [...opt.days])}
      />
      <div class="dow-row" role="group" aria-label={$t('timers.alarm.repeatDays')}>
        {#each DOW_ORDER as d (d)}
          <button
            type="button"
            class={['tag-chip', { on: days.includes(d) }]}
            aria-pressed={days.includes(d)}
            onclick={() => toggleDay(d)}>{$t(`timers.dow.${DOW_KEYS[d]}`)}</button
          >
        {/each}
      </div>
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
  </form>

  {#snippet footer()}
    <button type="button" class="btn btn-ghost" onclick={onClose}>{$t('common.cancel')}</button>
    <button type="submit" form={formId} class="btn btn-primary">{$t('common.save')}</button>
  {/snippet}
</ModalDialog>

<style>
  .alarm-form {
    display: flex;
    flex-direction: column;
    gap: var(--s4);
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
    gap: var(--s2);
    min-width: 0;
  }
  .field-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: var(--s3);
  }
  .dow-row {
    display: grid;
    grid-template-columns: repeat(7, minmax(0, 1fr));
    gap: var(--s1);
  }
  .dow-row .tag-chip {
    justify-content: center;
    min-height: 32px;
    padding: 0;
  }
  @media (pointer: coarse), (max-width: 640px) {
    .dow-row .tag-chip {
      min-height: 40px;
    }
  }
  .dow-row .tag-chip.on {
    color: var(--xp-contrast-text, var(--bg));
    border-color: var(--xp);
    background: var(--xp);
  }
</style>
