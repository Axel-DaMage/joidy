<script lang="ts">
  // Settings → Appearance: palette preset gallery + dynamic switching
  // controls (#1820). Presets are token data (lib/utils/palettes.ts) applied
  // through the existing CSS custom properties; the accent trio stays
  // user-overridable on top (customAccents flag in lib/stores/palettes.ts).
  import { onMount, onDestroy } from 'svelte';
  import { Palette, Eye, Check, X } from '$lib/icons';
  import { t } from 'svelte-i18n';
  import { enter } from '$lib/utils/motion';
  import {
    PALETTE_PRESETS,
    PALETTE_SWITCH_MODES,
    TIME_SLOT_IDS,
    type PaletteTheme,
    type TimeSlotId,
  } from '$lib/utils/palettes';
  import {
    palettePrefs,
    paletteResolution,
    palettePreview,
    selectPalettePreset,
    previewPalette,
    cancelPalettePreview,
    commitPalettePreview,
    setPaletteSwitchMode,
    setTimeSlot,
    setWeekdaySlot,
    toggleRotatePoolPreset,
    resetAccentsToPreset,
  } from '$lib/stores/palettes';

  // getDay() index order (0 = Sunday) → timers.dow.* short names already
  // exist in both locales.
  const DOW_KEYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'] as const;

  const SLOT_ICONS: Record<TimeSlotId, string> = {
    dawn: '🌅',
    day: '☀️',
    dusk: '🌇',
    night: '🌙',
  };

  const HOURS = Array.from({ length: 24 }, (_, h) => h);

  const rotatePool = $derived(
    $palettePrefs.rotatePool.length
      ? $palettePrefs.rotatePool
      : PALETTE_PRESETS.map((p) => p.id)
  );

  // WAI-ARIA radiogroup keyboard behavior for the custom preset cards:
  // arrows/Home/End move selection and focus together. Native radio inputs
  // already handle this for the switching-mode selector below.
  function onPresetGroupKeydown(e: KeyboardEvent) {
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(e.key)) return;
    const list = Array.from(
      (e.currentTarget as HTMLElement).querySelectorAll<HTMLButtonElement>('button[role="radio"]')
    );
    if (!list.length) return;
    e.preventDefault();
    const idx = list.findIndex((b) => b === document.activeElement);
    const cur = idx >= 0 ? idx : 0;
    let next = cur;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = (cur + 1) % list.length;
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = (cur - 1 + list.length) % list.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = list.length - 1;
    list[next]?.click();
    list[next]?.focus();
  }

  // Live preset preview (#1891): the eye toggle on each card paints the
  // preset's tokens without persisting; Confirm keeps it through the normal
  // select path, Cancel / Escape / unmount restore the committed palette.
  function onPreviewToggle(presetId: string) {
    if ($palettePreview?.presetId === presetId) cancelPalettePreview();
    else previewPalette(presetId);
  }

  // Capture phase so this fires before the panel's focusTrap Escape handler:
  // the first Escape drops the preview instead of closing Settings.
  function onWindowKeydown(e: KeyboardEvent) {
    if (e.key !== 'Escape' || !$palettePreview) return;
    e.preventDefault();
    e.stopPropagation();
    cancelPalettePreview();
  }

  onMount(() => {
    window.addEventListener('keydown', onWindowKeydown, true);
  });

  onDestroy(() => {
    window.removeEventListener('keydown', onWindowKeydown, true);
    cancelPalettePreview(); // a preview must never survive navigation
  });

  function onSlotTheme(id: TimeSlotId, e: Event) {
    const v = (e.target as HTMLSelectElement).value;
    setTimeSlot(id, { theme: v === 'auto' ? undefined : (v as PaletteTheme) });
  }

  function onWeekdayPreset(day: number, e: Event) {
    const presetId = (e.target as HTMLSelectElement).value;
    if (!presetId) {
      setWeekdaySlot(day, null);
      return;
    }
    const theme = $palettePrefs.weekdayMap[day]?.theme;
    setWeekdaySlot(day, theme ? { presetId, theme } : { presetId });
  }

  function onWeekdayTheme(day: number, e: Event) {
    const slot = $palettePrefs.weekdayMap[day];
    if (!slot) return; // a theme override only makes sense with a preset pick
    const v = (e.target as HTMLSelectElement).value;
    setWeekdaySlot(day, v === 'auto' ? { presetId: slot.presetId } : { ...slot, theme: v as PaletteTheme });
  }
</script>

