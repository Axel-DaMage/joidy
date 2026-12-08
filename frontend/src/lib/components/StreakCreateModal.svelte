<script module lang="ts">
  export interface StreakSavePayload {
    name: string; emoji: string; icon: string; description: string;
    color: string; theme: string; category: string;
    start_date: string | null; target_date: string | null;
    offset: number; frequency: string; frequency_days: number;
    snowball_mode: boolean;
    freeze_count: number;
  }
</script>

<script lang="ts">
  import X from 'lucide-svelte/icons/x';
  import Calendar from 'lucide-svelte/icons/calendar';
  import Lock from 'lucide-svelte/icons/lock';
  import Snowflake from 'lucide-svelte/icons/snowflake';
  import Target from 'lucide-svelte/icons/target';
  import Clock from 'lucide-svelte/icons/clock';
  import Archive from 'lucide-svelte/icons/archive';
  import StreakIcon from '$lib/components/StreakIcon.svelte';
  import LazyIconPicker from '$lib/components/LazyIconPicker.svelte';
  import type { PersonalStreak } from '$lib/api';
  import { suggestEmoji, suggestIcon, suggestIconKey } from '$lib/utils/iconSuggest';
  import { liquidGlass } from '$lib/actions/liquidGlass';
  import { focusTrap } from '$lib/actions/focusTrap';
  import { getContrastColor } from '$lib/stores/settings';
  import { t } from 'svelte-i18n';

  interface Props {
    open?: boolean;
    editStreak?: PersonalStreak | null;
    onclose?: () => void;
    onsave?: (data: StreakSavePayload) => void;
    onarchive?: () => void;
  }

  let {
    open = $bindable(false),
    editStreak = null,
    onclose = undefined,
    onsave = undefined,
    onarchive = undefined,
  }: Props = $props();

  // ── Form state ──────────────────────────────────────────────────────────────
  let name = $state('');
  let emoji = $state('🔥');
  let icon = $state('');
  let description = $state('');
  let color = $state('#c8a96e');
  let theme = $state('solid');
  let category = $state('general');
  let startDate = $state(new Date().toISOString().split('T')[0]);
  let targetDate = $state('');
  let offset = $state(0);
  let frequency = $state('daily');
  let frequencyDays = $state(1);
  let snowballMode = $state(false);
  let freezeCount = $state(0);
  let useIcon = $state(false);
  // #1092 — la elección manual del usuario no se sobreescribe
  let emojiManual = $state(false);
  let iconManual = $state(false);

  // ── Presets ─────────────────────────────────────────────────────────────────
  const COLOR_PRESETS = [
    { name: 'Rojo',     hex: '#ef4444' },
    { name: 'Coral',    hex: '#f97316' },
    { name: 'Ámbar',    hex: '#f59e0b' },
    { name: 'Lima',     hex: '#84cc16' },
    { name: 'Esmeralda',hex: '#10b981' },
    { name: 'Cian',     hex: '#06b6d4' },
    { name: 'Azul',     hex: '#3b82f6' },
    { name: 'Violeta',  hex: '#8b5cf6' },
    { name: 'Rosa',     hex: '#ec4899' },
    { name: 'Slate',    hex: '#64748b' },
  ];

  const EMOJIS = Array.from(new Set([
    '🔥','💪','🏃','🚴','🏊','🏋️','🤸','🧘','⛹️','🤾','🏌️','⛷️','🏂','🪂',
    '❤️','💚','💙','💛','🧠','👁️','👂','👃','💊','💉','🩹','🩺',
    '📚','📖','📝','✍️','📓','📔','📕','📗','📘','🖊️','🖍️','📜','📋','🗂️',
    '🎨','🎭','🎬','🎤','🎧','🎵','🎶','🎸','🎹','🎺','🎷','📸','🖼️',
    '🌿','🍀','🌱','🌲','🌳','🌴','🌵','🌾','🌻','🌺','🌸','🌼','🌷','🌹','🌎',
    '🍎','🍊','🍋','🍌','🍇','🍓','🥗','🥙','🍕','🍔','🍟','🌮','☕','🍵',
    '💻','📱','⌚','🎮','🧩','🪀','🪁','🎯','🔐','🔒','🔓','🔑','⚙️','🔧','🔨','⚒️',
    '✈️','🚂','🚗','🚙','🚕','🚌','🚎','🏎️','🚓','🚑','🚒','🚐','🛻','🚚','🚛','🚜',
    '☀️','🌤️','⛅','🌥️','☁️','🌦️','🌧️','⛈️','🌩️','🌨️','❄️','☃️','⛄','🌊','💧','💦',
    '😀','😃','😄','😁','😆','😊','☺️','😉','😌','😚','😍','🤩','😘','🥰','😏','😐',
    '🥇','🥈','🥉','🏆','🎖️','🏅','⭐','🌟','✨','💫','🎊','🎉','🎁'
  ]));

  // Auto-calculate offset from start_date to today
  function calculateDaysBetween(fromDate: string, toDate: string): number {
    const from = new Date(fromDate);
    const to = new Date(toDate);
    // Use Math.max(0, ...) to ensure we don't have negative offset if date is in the future
    const diffTime = to.getTime() - from.getTime();
    const diffDays = Math.floor(diffTime / (1000 * 60 * 60 * 24));
    return Math.max(0, diffDays);
  }

  $effect(() => {
    if (startDate && !editStreak) {
      const today = new Date().toISOString().split('T')[0];
      offset = calculateDaysBetween(startDate, today);
    }
  });

  const CATEGORIES = [
    { id: 'general',     label: 'General',     icon: 'Layers' },
    { id: 'salud',       label: 'Salud',       icon: 'Heart' },
    { id: 'estudio',     label: 'Estudio',     icon: 'BookOpen' },
    { id: 'fitness',     label: 'Fitness',     icon: 'Dumbbell' },
    { id: 'creatividad', label: 'Creatividad', icon: 'Palette' },
    { id: 'habito',      label: 'Hábito',      icon: 'Repeat' },
    { id: 'trabajo',     label: 'Trabajo',     icon: 'Briefcase' },
  ];

  const THEMES = [
    { id: 'solid',    label: 'Sólido' },
    { id: 'gradient', label: 'Gradiente' },
    { id: 'glow',     label: 'Radiante' },
    { id: 'minimal',  label: 'Minimal' },
    { id: 'lcd',      label: 'Retro' },
    { id: 'neon',     label: 'Neon' },
    { id: 'glass',    label: 'Glass' },
    { id: 'sketch',   label: 'Sketch' },
  ];

  // ── Sections ────────────────────────────────────────────────────────────────
  let activeSection = $state('basics');

  // ── Lifecycle ───────────────────────────────────────────────────────────────
  $effect(() => {
    if (open && editStreak) {
      name = editStreak.name;
      emoji = editStreak.emoji;
      icon = editStreak.icon || '';
      useIcon = !!editStreak.icon;
      description = editStreak.description;
      color = editStreak.color || '#c8a96e';
      theme = editStreak.theme || 'solid';
      category = editStreak.category || 'general';
      startDate = editStreak.start_date || new Date().toISOString().split('T')[0];
      targetDate = editStreak.target_date || '';
      offset = editStreak.offset;
      frequency = editStreak.frequency || 'daily';
      frequencyDays = editStreak.frequency_days || 1;
      snowballMode = !!editStreak.snowball_mode;
      freezeCount = editStreak.freeze_count || 0;
      emojiManual = true;
      iconManual = true;
    } else if (open) {
      resetForm();
    }
    if (open) activeSection = 'basics';
  });

  function resetForm() {
    name = ''; emoji = '🔥'; icon = ''; useIcon = false;
    emojiManual = false; iconManual = false;
    description = ''; color = '#c8a96e'; theme = 'solid';
    category = 'general'; startDate = new Date().toISOString().split('T')[0];
    targetDate = ''; offset = 0; frequency = 'daily';
    frequencyDays = 1; snowballMode = false; freezeCount = 0;
  }

  function close() { onclose?.(); }

  function save() {
    if (!name.trim()) return;
    onsave?.({
      name: name.trim(),
      emoji: useIcon ? '' : emoji,
      icon: useIcon ? icon : '',
      description,
      color,
      theme,
      category,
      start_date: startDate || null,
      target_date: targetDate || null,
      offset,
      frequency,
      frequency_days: Math.max(1, frequencyDays),
      snowball_mode: snowballMode,
      freeze_count: freezeCount,
    });
    // Don't call close() here — let the parent close after it processes save
  }

  function archive() {
    onarchive?.();
  }

  function onBackdrop(e: MouseEvent) {
    if (e.target === e.currentTarget) close();
  }

  let isEdit = $derived(!!editStreak);
  // System streaks (e.g. daily_ritual): only cosmetics are editable — the
  // streak's rules (name, frequency, dates, freezes, snowball) are locked
  // server-side and rendered read-only here (#1815).
  const isSystem = $derived(!!editStreak?.is_system);
  let canSave = $derived(name.trim().length > 0);

  // #1092 — sugerencia automática de icono/emoji al escribir el nombre
  let suggestedEmoji = $derived(suggestEmoji(name, '🔥'));
  let suggestedIcon = $derived(suggestIcon(name, 'Flame'));
  let hasSuggestion = $derived(suggestIconKey(name) !== null);
  $effect(() => {
    if (!emojiManual) emoji = suggestedEmoji;
    if (!iconManual) icon = suggestedIcon;
  });

  function useSuggested() {
    if (useIcon) {
      icon = suggestedIcon;
      iconManual = false;
    } else {
      emoji = suggestedEmoji;
      emojiManual = false;
    }
  }

  let previewStyle = $derived(`--theme-ac: ${color};`);

  function previewFreqLabel(): string {
    if (frequency === 'weekly') return $t('streakCreateModal.weekly');
    if (frequency === 'monthly') return $t('streakCreateModal.monthly');
    if (frequency === 'every_n' && frequencyDays > 1) {
      return $t('streaks.everyNDays', { values: { n: frequencyDays } });
    }
    return $t('streakCreateModal.daily');
  }
