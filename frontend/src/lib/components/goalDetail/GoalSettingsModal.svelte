<script lang="ts">
  import { fromAction } from 'svelte/attachments';
  import { api, type Goal, type Tag as TagType, type Note } from '$lib/api';
  import { logger } from '$lib/utils/logger';
  import { suggestEmoji, suggestIcon, suggestIconKey } from '$lib/utils/iconSuggest';
  import LazyIconPicker from '$lib/components/LazyIconPicker.svelte';
  import NoteLinkPicker from '$lib/components/NoteLinkPicker.svelte';
  import StreakIcon from '$lib/components/StreakIcon.svelte';
  import TemporalityPicker from '$lib/components/goalDetail/TemporalityPicker.svelte';
  import FailPolicyPicker from '$lib/components/goalDetail/FailPolicyPicker.svelte';
  import { focusTrap } from '$lib/actions/focusTrap';
  import { GOALS_SPECIFIC_COLOR_PRESETS, DEFAULT_GOAL_COLOR } from '$lib/utils/goalColors';
  import {
    GOAL_PRIORITY_OPTIONS,
    goalPriorityScore,
    goalPrioritySelection,
    type GoalPrioritySelection,
  } from '$lib/utils/goalTriage';
  import { t } from 'svelte-i18n';

  const {
    goal,
    notes = [],
    tags = [],
    onClose,
    onSaved,
    onCreateNote,
  }: {
    goal: Goal;
    notes?: Note[];
    tags?: TagType[];
    onClose: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSaved: (goal: Goal) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onCreateNote: (title: string) => Promise<Note | void>;
  } = $props();

  const EMOJIS = Array.from(new Set([
    '🔴','❌','⚠️','📉','⛔','🌧️','🔥','💪','🏃','🚴','🏊','🏋️','🤸','🧘',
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

  const COLOR_PRESETS = GOALS_SPECIFIC_COLOR_PRESETS;

  // svelte-ignore state_referenced_locally
  // `goal` is snapshotted once at mount: the modal remounts on every open
  // ({#if showSettings && goal} in the page), so seeding the edit fields from
  // it is behavior-identical to the old openSettings().
  const seed = goal;

  let editTitle = $state(seed.title || '');
  let editTemporality = $state<Goal['temporality']>(seed.temporality || 'DAILY');
  let editMeasurement = $state<Goal['measurement_type']>(seed.measurement_type || 'COUNT');
  let editTargetValue = $state(seed.target_value || 1);
  let editFailConfig = $state<Goal['fail_config']>(seed.fail_config || 'STATIC');
  let editColor = $state(seed.color || DEFAULT_GOAL_COLOR);
  let editMaxAssignmentDays = $state<number | null>(seed.max_assignment_days ?? null);
  const editPriority = seed.priority ?? 0;
  let editPrioritySelection = $state<GoalPrioritySelection>(goalPrioritySelection(editPriority));
  let editPriorityChanged = $state(false);
  let editNoteId = $state<number | null>(seed.note_id ?? null);
  let editTagId = $state<number | null>(seed.tag_id ?? null);

  const failVal = seed.fail_emoji || '🔴';
  const failIsEmoji = EMOJIS.includes(failVal);
  let editUseFailIcon = $state(!failIsEmoji);
  let editFailEmoji = $state(failIsEmoji ? failVal : '🔴');
  let editFailIcon = $state(failIsEmoji ? 'Activity' : failVal);
  // #1092 — la elección manual del usuario no se sobreescribe; el valor ya
  // guardado cuenta como manual, así que solo se usa la sugerencia si se
  // pulsa "{$t('goalsPage.useSuggestion')}".
  let editFailEmojiManual = $state(true);
  let editFailIconManual = $state(true);
  let savingSettings = $state(false);

  const editSuggestedEmoji = $derived(suggestEmoji(editTitle));
  const editSuggestedIcon = $derived(suggestIcon(editTitle));
  const editHasSuggestion = $derived(suggestIconKey(editTitle) !== null);
  $effect(() => {
    if (!editFailEmojiManual) editFailEmoji = suggestEmoji(editTitle);
  });
  $effect(() => {
    if (!editFailIconManual) editFailIcon = suggestIcon(editTitle);
  });

  function useFailSuggestion() {
    if (editUseFailIcon) {
      editFailIcon = editSuggestedIcon;
      editFailIconManual = false;
    } else {
      editFailEmoji = editSuggestedEmoji;
      editFailEmojiManual = false;
    }
  }

  // #1141 — crear una nota nueva desde el picker y enlazarla al objetivo.
  // The page owns the notes list and the goal link; here we only select the
  // created note in the picker.
  async function createLinkedNote(title: string): Promise<Note | void> {
    const n = await onCreateNote(title);
    if (n) editNoteId = n.id;
    return n;
  }

  async function saveSettings() {
    if (!editTitle.trim()) return;
    savingSettings = true;
    try {
      const result = await api.goals.update(goal.id, {
        title: editTitle.trim(),
        temporality: editTemporality,
        measurement_type: editMeasurement,
        target_value: editTargetValue,
        fail_config: editFailConfig,
        fail_emoji: editUseFailIcon ? editFailIcon : editFailEmoji,
        color: editColor,
        note_id: editNoteId,
        tag_id: editTagId,
        max_assignment_days: editMaxAssignmentDays,
        priority: editPriorityChanged ? goalPriorityScore(editPrioritySelection) : editPriority,
      });
      onSaved(result);
    } catch (e) {
      logger.error('Error al guardar ajustes:', e);
    } finally {
      savingSettings = false;
    }
  }
</script>

<!-- svelte-ignore a11y_click_events_have_key_events -->
<div class="goal-settings-backdrop" onclick={onClose} role="presentation">
  <!-- svelte-ignore a11y_click_events_have_key_events -->
  <div
    class="goal-settings-panel slide-down"
    role="dialog"
    aria-modal="true"
    aria-labelledby="goal-settings-heading"
    tabindex="-1"
    {@attach fromAction(focusTrap, () => ({ initialFocus: '#edit-goal-title', onEscape: onClose }))}
    onclick={(e) => e.stopPropagation()}
  >
    <div class="goal-settings-header">
      <div class="goal-settings-title-row">
        <div class="goal-settings-icon-wrap">
          <StreakIcon name={editUseFailIcon ? editFailIcon : editFailEmoji} size={16} color={editColor} />
        </div>
        <div>
          <h3 id="goal-settings-heading" class="goal-settings-heading">{$t('goalDetail.editGoal')}</h3>
          <span class="goal-settings-sub">{$t('goalDetail.editGoalSub')}</span>
        </div>
      </div>
      <button class="history-close-btn" onclick={onClose} title={$t('goalDetail.close')} aria-label={$t('goalDetail.close')}>×</button>
    </div>

    <div class="goal-settings-body">
      <div class="ng-content-area">
        <div class="ng-section-fade settings-basics">
          <div class="ng-section-heading">{$t('goalDetail.basics')}</div>
          <div class="form-field">
            <label for="edit-goal-title" class="label">{$t('goalDetail.goalTitle')}</label>
            <input id="edit-goal-title" class="input w-full" bind:value={editTitle} maxlength="38" />
          </div>
          <div class="form-field basics-frequency">
            <span class="label">{$t('goalDetail.frequency')}</span>
            <TemporalityPicker bind:value={editTemporality} />
          </div>
        </div>

        <div class="ng-section-fade settings-appearance">
          <div class="ng-section-heading">{$t('goalDetail.appearance')}</div>
          <div class="form-field appearance-icon">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
              <span class="label" style="margin:0;">{$t('goalDetail.failIconEmoji')}</span>
              <div style="display:flex; align-items:center; gap:8px;">
                {#if editHasSuggestion && (editUseFailIcon ? editFailIcon !== editSuggestedIcon : editFailEmoji !== editSuggestedEmoji)}
                  <button type="button" class="icon-suggest-btn" onclick={useFailSuggestion}>{$t('goalsPage.useSuggestion')}</button>
                {/if}
                <div class="icon-toggle-row">
                  <button class={['icon-type-btn', { selected: !editUseFailIcon }]} onclick={() => editUseFailIcon = false}>{$t('goalDetail.emoji')}</button>
                  <button class={['icon-type-btn', { selected: editUseFailIcon }]} onclick={() => editUseFailIcon = true}>{$t('goalDetail.icon')}</button>
                </div>
              </div>
            </div>
            {#if !editUseFailIcon}
              <div class="emoji-grid ng-large-grid">
                {#each EMOJIS as e (e)}
                  <button class={['emoji-btn', { selected: editFailEmoji === e }]} onclick={() => { editFailEmoji = e; editFailEmojiManual = true; }}>{e}</button>
                {/each}
              </div>
            {:else}
              <div class="field ng-large-grid" style="display: flex; flex-direction: column; height: 280px; padding: 8px; border: 1px solid var(--border); border-radius: var(--r); background: var(--surface-hover); overflow: hidden;">
                <LazyIconPicker selected={editFailIcon} color={editColor} onSelect={(ic) => { editFailIcon = ic; editFailIconManual = true; }} />
              </div>
            {/if}
          </div>

          <div class="form-field appearance-color">
            <span class="label">{$t('goalDetail.identityColor')}</span>
            <div class="color-presets ng-expanded-presets">
              {#each COLOR_PRESETS as c (c.hex)}
                <button class={['color-dot', { selected: editColor === c.hex }]} aria-pressed={editColor === c.hex} style="background: {c.hex}; color: {c.hex};" onclick={() => editColor = c.hex} title={$t(c.nameKey)} aria-label={$t(c.nameKey)}></button>
              {/each}
              <div class="color-custom" style="background: {editColor};">
                <input type="color" bind:value={editColor} class="color-picker" aria-label={$t('goalsPage.goalColor')} />
              </div>
            </div>
          </div>
        </div>

        <div class="ng-section-fade settings-advanced">
          <div class="ng-section-heading">{$t('goalDetail.advanced')}</div>
          <div class="form-row adv-measure">
            <div class="form-field" style="flex:1;">
              <label for="edit-goal-measurement" class="label">{$t('goalDetail.measurementType')}</label>
              <select id="edit-goal-measurement" class="input w-full" bind:value={editMeasurement}>
                <option value="COUNT">{$t('goalDetail.countNumeric')}</option>
                <option value="BOOLEAN">{$t('goalDetail.booleanDone')}</option>
                <option value="PERCENT">{$t('goalDetail.percent')}</option>
              </select>
            </div>
            <div class="form-field" style="width: 140px;">
              <label for="edit-goal-target" class="label">{$t('goalDetail.target')}</label>
              <input id="edit-goal-target" class="input w-full" type="number" bind:value={editTargetValue} min="1" disabled={editMeasurement === 'BOOLEAN'} />
            </div>
            <div class="form-field" style="width: 140px;">
              <label for="edit-goal-max-days" class="label">{$t('goalDetail.limitDays')}</label>
              <input id="edit-goal-max-days" class="input w-full" type="number" bind:value={editMaxAssignmentDays} min="1" placeholder={$t('goalDetail.unlimited')} />
            </div>
            <div class="form-field" style="width: 140px;">
              <label for="edit-goal-priority" class="label">{$t('goalDetail.priority')}</label>
              <select
                id="edit-goal-priority"
                class="input w-full"
                bind:value={editPrioritySelection}
                onchange={() => (editPriorityChanged = true)}
              >
                {#each GOAL_PRIORITY_OPTIONS as p (p)}
                  <option value={p}>{p === 'NONE' ? $t('goalDetail.priorityNone') : $t('goalDetail.priorityLevel', { values: { level: p } })}</option>
                {/each}
              </select>
            </div>
          </div>

          <div class="form-field adv-fail">
            <span class="label">{$t('goalDetail.failPolicy')}</span>
            <FailPolicyPicker bind:value={editFailConfig} />
          </div>

          <div class="form-row adv-links">
            <div class="form-field" style="flex:1;">
              <label for="edit-goal-note" class="label">{$t('goalDetail.linkToProject')}</label>
              <NoteLinkPicker
                {notes}
                bind:value={editNoteId}
                id="edit-goal-note"
                placeholder={$t('goalDetail.searchNote')}
                onCreateNote={createLinkedNote}
              />
            </div>
            <div class="form-field" style="flex:1;">
              <label for="edit-goal-tag" class="label">{$t('goalDetail.tagSync')}</label>
              <select id="edit-goal-tag" class="input w-full" bind:value={editTagId}>
                <option value={null}>{$t('goalDetail.manualUpdate')}</option>
                {#each notes as n (n.id)}
                  {const tagId = $derived(tags.find(t => t.name === n.title)?.id)}
                  {#if tagId}
                    <option value={tagId}>{n.title} ({$t('goalsPage.autoTracking')})</option>
                  {/if}
                {/each}
              </select>
            </div>
          </div>
        </div>
      </div>

      <div class="ng-bottom-preview">
        <span class="ng-preview-label">{$t('goalDetail.preview')}</span>
        <div class="goal-card preview-card-live" style="border-color: {editColor}; background: color-mix(in srgb, {editColor} 5%, var(--surface));">
          <div class="goal-main">
            <div class="goal-title">
              <span class="emoji-badge" style="display:flex; align-items:center; margin-right:8px;">
                {#if editUseFailIcon}
                  <StreakIcon name={editFailIcon} size={16} color={editColor} />
                {:else}
                  {editFailEmoji}
                {/if}
              </span>
              {editTitle || $t('goalsPage.previewGoalName')}
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="goal-settings-footer">
      <span></span>
      <div class="new-goal-actions">
        <button class="btn btn-ghost" onclick={onClose}>{$t('goalDetail.cancel')}</button>
        <button class="btn btn-primary" onclick={saveSettings} disabled={savingSettings || !editTitle.trim()}>
          {savingSettings ? $t('common.saving') : $t('goalDetail.saveChanges')}
        </button>
      </div>
    </div>
  </div>
</div>

<style>
  .goal-settings-backdrop {
    position: fixed;
    inset: 0;
    z-index: var(--z-overlay);
    backdrop-filter: blur(8px);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 20px;
  }

  .goal-settings-panel {
    background: var(--surface);
    border: 1px solid var(--border);
    box-shadow: 0 24px 80px rgba(0,0,0,0.6);
    display: flex;
    flex-direction: column;
    height: calc(100vh - 40px);
    max-height: calc(100vh - 40px);
    width: min(720px, 100%);
    border-radius: var(--r);
    overflow: hidden;
  }

  .slide-down {
    animation: modalPopIn 0.35s cubic-bezier(0.34, 1.56, 0.64, 1) both;
  }

  @keyframes modalPopIn {
    from { transform: scale(0.95) translateY(10px); opacity: 0; }
    to { transform: scale(1) translateY(0); opacity: 1; }
  }

  .goal-settings-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: var(--s4) var(--s6);
    border-bottom: 1px solid var(--border);
    background: var(--surface);
    flex-shrink: 0;
  }

  .history-close-btn {
    width: 28px;
    height: 28px;
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    font-size: 18px;
    line-height: 1;
  }

  /* 40px tap target (#2288): the 28px visual is unchanged. */
  .history-close-btn::before {
    content: '';
    position: absolute;
    inset: -6px;
  }

  .history-close-btn:hover {
    color: var(--text-primary);
    background: var(--surface-hover);
  }

  .goal-settings-title-row {
    display: flex;
    align-items: center;
    gap: var(--s3);
  }

  .goal-settings-icon-wrap {
    width: 32px;
    height: 32px;
    background: var(--hover);
    border: 1px solid var(--border);
    border-radius: var(--r);
    display: flex;
    align-items: center;
    justify-content: center;
    color: var(--text-secondary);
    flex-shrink: 0;
  }

  .goal-settings-heading {
    font-size: 11px;
    font-weight: 700;
    color: var(--text-muted);
    margin: 0;
    text-transform: uppercase;
    letter-spacing: 0.1em;
    font-family: var(--font-mono);
  }

  .goal-settings-sub {
    display: none;
  }

  .goal-settings-body {
    flex: 1;
    overflow-y: auto;
    padding: var(--s5) var(--s6);
    display: flex;
    flex-direction: column;
    gap: var(--s4);
    min-height: 0;
  }

  .goal-settings-footer {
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

  .ng-content-area {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
    gap: var(--s4);
    overflow-y: auto;
    padding-right: 4px;
  }

  .ng-section-fade {
    display: flex;
    flex-direction: column;
    gap: var(--s4);
    animation: ngFadeIn 0.3s ease;
  }

  .ng-section-heading {
    font-size: 11px;
    font-family: var(--font-mono);
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--text-muted);
    padding-bottom: 6px;
    border-bottom: 1px solid var(--border-light);
    margin-bottom: 4px;
  }

  .settings-basics {
    justify-content: space-between;
  }

  .settings-basics .basics-frequency {
    margin-top: auto;
  }

  .settings-appearance {
    justify-content: space-between;
  }

  .settings-appearance .appearance-icon {
    flex: 1;
  }

  .settings-appearance .appearance-color {
    margin-top: auto;
  }

  .settings-advanced {
    justify-content: space-between;
  }

  .settings-advanced .adv-fail {
    flex: 1;
  }

  .settings-advanced .adv-links {
    margin-top: auto;
  }

  @keyframes ngFadeIn {
    from { opacity: 0; transform: translateY(4px); }
    to { opacity: 1; transform: translateY(0); }
  }

  .ng-large-grid {
    max-height: 280px;
  }

  .ng-expanded-presets {
    justify-content: center;
    gap: 12px;
    padding: 12px;
    background: var(--surface-hover);
    border-radius: var(--r);
    border: 1px solid var(--border);
  }

  .icon-toggle-row { display: flex; gap: 6px; }
  .icon-type-btn {
    flex: 1; padding: 4px 12px; font-size: 11px; font-family: var(--font-mono);
    background: var(--surface); border: 1px solid var(--border);
    border-radius: var(--r); color: var(--text-muted); cursor: pointer;
    transition: all 0.15s;
  }
  .icon-type-btn.selected { border-color: var(--text-primary); color: var(--text-primary); }
  .icon-suggest-btn {
    padding: 4px 10px; font-size: 10px; font-family: var(--font-mono);
    background: transparent; border: 1px solid var(--border); border-radius: var(--r);
    color: var(--text-muted); cursor: pointer; transition: all 0.15s;
  }
  .icon-suggest-btn:hover { color: var(--text-primary); border-color: var(--text-primary); }

  .emoji-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(36px, 1fr));
    gap: 4px;
    background: var(--surface-hover);
    padding: 8px;
    border-radius: var(--r);
    border: 1px solid var(--border);
    max-height: 200px;
    overflow-y: auto;
  }

  .emoji-btn {
    width: 32px;
    height: 32px;
    position: relative;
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

  /* 40px tap target (#2288): transparent overlay grows the hit area
     without growing the 32px visual. */
  .emoji-btn::before {
    content: '';
    position: absolute;
    inset: -4px;
  }

  .emoji-btn:hover { background: var(--elevated); }
  .emoji-btn.selected { border-color: var(--text-primary); background: var(--elevated); }

  .color-presets {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    padding: 6px 0;
    align-items: center;
  }

  .color-dot {
    width: 24px;
    height: 24px;
    position: relative;
    border-radius: 50%;
    border: 2px solid transparent;
    cursor: pointer;
    transition: all 0.15s;
    flex-shrink: 0;
  }

  /* 40px tap target (#2288): the 24px dot keeps its size. */
  .color-dot::before {
    content: '';
    position: absolute;
    inset: -8px;
  }

  .color-dot:hover { transform: scale(1.15); }
  .color-dot.selected { border-color: var(--text-primary); box-shadow: 0 0 0 2px var(--bg), 0 0 0 4px currentColor; }

  .color-custom {
    width: 24px;
    height: 24px;
    border-radius: var(--r);
    border: 1px solid var(--border);
    position: relative;
    cursor: pointer;
    transition: all 0.15s;
  }

  .color-custom:hover { transform: scale(1.1); border-color: var(--text-muted); }

  /* 40px tap target (#2288): the invisible color input overflows the 24px
     swatch so the whole 40px zone opens the picker. */
  .color-picker {
    position: absolute;
    inset: -8px;
    width: auto;
    height: auto;
    opacity: 0;
    cursor: pointer;
    border: none;
    padding: 0;
  }

  .form-row {
    display: flex;
    gap: var(--s3);
    align-items: flex-start;
  }

  .form-field {
    display: flex;
    flex-direction: column;
    gap: 0px;
  }

  .label {
    display: block;
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.1em;
    margin-bottom: 6px;
  }

  .ng-bottom-preview {
    margin-top: var(--s2);
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin-top: auto;
  }

  .ng-preview-label {
    font-size: 10px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.1em;
    text-align: center;
  }

  .goal-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: var(--s3) var(--s4);
    display: flex;
    align-items: center;
    gap: var(--s4);
  }

  .goal-main { flex: 1; min-width: 0; }

  .goal-title {
    font-size: 14px;
    color: var(--text-primary);
    font-weight: 500;
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .emoji-badge { font-size: 16px; }

  .preview-card-live {
    border-width: 1px;
  }

  /* ── Responsive ── */
  @media (max-width: 768px) {
    .goal-settings-backdrop {
      padding: var(--s2);
    }

    .goal-settings-panel {
      width: 100%;
      height: calc(100vh - var(--s4));
      max-height: calc(100vh - var(--s4));
      border-radius: var(--r);
    }

    .goal-settings-header {
      padding: var(--s3) var(--s4);
    }

    .goal-settings-body {
      padding: var(--s3) var(--s4);
      gap: var(--s3);
    }

    .goal-settings-footer {
      padding: var(--s3) var(--s4);
    }

    .form-row {
      flex-direction: column;
      gap: var(--s2);
    }

    /* Counteract inline width: 140px on form fields */
    .form-row .form-field {
      width: 100% !important;
    }

    .emoji-grid {
      grid-template-columns: repeat(auto-fill, minmax(32px, 1fr));
    }

    .ng-expanded-presets {
      gap: var(--s2);
      padding: var(--s2);
    }
  }

  @media (max-width: 480px) {
    .goal-settings-header {
      padding: var(--s2) var(--s3);
    }

    .goal-settings-body {
      padding: var(--s2) var(--s3);
    }

    .goal-settings-footer {
      padding: var(--s2) var(--s3);
    }

    .emoji-grid {
      grid-template-columns: repeat(auto-fill, minmax(28px, 1fr));
    }

    .color-presets {
      gap: var(--s2);
    }

    .color-dot {
      width: 20px;
      height: 20px;
    }

    .color-dot::before {
      inset: -10px;
    }

    .color-custom {
      width: 20px;
      height: 20px;
    }

    .color-picker {
      inset: -10px;
    }
  }
</style>
