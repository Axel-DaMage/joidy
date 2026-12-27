<script lang="ts">
  // "Nuevo Objetivo" slide-down panel extracted from the /goals page (#1271
  // slice). The component stays mounted — `open` only toggles the backdrop —
  // so the in-progress draft survives close/reopen exactly as before.
  import { Plus, X, Inbox } from '$lib/icons';
  import { api, type Goal, type Note, type Tag as TagType } from '$lib/api';
  import StreakIcon from '$lib/components/StreakIcon.svelte';
  import LazyIconPicker from '$lib/components/LazyIconPicker.svelte';
  import NoteLinkPicker from '$lib/components/NoteLinkPicker.svelte';
  import { focusTrap } from '$lib/actions/focusTrap';
  import {
    GOAL_PRIORITY_OPTIONS,
    goalPriorityScore,
    type GoalPrioritySelection,
  } from '$lib/utils/goalTriage';
  import { GOALS_SPECIFIC_COLOR_PRESETS, DEFAULT_GOAL_COLOR } from '$lib/utils/goalColors';
  import { suggestEmoji, suggestIcon, suggestIconKey } from '$lib/utils/iconSuggest';
  import { logger } from '$lib/utils/logger';
  import { t } from 'svelte-i18n';

  interface Props {
    /** Two-way mirror of the page's `showAddForm` flag. */
    open: boolean;
    /** Bumped on every "open the form" request — including re-triggered
     *  `?new=1` deep links while the panel is already open — so the icon/emoji
     *  suggestion can be re-armed on each open, not just on closed→open
     *  transitions (#1092). */
    openSignal?: number;
    notes: Note[];
    tags: TagType[];
    onCreated: (goal: Goal) => void;
    onNoteCreated: (note: Note) => void;
  }

  let {
    open = $bindable(false),
    openSignal = 0,
    notes,
    tags,
    onCreated,
    onNoteCreated,
  }: Props = $props();

  const EMOJIS = Array.from(
    new Set([
      '🔴',
      '❌',
      '⚠️',
      '📉',
      '⛔',
      '🌧️',
      '🔥',
      '💪',
      '🏃',
      '🚴',
      '🏊',
      '🏋️',
      '🤸',
      '🧘',
      '❤️',
      '💚',
      '💙',
      '💛',
      '🧠',
      '👁️',
      '👂',
      '👃',
      '💊',
      '💉',
      '🩹',
      '🩺',
      '📚',
      '📖',
      '📝',
      '✍️',
      '📓',
      '📔',
      '📕',
      '📗',
      '📘',
      '🖊️',
      '🖍️',
      '📜',
      '📋',
      '🗂️',
      '🎨',
      '🎭',
      '🎬',
      '🎤',
      '🎧',
      '🎵',
      '🎶',
      '🎸',
      '🎹',
      '🎺',
      '🎷',
      '📸',
      '🖼️',
      '🌿',
      '🍀',
      '🌱',
      '🌲',
      '🌳',
      '🌴',
      '🌵',
      '🌾',
      '🌻',
      '🌺',
      '🌸',
      '🌼',
      '🌷',
      '🌹',
      '🌎',
      '🍎',
      '🍊',
      '🍋',
      '🍌',
      '🍇',
      '🍓',
      '🥗',
      '🥙',
      '🍕',
      '🍔',
      '🍟',
      '🌮',
      '☕',
      '🍵',
      '💻',
      '📱',
      '⌚',
      '🎮',
      '🧩',
      '🪀',
      '🪁',
      '🎯',
      '🔐',
      '🔒',
      '🔓',
      '🔑',
      '⚙️',
      '🔧',
      '🔨',
      '⚒️',
      '✈️',
      '🚂',
      '🚗',
      '🚙',
      '🚕',
      '🚌',
      '🚎',
      '🏎️',
      '🚓',
      '🚑',
      '🚒',
      '🚐',
      '🛻',
      '🚚',
      '🚛',
      '🚜',
      '☀️',
      '🌤️',
      '⛅',
      '🌥️',
      '☁️',
      '🌦️',
      '🌧️',
      '⛈️',
      '🌩️',
      '🌨️',
      '❄️',
      '☃️',
      '⛄',
      '🌊',
      '💧',
      '💦',
      '😀',
      '😃',
      '😄',
      '😁',
      '😆',
      '😊',
      '☺️',
      '😉',
      '😌',
      '😚',
      '😍',
      '🤩',
      '😘',
      '🥰',
      '😏',
      '😐',
      '🥇',
      '🥈',
      '🥉',
      '🏆',
      '🎖️',
      '🏅',
      '⭐',
      '🌟',
      '✨',
      '💫',
      '🎊',
      '🎉',
      '🎁',
    ])
  );

  const TEMPORALITIES: Goal['temporality'][] = [
    'ONEOFF',
    'DAILY',
    'WEEKLY',
    'MONTHLY',
    'ANNUAL',
  ];
  const COLOR_PRESETS = GOALS_SPECIFIC_COLOR_PRESETS;

  // New goal form
  let newTitle = $state('');
  let newTargetValue = $state(1);
  let newTemporality = $state<Goal['temporality']>('ONEOFF');
  let newMeasurement = $state<Goal['measurement_type']>('COUNT');
  let newFailConfig = $state<Goal['fail_config']>('STATIC');
  let newFailEmoji = $state('🔴');
  let newFailIcon = $state('Activity');
  let newGoalColor = $state(DEFAULT_GOAL_COLOR);
  let newMaxAssignmentDays = $state<number | null>(null);
  let newPriority = $state<GoalPrioritySelection>('NONE');
  let useFailIcon = $state(false);
  // #1092 — la elección manual del usuario no se sobreescribe
  let newFailEmojiManual = $state(false);
  let newFailIconManual = $state(false);
  let newTagId = $state<number | null>(null);
  let newNoteId = $state<number | null>(null);
  let saving = $state(false);
  let addError = $state('');

  // #1092 — sugerencia automática de icono/emoji al escribir el título
  const suggestedFailEmoji = $derived(suggestEmoji(newTitle));
  const suggestedFailIcon = $derived(suggestIcon(newTitle));
  const hasFailSuggestion = $derived(suggestIconKey(newTitle) !== null);

  // Re-arm the suggestion on every open request — openSignal bumps even when
  // the panel is already open (retriggered ?new=1), so tracking the counter —
  // not just the open flag — is what re-runs the reset (#1092).
  let prevOpenSignal = -1;
  $effect(() => {
    if (open && openSignal !== prevOpenSignal) {
      prevOpenSignal = openSignal;
      newFailEmojiManual = false;
      newFailIconManual = false;
    }
  });
  $effect(() => {
    if (!newFailEmojiManual) newFailEmoji = suggestedFailEmoji;
  });
  $effect(() => {
    if (!newFailIconManual) newFailIcon = suggestedFailIcon;
  });

  function useFailSuggestion() {
    if (useFailIcon) {
      newFailIcon = suggestedFailIcon;
      newFailIconManual = false;
    } else {
      newFailEmoji = suggestedFailEmoji;
      newFailEmojiManual = false;
    }
  }

  // `state: 'INBOX'` is the "Save to inbox" secondary action (#2089): the
  // same draft lands as an untriaged capture instead of an active goal.
  async function addGoal(state: 'ACTIVE' | 'INBOX' = 'ACTIVE') {
    if (!newTitle.trim()) return;
    saving = true;
    addError = '';
    try {
      const g = await api.goals.create({
        title: newTitle.trim(),
        state,
        description: '',
        target_value: newTargetValue,
        temporality: newTemporality,
        measurement_type: newMeasurement,
        fail_config: newFailConfig,
        fail_emoji: useFailIcon ? newFailIcon : newFailEmoji,
        color: newGoalColor,
        tag_id: newTagId,
        note_id: newNoteId,
        max_assignment_days: newMaxAssignmentDays,
        priority: goalPriorityScore(newPriority),
      });
      onCreated(g);
      open = false;
      newTitle = '';
      // #1092 — reactivar la sugerencia para el próximo objetivo
      newFailEmojiManual = false;
      newFailIconManual = false;
      newTargetValue = 1;
      newTagId = null;
      newNoteId = null;
      newMaxAssignmentDays = null;
      newPriority = 'NONE';
      // #1142 — permanecer en la vista general; el objetivo ya aparece en la lista
    } catch {
      addError = $t('goalsPage.createGoalError');
    } finally {
      saving = false;
    }
  }

  // #1141 — crear una nota nueva desde el picker y enlazarla al objetivo.
  async function createNoteAndLink(title: string) {
    try {
      const n = await api.notes.create({
        title,
        content: `# ${title}\n`,
        tags: [],
      });
      onNoteCreated(n);
      newNoteId = n.id;
    } catch (e) {
      logger.error('[goals] createNoteAndLink failed:', e);
      addError = $t('goalsPage.createNoteError');
    }
  }