<div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
  <div class="row-label">
    <Palette size={13} />
    <span id="sp-palettes-label">{$t('settings.palettes.title')}</span>
  </div>

  <!-- Preset gallery: mini preview renders the variant of the resolved theme.
       The eye toggle live-previews the preset on the whole app (#1891). -->
  <div class="preset-grid" role="radiogroup" aria-labelledby="sp-palettes-label" tabindex="-1" onkeydown={onPresetGroupKeydown}>
    {#each PALETTE_PRESETS as preset (preset.id)}
      {@const v = preset[$paletteResolution.theme]}
      {@const previewed = $palettePreview?.presetId === preset.id}
      <div class="preset-cell">
        <button
          type="button"
          class="preset-card"
          class:active={$paletteResolution.presetId === preset.id}
          class:previewed
          role="radio"
          aria-checked={$paletteResolution.presetId === preset.id}
          onclick={() => selectPalettePreset(preset.id)}
        >
          <span class="preset-preview" style="background: {v.bg}; border-color: {v.border};">
            <span class="pv-line" style="background: {v.textPrimary};"></span>
            <span class="pv-line sm" style="background: {v.textMuted};"></span>
            <span class="pv-accents">
              {#each v.accents as accent (accent)}
                <span class="pv-dot" style="background: {accent};"></span>
              {/each}
            </span>
          </span>
          <span class="preset-name mono">{$t(`settings.palettes.presets.${preset.id}`)}</span>
        </button>
        <button
          type="button"
          class="preview-toggle"
          class:previewed
          aria-pressed={previewed}
          aria-label={$t('settings.palettes.previewPreset', {
            values: { name: $t(`settings.palettes.presets.${preset.id}`) },
          })}
          title={$t('settings.palettes.preview')}
          onclick={() => onPreviewToggle(preset.id)}
        >
          <Eye size={11} />
        </button>
      </div>
    {/each}
  </div>

  <!-- Preview action bar — commits through selectPalettePreset or restores
       the committed palette -->
  {#if $palettePreview}
    <div class="preview-bar" role="status" transition:enter={{ y: 4, duration: 140 }}>
      <Eye size={12} />
      <span class="preview-label">
        {$t('settings.palettes.previewing', {
          values: { name: $t(`settings.palettes.presets.${$palettePreview.presetId}`) },
        })}
      </span>
      <button type="button" class="preview-action confirm mono" onclick={() => commitPalettePreview()}>
        <Check size={11} />
        {$t('settings.palettes.confirmPreview')}
      </button>
      <button type="button" class="preview-action mono" onclick={() => cancelPalettePreview()}>
        <X size={11} />
        {$t('settings.palettes.cancelPreview')}
      </button>
    </div>
  {/if}
  <p class="hint" style="margin-top: 0;">{$t('settings.palettes.hint')}</p>
</div>

<!-- Switching mode -->
<div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
  <div class="row-label">
    <span id="sp-mode-label">{$t('settings.palettes.mode')}</span>
  </div>
  <div class="mode-options" role="radiogroup" aria-labelledby="sp-mode-label">
    {#each PALETTE_SWITCH_MODES as mode (mode)}
      <label class="mode-option" class:active={$palettePrefs.switchMode === mode}>
        <input
          type="radio"
          name="palette-switch-mode"
          value={mode}
          checked={$palettePrefs.switchMode === mode}
          onchange={() => setPaletteSwitchMode(mode)}
        />
        <span>{$t(`settings.palettes.modes.${mode}`)}</span>
      </label>
    {/each}
  </div>
  <p class="hint" style="margin-top: 0;">{$t(`settings.palettes.modeHints.${$palettePrefs.switchMode}`)}</p>
</div>

<!-- Time-of-day schedule editor -->
{#if $palettePrefs.switchMode === 'time'}
  <div class="schedule" aria-label={$t('settings.palettes.modes.time')}>
    {#each TIME_SLOT_IDS as slotId (slotId)}
      {@const slot = $palettePrefs.timeSlots[slotId]}
      <div class="schedule-row">
        <span class="schedule-cell label mono">
          <span class="slot-icon" aria-hidden="true">{SLOT_ICONS[slotId]}</span>
          {$t(`settings.palettes.slots.${slotId}`)}
        </span>
        <select
          class="setting-input mono schedule-cell hour"
          aria-label="{$t(`settings.palettes.slots.${slotId}`)} — {$t('settings.palettes.slotHour')}"
          value={slot.hour}
          onchange={(e) => setTimeSlot(slotId, { hour: Number((e.target as HTMLSelectElement).value) })}
        >
          {#each HOURS as h (h)}
            <option value={h}>{String(h).padStart(2, '0')}:00</option>
          {/each}
        </select>
        <select
          class="setting-input mono schedule-cell preset"
          aria-label="{$t(`settings.palettes.slots.${slotId}`)} — {$t('settings.palettes.slotPreset')}"
          value={slot.presetId}
          onchange={(e) => setTimeSlot(slotId, { presetId: (e.target as HTMLSelectElement).value })}
        >
          {#each PALETTE_PRESETS as preset (preset.id)}
            <option value={preset.id}>{$t(`settings.palettes.presets.${preset.id}`)}</option>
          {/each}
        </select>
        <select
          class="setting-input mono schedule-cell theme"
          aria-label="{$t(`settings.palettes.slots.${slotId}`)} — {$t('settings.palettes.slotTheme')}"
          value={slot.theme ?? 'auto'}
          onchange={(e) => onSlotTheme(slotId, e)}
        >
          <option value="auto">{$t('settings.palettes.themeAuto')}</option>
          <option value="light">{$t('settings.themeLight')}</option>
          <option value="dark">{$t('settings.themeDark')}</option>
        </select>
      </div>
    {/each}
  </div>
{/if}

<!-- Day-of-week schedule editor -->
{#if $palettePrefs.switchMode === 'weekday'}
  <div class="schedule" aria-label={$t('settings.palettes.modes.weekday')}>
    {#each [1, 2, 3, 4, 5, 6, 0] as day (day)}
      {@const slot = $palettePrefs.weekdayMap[day]}
      <div class="schedule-row">
        <span class="schedule-cell label mono">{$t(`timers.dow.${DOW_KEYS[day]}`)}</span>
        <select
          class="setting-input mono schedule-cell preset"
          aria-label="{$t(`timers.dow.${DOW_KEYS[day]}`)} — {$t('settings.palettes.slotPreset')}"
          value={slot?.presetId ?? ''}
          onchange={(e) => onWeekdayPreset(day, e)}
        >
          <option value="">{$t('settings.palettes.inherit')}</option>
          {#each PALETTE_PRESETS as preset (preset.id)}
            <option value={preset.id}>{$t(`settings.palettes.presets.${preset.id}`)}</option>
          {/each}
        </select>
        <select
          class="setting-input mono schedule-cell theme"
          aria-label="{$t(`timers.dow.${DOW_KEYS[day]}`)} — {$t('settings.palettes.slotTheme')}"
          value={slot?.theme ?? 'auto'}
          disabled={!slot}
          onchange={(e) => onWeekdayTheme(day, e)}
        >
          <option value="auto">{$t('settings.palettes.themeAuto')}</option>
          <option value="light">{$t('settings.themeLight')}</option>
          <option value="dark">{$t('settings.themeDark')}</option>
        </select>
      </div>
    {/each}
  </div>
{/if}

<!-- Daily rotation pool -->
{#if $palettePrefs.switchMode === 'rotate'}
  <div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
    <div class="row-label">
      <span id="sp-rotate-label">{$t('settings.palettes.rotatePool')}</span>
    </div>
    <div class="pool-chips" role="group" aria-labelledby="sp-rotate-label">
      {#each PALETTE_PRESETS as preset (preset.id)}
        <button
          type="button"
          class="pool-chip mono"
          class:active={rotatePool.includes(preset.id)}
          aria-pressed={rotatePool.includes(preset.id)}
          onclick={() => toggleRotatePoolPreset(preset.id)}
        >
          {$t(`settings.palettes.presets.${preset.id}`)}
        </button>
      {/each}
    </div>
  </div>
{/if}

<!-- Custom accent override notice -->
{#if $palettePrefs.customAccents}
  <div class="custom-accents-note">
    <p class="hint" style="margin: 0;">{$t('settings.palettes.customAccents')}</p>
    <button type="button" class="reset-accents mono" onclick={() => resetAccentsToPreset()}>
      {$t('settings.palettes.resetAccents')}
    </button>
  </div>
{/if}

<style>
  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 6px 0;
  }

  .row-label {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 12px;
    color: var(--text-secondary);
  }

  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
    margin-top: 8px;
  }

  .setting-input {
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 6px 10px;
    font-size: 11px;
    color: var(--text-primary);
    outline: none;
    transition: border-color var(--t-fast);
  }
  .setting-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }
  .setting-input:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }

  /* ── Preset gallery ── */
  .preset-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(76px, 1fr));
    gap: 8px;
  }

  .preset-card {
    display: flex;
    flex-direction: column;
    gap: 5px;
    padding: 5px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    cursor: pointer;
    transition:
      border-color var(--t-fast),
      transform var(--t-fast);
  }
  .preset-card:hover {
    border-color: var(--text-muted);
  }
  .preset-card.active {
    border-color: var(--xp);
  }
  .preset-card:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }
  .preset-card.previewed {
    border-color: var(--xp);
    border-style: dashed;
  }

  /* Card + live-preview eye toggle wrapper — the eye can't nest inside the
     card button, so it overlays the preview swatch corner. */
  .preset-cell {
    position: relative;
    display: flex;
    flex-direction: column;
  }
  .preset-cell .preset-card {
    flex: 1;
  }

  .preview-toggle {
    position: absolute;
    top: 8px;
    right: 8px;
    display: flex;
    align-items: center;
    justify-content: center;
    width: 18px;
    height: 18px;
    padding: 0;
    border: 1px solid var(--border);
    border-radius: var(--r-sm);
    background: var(--elevated);
    color: var(--text-muted);
    cursor: pointer;
    /* Always discoverable (touch has no hover) — subtle until engaged. */
    opacity: 0.55;
    transition:
      opacity var(--t-fast),
      color var(--t-fast),
      border-color var(--t-fast);
  }
  .preset-cell:hover .preview-toggle,
  .preview-toggle:focus-visible,
  .preview-toggle.previewed {
    opacity: 1;
  }
  .preview-toggle:hover,
  .preview-toggle.previewed {
    color: var(--xp);
    border-color: var(--xp);
  }
  .preview-toggle:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  /* ── Preview action bar ── */
  .preview-bar {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 6px 10px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface-accent);
    color: var(--text-muted);
  }

  .preview-label {
    flex: 1;
    min-width: 0;
    font-size: 11px;
    color: var(--text-secondary);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .preview-action {
    flex-shrink: 0;
    display: flex;
    align-items: center;
    gap: 4px;
    background: none;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-secondary);
    font-size: 10px;
    padding: 4px 10px;
    cursor: pointer;
    transition:
      color var(--t-fast),
      border-color var(--t-fast);
  }
  .preview-action:hover {
    color: var(--xp);
    border-color: var(--xp);
  }
  .preview-action.confirm {
    color: var(--xp);
    border-color: var(--xp);
  }
  .preview-action:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  .preset-preview {
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: 3px;
    height: 40px;
    padding: 6px 7px;
    border: 1px solid var(--border);
    border-radius: var(--r-sm);
    overflow: hidden;
  }

  .pv-line {
    display: block;
    height: 3px;
    width: 62%;
    border-radius: 2px;
  }
  .pv-line.sm {
    width: 40%;
    height: 2px;
  }

  .pv-accents {
    display: flex;
    gap: 3px;
    margin-top: 3px;
  }
  .pv-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
  }

  .preset-name {
    font-size: 10px;
    color: var(--text-secondary);
    text-align: center;
    letter-spacing: 0.02em;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .preset-card.active .preset-name {
    color: var(--text-primary);
  }

  /* ── Switching-mode pills (same pattern as the theme-mode radios) ── */
  .mode-options {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .mode-option {
    flex: 1 1 30%;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
    padding: 6px 8px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    cursor: pointer;
    transition:
      border-color var(--t-fast),
      color var(--t-fast);
  }
  .mode-option:hover {
    border-color: var(--text-muted);
  }
  .mode-option.active {
    border-color: var(--xp);
    color: var(--text-primary);
  }
  .mode-option input {
    position: absolute;
    opacity: 0;
    width: 0;
    height: 0;
  }
  .mode-option:has(input:focus-visible) {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  /* ── Schedule editors ── */
  .schedule {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 6px 0;
  }

  .schedule-row {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .schedule-cell.label {
    width: 78px;
    flex-shrink: 0;
    font-size: 10px;
    color: var(--text-secondary);
    display: flex;
    align-items: center;
    gap: 5px;
  }

  .slot-icon {
    font-size: 12px;
    line-height: 1;
  }

  .schedule-cell.hour {
    width: 72px;
    flex-shrink: 0;
  }

  .schedule-cell.preset {
    flex: 1;
    min-width: 0;
  }

  .schedule-cell.theme {
    width: 88px;
    flex-shrink: 0;
  }

  /* ── Rotation pool chips ── */
  .pool-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .pool-chip {
    padding: 4px 10px;
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    background: var(--surface);
    color: var(--text-muted);
    font-size: 10px;
    cursor: pointer;
    transition:
      border-color var(--t-fast),
      color var(--t-fast);
  }
  .pool-chip:hover {
    border-color: var(--text-muted);
  }
  .pool-chip.active {
    border-color: var(--xp);
    color: var(--text-primary);
  }
  .pool-chip:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  /* ── Custom accents notice ── */
  .custom-accents-note {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 8px 10px;
    margin-top: 4px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface-accent);
  }

  .reset-accents {
    flex-shrink: 0;
    background: none;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-secondary);
    font-size: 10px;
    padding: 4px 10px;
    cursor: pointer;
    transition:
      color var(--t-fast),
      border-color var(--t-fast);
  }
  .reset-accents:hover {
    color: var(--xp);
    border-color: var(--xp);
  }
  .reset-accents:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }
</style>