</script>

{#if open}
  <!-- svelte-ignore a11y_click_events_have_key_events -->
  <!-- svelte-ignore a11y_no_static_element_interactions -->
  <div class="modal-backdrop" role="presentation" onclick={onBackdrop}>
    <!-- svelte-ignore a11y_click_events_have_key_events -->
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <div
      class="modal-panel"
      role="dialog"
      tabindex="-1"
      aria-modal="true"
      aria-labelledby="streak-modal-title"
      use:focusTrap={{ initialFocus: '#streak-modal-name', onEscape: close }}
      onclick={(e) => e.stopPropagation()}
    >
      <div class="modal-header">
        <span id="streak-modal-title" class="modal-title mono">{isEdit ? 'EDITAR RACHA' : 'NUEVA RACHA'}</span>
        <button class="close-btn" onclick={close} aria-label={$t('streakCreateModal.close')}><X size={14} /></button>
      </div>

      {#if isSystem}
        <div class="system-lock-hint" role="note">
          <Lock size={12} />
          <span>{$t('streakCreateModal.systemLockedHint')}</span>
        </div>
      {/if}

      <div class="modal-body">
        <div class="modal-grid">
          <!-- Left column: hard data -->
          <div class="modal-col modal-col-data">
            <div class="field">
              <label for="streak-modal-name">{$t('streakCreateModal.name')}</label>
              <input id="streak-modal-name" bind:value={name} placeholder={$t('streakCreateModal.namePlaceholder')} disabled={isSystem} />
            </div>

            <div class="field">
              <label for="streak-modal-desc">{$t('streakCreateModal.description')} <span class="optional">{$t('streakCreateModal.optional')}</span></label>
              <input id="streak-modal-desc" bind:value={description} placeholder={$t('streakCreateModal.descriptionPlaceholder')} />
            </div>

            <div class="field">
              <span class="field-label">{$t('streakCreateModal.frequency')}</span>
              <div class="freq-row">
                <button class="freq-btn" class:selected={frequency === 'daily'} aria-pressed={frequency === 'daily'} disabled={isSystem} onclick={() => { frequency = 'daily'; frequencyDays = 1; }}>{$t('streakCreateModal.daily')}</button>
                <button class="freq-btn" class:selected={frequency === 'weekly'} aria-pressed={frequency === 'weekly'} disabled={isSystem} onclick={() => { frequency = 'weekly'; frequencyDays = 1; }}>{$t('streakCreateModal.weekly')}</button>
                <button class="freq-btn" class:selected={frequency === 'monthly'} aria-pressed={frequency === 'monthly'} disabled={isSystem} onclick={() => { frequency = 'monthly'; frequencyDays = 1; }}>{$t('streakCreateModal.monthly')}</button>
                <button class="freq-btn" class:selected={frequency === 'every_n'} aria-pressed={frequency === 'every_n'} disabled={isSystem} onclick={() => { frequency = 'every_n'; }}>{$t('streakCreateModal.everyN')}</button>
              </div>
            </div>

            {#if frequency === 'every_n'}
              <div class="freq-n-row">
                <span class="freq-n-label">{$t('streakCreateModal.every')}</span>
                <input type="number" bind:value={frequencyDays} min="1" max="365" class="freq-n-input" disabled={isSystem} aria-label={$t('streakCreateModal.everyNDays')} />
                <span class="freq-n-label">{$t('streakCreateModal.days')}</span>
              </div>
            {/if}

            <div class="field">
              <label for="streak-modal-start-date"><Calendar size={11} /> Fecha de inicio</label>
              <input id="streak-modal-start-date" type="date" bind:value={startDate} disabled={isEdit} />
            </div>

            <div class="field">
              <label for="streak-modal-target-date"><Target size={11} /> Fecha objetivo <span class="optional">(op.)</span></label>
              <input id="streak-modal-target-date" type="date" bind:value={targetDate} disabled={isSystem} />
            </div>

            <div class="field">
              <label for="streak-modal-offset"><Clock size={11} /> Días desde inicio</label>
              <input id="streak-modal-offset" type="number" bind:value={offset} min="0" disabled={isEdit} placeholder={$t('streakCreateModal.offsetPlaceholder')} />
              <span class="field-hint">{isEdit ? 'Este valor no se puede modificar una vez creada la racha' : 'Se calcula automáticamente desde la fecha de inicio'}</span>
            </div>

            <div class="field">
              <label for="streak-modal-freezes"><Snowflake size={11} /> Freezes (escudos)</label>
              <input id="streak-modal-freezes" type="number" bind:value={freezeCount} min="0" max="30" disabled={isSystem} />
              <span class="field-hint">{$t('streakCreateModal.freezeHint')}</span>
            </div>

            <div class="field">
              <label class="checkbox-label">
                <input type="checkbox" bind:checked={snowballMode} class="snowball-checkbox" disabled={isSystem} />
                <span>Modo persistente / Bola de nieve (nunca falla)</span>
              </label>
              <span class="field-hint">Si omites algún día, la racha nunca se reinicia ni se rompe; se conserva para seguir acumulando.</span>
            </div>

            <div class="field">
              <span class="field-label">{$t('streakCreateModal.visualTheme')}</span>
              <div class="theme-grid">
                {#each THEMES as themeOpt}
                  <button class="theme-btn" class:selected={theme === themeOpt.id} aria-pressed={theme === themeOpt.id} onclick={() => theme = themeOpt.id}>
                    {themeOpt.label}
                  </button>
                {/each}
              </div>
            </div>
          </div>

          <!-- Right column: preview + customization -->
          <div class="modal-col modal-col-preview">
            <div
              class="preview-card"
              class:theme-solid={theme === 'solid'}
              class:theme-gradient={theme === 'gradient'}
              class:theme-glow={theme === 'glow'}
              class:theme-minimal={theme === 'minimal'}
              class:theme-lcd={theme === 'lcd'}
              class:theme-neon={theme === 'neon'}
              class:theme-glass={theme === 'glass'}
              class:theme-sketch={theme === 'sketch'}
              style={previewStyle}
              use:liquidGlass={{ enabled: theme === 'glass' }}
            >
              <div class="preview-icon">
                {#if useIcon && icon}
                  <StreakIcon name={icon} size={24} />
                {:else}
                  <span class="preview-emoji">{emoji}</span>
                {/if}
              </div>
              <div class="preview-info">
                <span class="preview-name">{name || 'Nombre de la racha'}</span>
                <span class="preview-meta mono">{name ? previewFreqLabel() : $t('streakCreateModal.frequencyPlaceholder')}</span>
              </div>
            </div>

            <div class="field">
              <span class="field-label">{$t('streakCreateModal.icon')}</span>
              {#if hasSuggestion && (useIcon ? icon !== suggestedIcon : emoji !== suggestedEmoji)}
                <button type="button" class="icon-suggest-btn" onclick={useSuggested}>usar sugerencia</button>
              {/if}
              <div class="icon-toggle-row">
                <button class="icon-type-btn" class:selected={!useIcon} onclick={() => useIcon = false}>{$t('streakCreateModal.emoji')}</button>
                <button class="icon-type-btn" class:selected={useIcon} onclick={() => { useIcon = true; if (!icon) icon = 'Flame'; }}>{$t('streakCreateModal.icon')}</button>
              </div>
            </div>

            {#if !useIcon}
              <div class="field icon-picker-field">
                <div class="emoji-grid">
                  {#each EMOJIS as e}
                    <button class="emoji-btn" class:selected={emoji === e} aria-pressed={emoji === e} onclick={() => { emoji = e; emojiManual = true; }}>{e}</button>
                  {/each}
                </div>
              </div>
            {:else}
              <div class="field icon-picker-field">
                <LazyIconPicker selected={icon} color={color} onSelect={(ic) => { icon = ic; iconManual = true; }} />
              </div>
            {/if}

            <div class="field">
              <span class="field-label">{$t('streakCreateModal.color')}</span>
              <div class="color-grid">
                {#each COLOR_PRESETS as c}
                  <button
                    class="color-btn"
                    class:selected={color === c.hex}
                    style="--btn-color: {c.hex}; background: {c.hex};"
                    onclick={() => color = c.hex}
                    title={c.name}
                    aria-label={c.name}
                  ></button>
                {/each}
              </div>
              <div class="color-manual-row">
                <div class="color-swatch-wrapper" style="background: {color};">
                  <input
                    type="color"
                    class="color-swatch"
                    value={color}
                    oninput={(e) => color = e.currentTarget.value}
                    aria-label={$t('streakCreateModal.streakColor')}
                  />
                </div>
                <input
                  type="text"
                  class="hex-input mono"
                  maxlength="7"
                  bind:value={color}
                  placeholder="#c8a96e"
                  aria-label={$t('streakCreateModal.streakColorHex')}
                />
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="modal-footer" class:theme-sketch={theme === 'sketch'} class:theme-glow={theme === 'glow'} class:theme-gradient={theme === 'gradient'} class:theme-neon={theme === 'neon'}>
        {#if isEdit && !isSystem}
          <button class="btn-archive" onclick={archive} title={editStreak?.is_archived ? 'Desarchivar racha' : 'Archivar racha'}>
            <Archive size={14} />
            {editStreak?.is_archived ? 'Desarchivar' : 'Archivar'}
          </button>
        {/if}
        <button class="btn-cancel" onclick={close}>{$t('streakCreateModal.cancel')}</button>
        <button class="btn-save" disabled={!canSave} onclick={save} style="--btn-color: {color};">
          {isEdit ? $t('streakCreateModal.update') : $t('streakCreateModal.create')}
        </button>
      </div>
    </div>
  </div>
{/if}

<style>
  .modal-backdrop {
    position: fixed; inset: 0; z-index: var(--z-overlay);
    background: rgba(0,0,0,0.75); backdrop-filter: blur(4px);
    display: flex; align-items: center; justify-content: center;
  }

  .modal-panel {
    width: 760px;
    height: auto;
    max-width: calc(100vw - 24px);
    max-height: calc(100vh - 24px);
    background: var(--bg); border: 1px solid var(--border);
    border-radius: 12px; display: flex; flex-direction: column;
    overflow: hidden;
    transition: height 0.25s ease;
  }

  .modal-header {
    display: flex; align-items: center; justify-content: space-between;
    padding: 16px 20px; border-bottom: 1px solid var(--border);
  }

  .modal-title {
    font-size: 11px; letter-spacing: 0.1em; color: var(--text-secondary);
  }

  .close-btn {
    background: none; border: none; color: var(--text-muted);
    cursor: pointer; padding: 4px; display: flex; border-radius: var(--r);
  }
  .close-btn:hover { color: var(--text-primary); }

  .system-lock-hint {
    display: flex; align-items: center; gap: 8px;
    padding: 8px 20px;
    font-size: 11px;
    color: var(--text-muted);
    background: color-mix(in srgb, var(--xp) 7%, var(--surface));
    border-bottom: 1px solid var(--border);
  }

  .modal-body {
    overflow-y: auto;
    padding: 20px;
    display: flex; flex-direction: column; gap: 16px;
  }

  .modal-grid {
    display: grid;
    grid-template-columns: 0.85fr 1.15fr;
    gap: 20px;
  }

  .modal-col {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }

  /* Preview card */
  .preview-card {
    display: flex; align-items: center; gap: 16px;
    padding: 18px 20px;
    border: 1px solid var(--border);
    border-radius: 10px;
    background: var(--surface);
    position: relative;
    overflow: hidden;
    isolation: isolate;
    transition: all 0.2s ease;
  }

  .preview-card > * {
    position: relative;
    z-index: 1;
  }

  .preview-card::before {
    content: '';
    position: absolute;
    inset: 0;
    pointer-events: none;
    opacity: 0;
    transition: opacity 0.2s ease;
  }

  .preview-card.theme-gradient {
    border-color: color-mix(in srgb, var(--theme-ac) 30%, var(--border));
  }

  .preview-card.theme-gradient::before {
    opacity: 1;
    background:
      linear-gradient(
        125deg,
        color-mix(in srgb, var(--theme-ac) 16%, transparent) 0%,
        transparent 45%,
        color-mix(in srgb, var(--theme-ac) 10%, transparent) 100%
      );
  }

  .preview-card.theme-glow {
    border-color: color-mix(in srgb, var(--theme-ac) 22%, var(--border));
    box-shadow:
      0 0 14px color-mix(in srgb, var(--theme-ac) 12%, transparent),
      inset 0 0 0 1px color-mix(in srgb, var(--theme-ac) 14%, transparent);
  }

  .preview-card.theme-glow::before {
    opacity: 1;
    background:
      radial-gradient(
        120% 90% at 50% 50%,
        color-mix(in srgb, var(--theme-ac) 12%, transparent) 0%,
        transparent 70%
      );
  }

  .preview-card.theme-minimal {
    background: color-mix(in srgb, var(--theme-ac) 8%, transparent);
    border: 1px solid transparent;
  }

  .preview-card.theme-lcd {
    background-color: var(--theme-ac);
    background-image:
      linear-gradient(rgba(0, 0, 0, 0.1) 1px, transparent 1px),
      linear-gradient(90deg, rgba(0, 0, 0, 0.1) 1px, transparent 1px);
    background-size: 3px 3px;
    border: 1px solid color-mix(in srgb, var(--theme-ac) 70%, black);
    box-shadow: inset 0 0 10px rgba(0,0,0,0.15);
  }
  .preview-card.theme-lcd .preview-name {
    color: color-mix(in srgb, var(--theme-ac) 20%, black); font-weight: 700;
  }
  .preview-card.theme-lcd .preview-meta {
    color: color-mix(in srgb, var(--theme-ac) 20%, black); opacity: 0.7; font-weight: 600;
  }
  .preview-card.theme-lcd .preview-emoji,
  .preview-card.theme-lcd .preview-icon :global(svg) {
    filter: grayscale(1) brightness(0) opacity(0.8);
  }

  .preview-card.theme-neon {
    background: radial-gradient(ellipse at 30% 50%, color-mix(in srgb, var(--theme-ac) 14%, transparent) 0%, transparent 75%), var(--surface);
    border: 1px solid color-mix(in srgb, var(--theme-ac) 50%, var(--border));
    box-shadow: 0 0 16px color-mix(in srgb, var(--theme-ac) 20%, transparent);
  }
  .preview-card.theme-neon .preview-name {
    color: var(--text-primary);
    font-weight: 600;
    text-shadow: 0 0 8px color-mix(in srgb, var(--theme-ac) 45%, transparent);
  }
  .preview-card.theme-neon .preview-meta {
    color: var(--text-muted);
  }

  .preview-card.theme-glass {
    border: 1px solid transparent;
  }

  .preview-card.theme-solid {
    background: transparent;
    border: 1px solid var(--theme-ac);
  }

  .preview-card.theme-sketch {
    border: 1px dashed var(--theme-ac); border-radius: 2px;
  }

  .preview-icon {
    flex-shrink: 0;
    width: 36px;
    height: 36px;
    display: flex;
    align-items: center;
    justify-content: center;
    text-align: center;
    font-size: 22px;
  }

  .preview-emoji { font-size: 22px; }
  .preview-info {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }

  .preview-name {
    font-size: 14px;
    font-weight: 500;
    color: var(--text-primary);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .preview-meta {
    font-size: 10px;
    color: var(--text-muted);
  }

  /* Fields */
  .field { display: flex; flex-direction: column; gap: 5px; }
  .field label, .field .field-label {
    font-size: 11px; color: var(--text-muted); text-transform: uppercase;
    letter-spacing: 0.05em; font-family: var(--font-mono);
    display: flex; align-items: center; justify-content: center; gap: 4px;
    text-align: center;
  }
  .optional { font-size: 9px; color: var(--text-muted); text-transform: lowercase; }

  .field input {
    background: var(--surface); border: 1px solid var(--border);
    padding: 8px 12px; border-radius: 4px; color: var(--text-primary);
    font-size: 13px; outline: none; transition: border-color 0.15s;
  }
  .field input:focus { border-color: var(--text-muted); }
  .field input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  .field input[type="number"] {
    -moz-appearance: textfield;
    appearance: textfield;
  }

  .field input[type="number"]::-webkit-outer-spin-button,
  .field input[type="number"]::-webkit-inner-spin-button {
    -webkit-appearance: none;
    margin: 0;
  }

  .field-hint {
    font-size: 10px; color: var(--text-muted); line-height: 1.3;
    min-height: 26px;
  }


  .checkbox-label {
    display: flex !important;
    align-items: center;
    justify-content: flex-start !important;
    gap: 8px;
    cursor: pointer;
    text-transform: none !important;
    font-size: 12px !important;
    color: var(--text-primary) !important;
  }

  .snowball-checkbox {
    width: 16px;
    height: 16px;
    accent-color: var(--accent, var(--xp));
    cursor: pointer;
  }

  /* Frequency */
  .freq-row { display: flex; gap: 6px; }
  .freq-btn {
    flex: 1; padding: 7px; font-size: 12px;
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 4px; color: var(--text-muted); cursor: pointer;
    transition: all 0.15s; font-family: var(--font-mono);
  }
  .freq-btn:hover { border-color: var(--text-muted); }
  .freq-btn.selected { border-color: var(--text-primary); color: var(--text-primary); }

  .freq-n-row {
    display: flex; align-items: center; gap: 8px;
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 4px; padding: 8px 12px;
  }
  .freq-n-label {
    font-size: 12px; color: var(--text-muted); font-family: var(--font-mono);
    white-space: nowrap;
  }
  .freq-n-input {
    width: 60px;
    background: var(--bg); border: 1px solid var(--border);
    border-radius: 4px; padding: 4px 8px; color: var(--text-primary);
    font-size: 13px; outline: none; text-align: center;
    -moz-appearance: textfield; appearance: textfield;
  }
  .freq-n-input:focus { border-color: var(--text-muted); }
  .freq-n-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }
  .freq-n-input::-webkit-outer-spin-button,
  .freq-n-input::-webkit-inner-spin-button {
    -webkit-appearance: none; margin: 0;
  }

  /* Icon toggles */
  .icon-toggle-row { display: flex; gap: 6px; }
  .icon-type-btn {
    flex: 1; padding: 6px; font-size: 11px; font-family: var(--font-mono);
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 4px; color: var(--text-muted); cursor: pointer;
    transition: all 0.15s;
  }
  .icon-type-btn.selected { border-color: var(--text-primary); color: var(--text-primary); }
  .icon-suggest-btn {
    align-self: center;
    padding: 3px 10px; font-size: 10px; font-family: var(--font-mono);
    background: transparent; border: 1px solid var(--border); border-radius: 4px;
    color: var(--text-muted); cursor: pointer; transition: all 0.15s;
  }
  .icon-suggest-btn:hover { color: var(--text-primary); border-color: var(--text-primary); }

  /* Icon picker field — fixed height container so switching between
     emoji and icon modes does not resize the modal. */
  .icon-picker-field {
    height: 320px;
    min-height: 320px;
    max-height: 320px;
    overflow: hidden;
  }
  .icon-picker-field > :global(*) {
    height: 100%;
    min-height: 0;
    max-height: 100%;
  }

  /* Emoji grid */
  .emoji-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(36px, 1fr));
    gap: 4px;
    height: 100%;
    overflow-y: auto;
    padding: 4px;
    align-content: start;
  }
  .emoji-btn {
    width: 36px; height: 36px; font-size: 18px;
    background: none; border: 1px solid transparent;
    cursor: pointer; border-radius: 4px; display: flex;
    align-items: center; justify-content: center; transition: all 0.15s;
    filter: contrast(1.15) brightness(1.1); color: inherit; line-height: 1;
  }
  .emoji-btn:hover { background: var(--elevated); }
  .emoji-btn.selected { border-color: var(--text-primary); background: var(--elevated); }

  /* Theme selector */
  .theme-grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 6px;
  }
  .theme-btn {
    padding: 8px 4px; font-size: 11px;
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 4px; color: var(--text-muted);
    cursor: pointer; transition: all 0.15s; font-family: var(--font-mono);
    text-align: center;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .theme-btn:hover { border-color: var(--text-muted); }
  .theme-btn.selected { border-color: var(--text-primary); color: var(--text-primary); }

  /* Color picker */
  .color-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(32px, 1fr));
    gap: 6px;
    padding: 4px;
  }
  .color-btn {
    width: 32px; height: 32px;
    border: 2px solid transparent;
    border-radius: 6px;
    cursor: pointer;
    transition: all 0.15s;
    padding: 0;
  }
  .color-btn:hover {
    transform: scale(1.1);
    border-color: var(--text-muted);
  }
  .color-btn.selected {
    border-color: var(--text-primary);
    box-shadow: 0 0 0 1px var(--bg), 0 0 0 3px var(--text-primary);
  }

  /* Manual color picker */
  .color-manual-row {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    margin-top: 8px;
  }
  .color-swatch-wrapper {
    width: 36px;
    height: 36px;
    border: 1px solid var(--border);
    border-radius: 6px;
    flex-shrink: 0;
    overflow: hidden;
    position: relative;
    cursor: pointer;
  }
  .color-swatch {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    border: none;
    padding: 0;
    cursor: pointer;
    opacity: 0;
  }
  .color-swatch::-webkit-color-swatch-wrapper { padding: 0; }
  .color-swatch::-webkit-color-swatch { border: none; }
  .color-swatch::-moz-color-swatch { border: none; }
  .hex-input {
    width: 90px;
    flex: none;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 8px 12px;
    font-size: 13px;
    color: var(--text-primary);
    outline: none;
    transition: border-color 0.15s;
  }
  .hex-input:focus { border-color: var(--text-muted); }
  .hex-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  /* Footer */
  .modal-footer {
    display: flex; justify-content: flex-end; gap: 10px;
    padding: 14px 20px; border-top: 1px solid var(--border);
  }

  .btn-cancel {
    padding: 8px 16px; background: var(--elevated);
    border: 1px solid var(--border); border-radius: 6px;
    color: var(--text-secondary); font-size: 13px; cursor: pointer;
    transition: all 0.2s;
  }
  .btn-cancel:hover { background: var(--surface); }

  .btn-archive {
    display: inline-flex; align-items: center; gap: 6px;
    padding: 8px 14px; background: var(--surface);
    border: 1px solid var(--border); border-radius: 8px;
    color: var(--text-secondary); font-size: 13px; font-weight: 500;
    cursor: pointer; transition: all 0.15s;
  }
  .btn-archive:hover { border-color: var(--text-muted); color: var(--text-primary); background: var(--elevated); }

  .btn-save {
    padding: 8px 20px; background: var(--btn-color, var(--text-primary));
    border: none; border-radius: 6px; color: var(--bg);
    font-size: 13px; font-weight: 600; cursor: pointer;
    transition: all 0.2s;
  }
  .btn-save:hover { opacity: 0.9; transform: translateY(-1px); }
  .btn-save:disabled { opacity: 0.3; pointer-events: none; }

  /* Sketch theme for modal footer */
  .modal-footer.theme-sketch .btn-save,
  .modal-footer.theme-sketch .btn-cancel,
  .modal-footer.theme-sketch .btn-archive {
    border: 1px dashed var(--text-muted);
    border-radius: 2px;
    background: transparent;
    color: var(--text-primary);
  }
  .modal-footer.theme-sketch .btn-save {
    border-color: var(--btn-color, var(--text-primary));
    color: var(--btn-color, var(--text-primary));
  }
  .modal-footer.theme-sketch .btn-save:hover {
    background: color-mix(in srgb, var(--btn-color, var(--text-primary)) 10%, transparent);
  }
  .modal-footer.theme-sketch .btn-cancel:hover,
  .modal-footer.theme-sketch .btn-archive:hover {
    background: color-mix(in srgb, var(--text-muted) 10%, transparent);
  }

  /* Glow, Gradient & Neon theme for modal footer */
  .modal-footer.theme-glow .btn-save,
  .modal-footer.theme-glow .btn-cancel,
  .modal-footer.theme-glow .btn-archive,
  .modal-footer.theme-gradient .btn-save,
  .modal-footer.theme-gradient .btn-cancel,
  .modal-footer.theme-gradient .btn-archive,
  .modal-footer.theme-neon .btn-save,
  .modal-footer.theme-neon .btn-cancel,
  .modal-footer.theme-neon .btn-archive {
    border-color: transparent;
    background: transparent;
    color: var(--text-primary);
  }
  .modal-footer.theme-glow .btn-save,
  .modal-footer.theme-gradient .btn-save,
  .modal-footer.theme-neon .btn-save {
    color: var(--btn-color, var(--text-primary));
  }
  .modal-footer.theme-glow .btn-save:hover,
  .modal-footer.theme-gradient .btn-save:hover,
  .modal-footer.theme-neon .btn-save:hover {
    border-color: transparent;
    background: color-mix(in srgb, var(--btn-color, var(--text-primary)) 10%, transparent);
  }
  .modal-footer.theme-glow .btn-cancel:hover,
  .modal-footer.theme-glow .btn-archive:hover,
  .modal-footer.theme-gradient .btn-cancel:hover,
  .modal-footer.theme-gradient .btn-archive:hover,
  .modal-footer.theme-neon .btn-cancel:hover,
  .modal-footer.theme-neon .btn-archive:hover {
    border-color: transparent;
    background: color-mix(in srgb, var(--text-muted) 10%, transparent);
  }

  @media (max-width: 640px) {
    .modal-panel {
      width: calc(100vw - 16px);
      max-width: none;
      max-height: calc(100vh - 16px);
    }
    .modal-grid {
      grid-template-columns: 1fr;
      gap: 16px;
    }
    .theme-grid {
      grid-template-columns: repeat(2, 1fr);
    }
    /* Preview first on mobile, then data fields */
    .modal-col-preview { order: -1; }
  }
</style>