</script>

{#if open}
  <!-- svelte-ignore a11y_click_events_have_key_events -->
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <div
    class="new-goal-backdrop"
    onclick={(e) => {
      if (e.target === e.currentTarget) open = false;
    }}
    role="presentation"
  >
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <div
      class="new-goal-panel slide-down"
      role="dialog"
      aria-modal="true"
      aria-labelledby="new-goal-heading"
      tabindex="-1"
      use:focusTrap={{ initialFocus: '#new-goal-title', onEscape: () => (open = false) }}
    >
      <div class="new-goal-header">
        <div class="new-goal-title-row">
          <div class="new-goal-icon-wrap">
            <Plus size={16} />
          </div>
          <div>
            <h3 id="new-goal-heading" class="new-goal-heading">{$t('goalsPage.newGoal')}</h3>
            <span class="new-goal-sub">{$t('goalsPage.newGoalSub')}</span>
          </div>
        </div>
        <button
          class="history-close-btn"
          onclick={() => (open = false)}
          title={$t('goalsPage.cancel')}
          aria-label={$t('goalsPage.closeForm')}
        >
          <X size={15} />
        </button>
      </div>

      <div class="new-goal-body">
        <div class="ng-columns">
          <!-- Column 1: Basics -->
          <div class="ng-col">
            <span class="ng-col-title">{$t('goalsPage.basics')}</span>
            <div class="form-field">
              <label for="new-goal-title" class="label">{$t('goalsPage.goalTitle')}</label>
              <input
                id="new-goal-title"
                class="input w-full"
                bind:value={newTitle}
                placeholder={$t('goalsPage.goalTitlePlaceholder')}
                maxlength="38"
              />
            </div>

            <div class="form-field">
              <span class="label">{$t('goalsPage.repeatFrequency')}</span>
              <div class="ng-freq-grid">
                {#each TEMPORALITIES as temp (temp)}
                  <button
                    class="ng-freq-btn"
                    class:active={newTemporality === temp}
                    aria-pressed={newTemporality === temp}
                    onclick={() => (newTemporality = temp)}
                  >
                    {$t(`goalsPage.temporality.${temp}`)}
                  </button>
                {/each}
              </div>
            </div>
            <div class="form-field">
              <label for="new-goal-measurement" class="label">{$t('goalsPage.measurementType')}</label>
              <select id="new-goal-measurement" class="input w-full" bind:value={newMeasurement}>
                <option value="COUNT">{$t('goalsPage.countNumeric')}</option>
                <option value="BOOLEAN">{$t('goalsPage.booleanDone')}</option>
                <option value="PERCENT">{$t('goalsPage.percent')}</option>
              </select>
            </div>
            <div class="form-field">
              <label for="new-goal-target" class="label">{$t('goalsPage.targetGoal')}</label>
              <input
                id="new-goal-target"
                class="input w-full"
                type="number"
                bind:value={newTargetValue}
                min="1"
                disabled={newMeasurement === 'BOOLEAN'}
              />
            </div>

            <div class="form-field">
              <span class="label">{$t('goalsPage.priority')}</span>
              <div class="ng-priority-row">
                {#each GOAL_PRIORITY_OPTIONS as p (p)}
                  <button
                    class="ng-priority-btn"
                    class:active={newPriority === p}
                    aria-pressed={newPriority === p}
                    onclick={() => (newPriority = p)}
                    title={p === 'NONE' ? $t('goalsPage.priorityNone') : $t('goalsPage.priorityLevel', { values: { level: p } })}
                  >
                    {p === 'NONE' ? '—' : p}
                  </button>
                {/each}
              </div>
            </div>
          </div>

          <!-- Column 2: Appearance -->
          <div class="ng-col">
            <span class="ng-col-title">{$t('goalsPage.appearance')}</span>
            <div class="form-field">
              <div
                style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;"
              >
                <span class="label" style="margin:0;">{$t('goalsPage.failIconEmoji')}</span>
                <div style="display:flex; align-items:center; gap:8px;">
                  {#if hasFailSuggestion && (useFailIcon ? newFailIcon !== suggestedFailIcon : newFailEmoji !== suggestedFailEmoji)}
                    <button type="button" class="icon-suggest-btn" onclick={useFailSuggestion}>
                      {$t('goalsPage.useSuggestion')}
                    </button>
                  {/if}
                  <div class="icon-toggle-row">
                    <button
                      class="icon-type-btn"
                      class:selected={!useFailIcon}
                      onclick={() => (useFailIcon = false)}>{$t('goalsPage.emoji')}</button
                    >
                    <button
                      class="icon-type-btn"
                      class:selected={useFailIcon}
                      onclick={() => (useFailIcon = true)}>{$t('goalsPage.icon')}</button
                    >
                  </div>
                </div>
              </div>
              {#if !useFailIcon}
                <div class="ng-picker-field">
                  <div class="emoji-grid">
                    {#each EMOJIS as e (e)}
                      <button
                        class="emoji-btn"
                        class:selected={newFailEmoji === e}
                        onclick={() => {
                          newFailEmoji = e;
                          newFailEmojiManual = true;
                        }}>{e}</button
                      >
                    {/each}
                  </div>
                </div>
              {:else}
                <div class="ng-picker-field ng-picker-icon">
                  <LazyIconPicker
                    selected={newFailIcon}
                    color={newGoalColor}
                    onSelect={(ic) => {
                      newFailIcon = ic;
                      newFailIconManual = true;
                    }}
                  />
                </div>
              {/if}
            </div>

            <div class="form-field">
              <span class="label">{$t('goalsPage.identityColor')}</span>
              <div class="ng-color-grid">
                {#each COLOR_PRESETS as c (c.hex)}
                  <button
                    class="ng-color-btn"
                    class:selected={newGoalColor === c.hex}
                    aria-pressed={newGoalColor === c.hex}
                    style="background: {c.hex};"
                    onclick={() => (newGoalColor = c.hex)}
                    title={c.name}
                    aria-label={c.name}
                  ></button>
                {/each}
              </div>
              <div class="ng-color-manual-row">
                <div class="ng-color-swatch-wrapper" style="background: {newGoalColor};">
                  <input
                    type="color"
                    class="ng-color-swatch"
                    value={newGoalColor}
                    oninput={(e) => (newGoalColor = e.currentTarget.value)}
                    aria-label={$t('goalsPage.goalColor')}
                  />
                </div>
                <input
                  type="text"
                  class="ng-hex-input mono"
                  maxlength="7"
                  bind:value={newGoalColor}
                  placeholder="#c8a96e"
                  aria-label={$t('goalsPage.goalColorHex')}
                />
              </div>
            </div>
          </div>

          <!-- Column 3: Advanced -->
          <div class="ng-col">
            <span class="ng-col-title">{$t('goalsPage.advanced')}</span>
            <div class="form-field">
              <label for="new-goal-max-days" class="label"
                >{$t('goalsPage.limitDays')}
                <span class="optional">{$t('goalsPage.limitDaysOptional')}</span></label
              >
              <input
                id="new-goal-max-days"
                class="input w-full"
                type="number"
                bind:value={newMaxAssignmentDays}
                min="1"
                placeholder={$t('goalsPage.unlimited')}
              />
            </div>

            <div class="form-field">
              <span class="label">{$t('goalsPage.failPolicy')}</span>
              <div class="ng-fail-options">
                <button
                  class="ng-fail-btn"
                  class:active={newFailConfig === 'STATIC'}
                  aria-pressed={newFailConfig === 'STATIC'}
                  onclick={() => (newFailConfig = 'STATIC')}
                >
                  <strong>{$t('goalsPage.static')}</strong>
                  <span>{$t('goalsPage.staticDesc')}</span>
                </button>
                <button
                  class="ng-fail-btn"
                  class:active={newFailConfig === 'ROLLOVER'}
                  aria-pressed={newFailConfig === 'ROLLOVER'}
                  onclick={() => (newFailConfig = 'ROLLOVER')}
                >
                  <strong>{$t('goalsPage.rollover')}</strong>
                  <span>{$t('goalsPage.rolloverDesc')}</span>
                </button>
                <button
                  class="ng-fail-btn"
                  class:active={newFailConfig === 'SNOWBALL'}
                  aria-pressed={newFailConfig === 'SNOWBALL'}
                  onclick={() => (newFailConfig = 'SNOWBALL')}
                >
                  <strong>{$t('goalsPage.snowball')}</strong>
                  <span>{$t('goalsPage.snowballDesc')}</span>
                </button>
              </div>
            </div>

            <div class="form-field">
              <label for="new-goal-note" class="label">{$t('goalsPage.linkToProject')}</label>
              <NoteLinkPicker
                {notes}
                bind:value={newNoteId}
                id="new-goal-note"
                placeholder={$t('goalsPage.searchNote')}
                onCreateNote={createNoteAndLink}
              />
            </div>
            <div class="form-field">
              <label for="new-goal-tag" class="label">{$t('goalsPage.tagSync')}</label>
              <select id="new-goal-tag" class="input w-full" bind:value={newTagId}>
                <option value={null}>{$t('goalsPage.manualUpdate')}</option>
                {#each notes as n (n.id)}
                  {@const tagId = tags.find((t) => t.name === n.title)?.id}
                  {#if tagId}
                    <option value={tagId}>{n.title} ({$t('goalsPage.autoTracking')})</option>
                  {/if}
                {/each}
              </select>
            </div>
          </div>
        </div>

        <!-- Bottom Preview Section -->
        <div class="ng-bottom-preview">
          <span class="ng-preview-label">{$t('goalsPage.preview')}</span>
          <div
            class="goal-card preview-card-live"
            style="border-color: {newGoalColor}; background: color-mix(in srgb, {newGoalColor} 5%, var(--surface));"
          >
            <div class="goal-main">
              <div class="goal-title">
                <span
                  class="emoji-badge"
                  style="display:flex; align-items:center; margin-right:8px;"
                >
                  {#if useFailIcon}
                    <StreakIcon name={newFailIcon} size={16} color={newGoalColor} />
                  {:else}
                    {newFailEmoji}
                  {/if}
                </span>
                {newTitle || $t('goalsPage.previewGoalName')}
              </div>
            </div>
            <div class="goal-progress" style="width: 100px;">
              <div class="progress-meta">
                <span class="mono caption">0/{newTargetValue}</span>
              </div>
              <div class="progress-track" style="height: 4px;">
                <div class="progress-fill" style="width: 0%; background: {newGoalColor};"></div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="new-goal-footer">
        {#if addError}
          <span class="ng-error">{addError}</span>
        {:else}
          <span></span>
        {/if}
        <div class="new-goal-actions">
          <button class="btn btn-ghost" onclick={() => (open = false)}
            >{$t('goalsPage.cancel')}</button
          >
          <button
            class="btn btn-ghost"
            onclick={() => addGoal('INBOX')}
            disabled={saving || !newTitle.trim()}
            title={$t('goalsPage.saveToInboxHint')}
          >
            <Inbox size={14} />
            {$t('goalsPage.saveToInbox')}
          </button>
          <button
            class="btn btn-primary"
            onclick={() => addGoal()}
            disabled={saving || !newTitle.trim()}
          >
            {saving ? $t('common.saving') : $t('goalsPage.createGoal')}
          </button>
        </div>
      </div>
    </div>
  </div>
{/if}

<style>
  .new-goal-backdrop {
    position: fixed;
    inset: 0;
    z-index: var(--z-modal);
    background: color-mix(in srgb, var(--bg) 75%, transparent);
    backdrop-filter: blur(4px);
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .new-goal-panel {
    background: var(--surface);
    border: 1px solid var(--border);
    box-shadow: 0 24px 80px color-mix(in srgb, var(--bg) 60%, transparent);
    display: flex;
    flex-direction: column;
    max-height: calc(100vh - 24px);
    width: min(1280px, calc(100vw - 24px));
    border-radius: var(--r);
    overflow: hidden;
  }
  .slide-down {
    animation: modalPopIn 0.35s cubic-bezier(0.34, 1.56, 0.64, 1) both;
  }
  @keyframes modalPopIn {
    from {
      transform: scale(0.95) translateY(10px);
      opacity: 0;
    }
    to {
      transform: scale(1) translateY(0);
      opacity: 1;
    }
  }
  .new-goal-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: var(--s4) var(--s6);
    border-bottom: 1px solid var(--border);
    background: var(--surface);
    flex-shrink: 0;
  }
  .new-goal-title-row {
    display: flex;
    align-items: center;
    gap: var(--s3);
  }
  .new-goal-icon-wrap {
    width: 32px;
    height: 32px;
    background: var(--surface-active);
    border: 1px solid var(--border);
    border-radius: var(--r);
    display: flex;
    align-items: center;
    justify-content: center;
    color: var(--text-secondary);
    flex-shrink: 0;
  }
  .new-goal-heading {
    font-size: 11px;
    font-weight: 700;
    color: var(--text-muted);
    margin: 0;
    text-transform: uppercase;
    letter-spacing: 0.1em;
    font-family: var(--font-mono);
  }
  .new-goal-sub {
    display: none;
  }

  .history-close-btn {
    width: 28px;
    height: 28px;
    display: flex;
    align-items: center;
    justify-content: center;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    line-height: 1;
    transition: all var(--duration-fast) ease;
    flex-shrink: 0;
  }

  .history-close-btn:hover {
    color: var(--text-primary);
    background: var(--surface-hover);
    border-color: var(--border-hover, var(--border));
  }

  .new-goal-body {
    flex: 1;
    overflow-y: auto;
    padding: var(--s5) var(--s6);
    display: flex;
    flex-direction: column;
    gap: var(--s4);
    min-height: 0;
    overscroll-behavior: contain;
  }

  .ng-bottom-preview {
    margin-top: var(--s4);
    padding-top: var(--s4);
    border-top: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    gap: 8px;
    /* The preview is purely visual (no interactive children). Disable pointer
       events so it can never intercept clicks meant for the color dots above it
       when both share the same stacking context (#203). */
    pointer-events: none;
  }
  .ng-preview-label {
    font-size: 10px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.1em;
    text-align: center;
  }

  .ng-columns {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 20px;
    align-items: stretch;
  }
  .ng-col {
    display: flex;
    flex-direction: column;
    gap: 14px;
    min-width: 0;
  }
  .ng-col-title {
    font-size: 11px;
    font-family: var(--font-mono);
    font-weight: 700;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.1em;
    text-align: center;
    padding-bottom: 8px;
    border-bottom: 1px solid var(--border);
  }

  .ng-freq-grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 8px;
  }
  .ng-priority-row {
    display: flex;
    gap: 6px;
  }
  .ng-priority-btn {
    flex: 1;
    padding: 8px 0;
    font-size: 12px;
    font-family: var(--font-mono);
    background: var(--surface-hover);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    cursor: pointer;
    transition: all 0.2s;
  }
  .ng-priority-btn:hover {
    border-color: var(--text-muted);
  }
  .ng-priority-btn.active {
    background: var(--surface-active);
    color: var(--text-primary);
    border-color: var(--text-primary);
  }
  .ng-freq-btn {
    padding: 10px;
    font-size: 12px;
    background: var(--surface-hover);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    cursor: pointer;
    transition: all 0.2s;
  }
  .ng-freq-btn:hover {
    border-color: var(--text-muted);
  }
  .ng-freq-btn.active {
    background: var(--surface-active);
    color: var(--text-primary);
    border-color: var(--text-primary);
  }

  /* Fixed-height picker container — switching between emoji and icon
     modes does not resize the modal (#726, matches StreakCreateModal pattern). */
  .ng-picker-field {
    height: 280px;
    min-height: 280px;
    max-height: 280px;
    overflow: hidden;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface-hover);
    padding: var(--s2);
  }
  .ng-picker-field > :global(*) {
    height: 100%;
    min-height: 0;
    max-height: 100%;
  }
  .ng-picker-icon {
    display: flex;
    flex-direction: column;
  }

  .ng-fail-options {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .ng-fail-btn {
    display: flex;
    flex-direction: column;
    padding: 12px;
    background: var(--surface-hover);
    border: 1px solid var(--border);
    border-radius: var(--r);
    text-align: left;
    cursor: pointer;
    transition: all 0.2s;
  }
  .ng-fail-btn strong {
    font-size: 13px;
    color: var(--text-secondary);
  }
  .ng-fail-btn span {
    font-size: 11px;
    color: var(--text-muted);
    margin-top: 2px;
  }
  .ng-fail-btn:hover {
    border-color: var(--text-muted);
  }
  .ng-fail-btn.active {
    background: rgba(var(--primary-rgb, 139, 92, 246), 0.1);
    border-color: var(--primary);
  }

  .new-goal-footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: var(--s4) var(--s6);
    border-top: 1px solid var(--border);
    background: var(--surface);
    flex-shrink: 0;
  }
  .new-goal-actions {
    display: flex;
    gap: var(--s3);
  }
  .ng-error {
    font-size: 12px;
    color: var(--error);
    font-family: var(--font-mono);
  }
  .optional {
    font-size: 10px;
    color: var(--text-muted);
    font-style: italic;
  }

  /* Color picker — matches StreakCreateModal pattern */
  .ng-color-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(32px, 1fr));
    gap: 6px;
    padding: 4px;
  }
  .ng-color-btn {
    width: 32px;
    height: 32px;
    border: 2px solid transparent;
    border-radius: var(--r);
    cursor: pointer;
    transition: all 0.15s;
    padding: 0;
  }
  .ng-color-btn:hover {
    transform: scale(1.1);
    border-color: var(--text-muted);
  }
  .ng-color-btn.selected {
    border-color: var(--text-primary);
    box-shadow:
      0 0 0 1px var(--bg),
      0 0 0 3px var(--text-primary);
  }
  .ng-color-manual-row {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    margin-top: 8px;
  }
  .ng-color-swatch-wrapper {
    width: 36px;
    height: 36px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    flex-shrink: 0;
    overflow: hidden;
    position: relative;
    cursor: pointer;
  }
  .ng-color-swatch {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    border: none;
    padding: 0;
    cursor: pointer;
    opacity: 0;
  }
  .ng-color-swatch::-webkit-color-swatch-wrapper {
    padding: 0;
  }
  .ng-color-swatch::-webkit-color-swatch {
    border: none;
  }
  .ng-color-swatch::-moz-color-swatch {
    border: none;
  }
  .ng-hex-input {
    width: 90px;
    flex: none;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 8px 12px;
    font-size: 13px;
    color: var(--text-primary);
    outline: none;
    transition: border-color 0.15s;
  }
  .ng-hex-input:focus {
    border-color: var(--text-muted);
  }
  .ng-hex-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  /* Responsive — stack columns on narrow viewports (#726) */
  @media (max-width: 900px) {
    .ng-columns {
      grid-template-columns: 1fr;
      gap: var(--s4);
    }
    .ng-col-title {
      text-align: left;
    }
    .new-goal-panel {
      width: calc(100vw - 16px);
    }
  }
  @media (max-width: 640px) {
    .new-goal-panel {
      max-height: calc(100vh - 16px);
    }
    .new-goal-header,
    .new-goal-body,
    .new-goal-footer {
      padding-left: var(--s4);
      padding-right: var(--s4);
    }
    .ng-picker-field {
      height: 220px;
      min-height: 220px;
      max-height: 220px;
    }
  }

  .form-field {
    display: flex;
    flex-direction: column;
    gap: 5px;
  }
  .label {
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.1em;
    margin-bottom: 6px;
    text-align: center;
    white-space: nowrap;
  }
  .icon-toggle-row {
    display: flex;
    gap: 6px;
  }
  .icon-type-btn {
    flex: 1;
    padding: 4px 12px;
    font-size: 11px;
    font-family: var(--font-mono);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    cursor: pointer;
    transition: all 0.15s;
  }
  .icon-type-btn.selected {
    border-color: var(--text-primary);
    color: var(--text-primary);
  }
  .icon-suggest-btn {
    padding: 4px 10px;
    font-size: 10px;
    font-family: var(--font-mono);
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    cursor: pointer;
    transition: all 0.15s;
  }
  .icon-suggest-btn:hover {
    color: var(--text-primary);
    border-color: var(--text-primary);
  }

  .emoji-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(36px, 1fr));
    gap: 4px;
    height: 100%;
    overflow-y: auto;
    align-content: start;
  }
  .emoji-btn {
    width: 32px;
    height: 32px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 16px;
    background: transparent;
    border: 1px solid transparent;
    border-radius: var(--r);
    cursor: pointer;
    transition: all 0.2s;
  }
  .emoji-btn:hover {
    background: var(--elevated);
  }
  .emoji-btn.selected {
    border-color: var(--text-primary);
    background: var(--elevated);
  }

  .goal-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: var(--s3) var(--s4);
    display: flex;
    align-items: center;
    gap: var(--s4);
    margin-bottom: var(--s2);
    transition: all 0.2s ease;
  }
  .goal-main {
    flex: 1;
    min-width: 0;
  }
  .goal-title {
    font-size: 14px;
    color: var(--text-primary);
    font-weight: 500;
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .emoji-badge {
    font-size: 16px;
  }
  .goal-progress {
    width: 140px;
    flex-shrink: 0;
  }
  .progress-meta {
    display: flex;
    justify-content: space-between;
    margin-bottom: 6px;
  }
  .progress-track {
    background: color-mix(in srgb, var(--text-primary) 10%, transparent);
    border-radius: 4px;
    overflow: hidden;
  }
  .progress-fill {
    height: 100%;
    background: var(--xp);
    transition: width 0.3s ease;
  }
</style>
