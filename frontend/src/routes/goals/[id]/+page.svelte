<script lang="ts">
  import { onMount } from 'svelte';
  // Kit 3: afterNavigate ya NO entrega params/url en el nivel superior del
  // objeto de navegación (viven en nav.to/nav.from) y, además, el dispatch de
  // la navegación inicial (type 'enter') corre antes de que los callbacks
  // registrados vía onMount existan, así que en una carga directa (F5 o link
  // externo) afterNavigate NO se dispara. Por eso el id inicial se lee de
  // page ($app/state, lectura puntual no reactiva) y las navegaciones
  // cliente (goal → goal sin desmontar) llegan por nav.to.params.
  import { afterNavigate } from '$app/navigation';
  import { goto } from '$app/navigation';
  import { resolve } from '$app/paths';
  import { page } from '$app/state';
  import { api, type Goal, type GoalContext, type Tag as TagType, type Note } from '$lib/api';
  import { logger } from '$lib/utils/logger';
  import { savePref } from '$lib/utils/persistedState';
  import { suggestEmoji, suggestIcon, suggestIconKey } from '$lib/utils/iconSuggest';
  import LazyIconPicker from '$lib/components/LazyIconPicker.svelte';
  import NoteLinkPicker from '$lib/components/NoteLinkPicker.svelte';
  import StreakIcon from '$lib/components/StreakIcon.svelte';
  import { focusTrap } from '$lib/actions/focusTrap';
  import { GOALS_SPECIFIC_COLOR_PRESETS, DEFAULT_GOAL_COLOR } from '$lib/utils/goalColors';
  import {
    GOAL_PRIORITY_OPTIONS,
    goalPriorityScore,
    goalPrioritySelection,
    type GoalPrioritySelection,
  } from '$lib/utils/goalTriage';
  import { t } from 'svelte-i18n';

  // Lazy-load the heavy GoalEditor (461 lines, pulls in marked, dompurify,
  // highlight.js) so it is split into a separate chunk and only downloaded
  // when the goal detail/edit page is opened (#347). A failed chunk surfaces
  // an error + retry instead of an infinite "Cargando editor…" (#1459).
  let GoalEditor = $state<typeof import('$lib/components/GoalEditor.svelte').default | null>(
    null
  );
  let editorChunkError = $state(false);
  let editorChunkLoading = false;
  function ensureGoalEditor() {
    if (!GoalEditor && !editorChunkError && !editorChunkLoading) {
      editorChunkLoading = true;
      import('$lib/components/GoalEditor.svelte')
        .then((m) => (GoalEditor = m.default))
        .catch((err) => {
          logger.error('[goalDetail] GoalEditor chunk failed:', err);
          editorChunkError = true;
        })
        .finally(() => (editorChunkLoading = false));
    }
  }
  function retryGoalEditor() {
    editorChunkError = false;
    ensureGoalEditor();
  }

  let goal = $state<Goal | null>(null);
  let goalContent = $state('');
  let loading = $state(true);
  let loadError = $state<string | null>(null);

  let tags = $state<TagType[]>([]);
  let notes = $state<Note[]>([]);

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

  const TEMPORALITIES: Goal['temporality'][] = ['DAILY', 'WEEKLY', 'MONTHLY', 'ANNUAL', 'ONEOFF'];
  const COLOR_PRESETS = GOALS_SPECIFIC_COLOR_PRESETS;

  let showSettings = $state(false);
  let settingsSection = $state<'basics' | 'appearance' | 'advanced'>('basics');
  let editTitle = $state('');
  let editTemporality = $state<Goal['temporality']>('DAILY');
  let editMeasurement = $state<Goal['measurement_type']>('COUNT');
  let editTargetValue = $state(1);
  let editFailConfig = $state<Goal['fail_config']>('STATIC');
  let editColor = $state(DEFAULT_GOAL_COLOR);
  let editMaxAssignmentDays = $state<number | null>(null);
  let editPriority = $state(0);
  let editPrioritySelection = $state<GoalPrioritySelection>('NONE');
  let editPriorityChanged = $state(false);
  let editNoteId = $state<number | null>(null);
  let editTagId = $state<number | null>(null);
  let editUseFailIcon = $state(false);
  let editFailEmoji = $state('🔴');
  let editFailIcon = $state('Activity');
  // #1092 — la elección manual del usuario no se sobreescribe
  let editFailEmojiManual = $state(false);
  let editFailIconManual = $state(false);
  let savingSettings = $state(false);

  let goalId = $state(0);
  function syncGoalId(rawId: string | undefined) {
    const parsed = parseInt(rawId || '0');
    if (parsed > 0) {
      goalId = parsed;
      // Persist the open goal so the /goals editor list re-highlights it on
      // the next visit (#1673).
      savePref('goals', 'editorGoalId', parsed);
    } else {
      // Invalid id (NaN/0/negative) never triggered loadGoal, leaving the
      // page stuck on the loading spinner forever — fail loudly instead.
      loading = false;
      loadError = $t('goalDetail.notFound');
    }
  }
  onMount(() => {
    ensureGoalEditor();
    syncGoalId(page.params?.id);
  });
  afterNavigate((nav) => {
    syncGoalId(nav.to?.params?.id);
  });

  // #1092 — sugerencia automática al editar el título; el valor ya guardado
  // cuenta como manual, así que solo se usa si se pulsa "usar sugerencia"
  const editSuggestedEmoji = $derived(suggestEmoji(editTitle));
  const editSuggestedIcon = $derived(suggestIcon(editTitle));
  const editHasSuggestion = $derived(suggestIconKey(editTitle) !== null);
  $effect(() => {
    if (!editFailEmojiManual) editFailEmoji = suggestEmoji(editTitle);
  });
  $effect(() => {
    if (!editFailIconManual) editFailIcon = suggestIcon(editTitle);
  });

  // Kit 3: goalId llega vía onMount (carga directa) o afterNavigate
  // (navegación cliente, puede correr después del mount); la carga se dispara
  // reactivamente al tener id, y de nuevo si se navega a otro objetivo sin
  // desmontar el componente.
  let loadedForId = 0;
  $effect(() => {
    if (goalId > 0 && goalId !== loadedForId) {
      loadedForId = goalId;
      loadGoal();
      loadMeta();
    }
  });

  async function loadGoal() {
    loading = true;
    loadError = null;
    try {
      goal = await api.goals.get(goalId);
      const res = await api.goals.getContent(goalId);
      if (res) {
        goalContent = res.content || '';
        if (goal && res.title) goal.title = res.title;
      } else {
        goalContent = goal?.description || '';
      }
    } catch (e) {
      loadError = e instanceof Error ? e.message : 'Error al cargar objetivo';
    } finally {
      loading = false;
    }
  }

  async function loadMeta() {
    try {
      [tags, notes] = await Promise.all([api.tags.list(), api.notes.list()]);
    } catch (e) {
      logger.error('Error al cargar notas/tags:', e);
    }
  }

  function openSettings() {
    if (!goal) return;
    editTitle = goal.title || '';
    editTemporality = goal.temporality || 'DAILY';
    editMeasurement = goal.measurement_type || 'COUNT';
    editTargetValue = goal.target_value || 1;
    editFailConfig = goal.fail_config || 'STATIC';
    editColor = goal.color || DEFAULT_GOAL_COLOR;
    editMaxAssignmentDays = goal.max_assignment_days ?? null;
    editPriority = goal.priority ?? 0;
    editPrioritySelection = goalPrioritySelection(editPriority);
    editPriorityChanged = false;
    editNoteId = goal.note_id ?? null;
    editTagId = goal.tag_id ?? null;

    const failVal = goal.fail_emoji || '🔴';
    if (EMOJIS.includes(failVal)) {
      editUseFailIcon = false;
      editFailEmoji = failVal;
      editFailIcon = 'Activity';
    } else {
      editUseFailIcon = true;
      editFailIcon = failVal;
      editFailEmoji = '🔴';
    }
    editFailEmojiManual = true;
    editFailIconManual = true;

    settingsSection = 'basics';
    showSettings = true;
  }

  function useFailSuggestion() {
    if (editUseFailIcon) {
      editFailIcon = editSuggestedIcon;
      editFailIconManual = false;
    } else {
      editFailEmoji = editSuggestedEmoji;
      editFailEmojiManual = false;
    }
  }

  async function saveSettings() {
    if (!goal || !editTitle.trim()) return;
    savingSettings = true;
    try {
      const result = await api.goals.update(goalId, {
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
      goal = result;
      showSettings = false;
    } catch (e) {
      logger.error('Error al guardar ajustes:', e);
    } finally {
      savingSettings = false;
    }
  }

  async function handleSave(detail: { title: string; content: string }) {
    if (!goal) return;
    try {
      await api.goals.saveContent(goalId, {
        ...detail,
        temporality: goal.temporality || 'DAILY',
        context: goal.context || 'ANY',
        measurement_type: goal.measurement_type || 'COUNT',
        target_value: goal.target_value || 1,
        state: goal.state || 'ACTIVE',
        fail_config: goal.fail_config || 'STATIC',
        fail_emoji: goal.fail_emoji || '🔴',
        color: goal.color || DEFAULT_GOAL_COLOR,
        theme: goal.theme || 'solid',
        note_id: goal.note_id,
        tag_id: goal.tag_id,
        parent_id: goal.parent_id,
        max_assignment_days: goal.max_assignment_days,
        description: detail.content,
      });
    } catch (e) {
      logger.error('Save error:', e);
    }
  }

  function handleCancel() {
    goto(resolve('/goals'));
  }

  // #1141 — crear una nota nueva desde el picker y enlazarla al objetivo.
  // Returns the created note so the GoalEditor properties panel (#935) can
  // persist the link via api.goals.update as well.
  async function createNoteAndLink(title: string): Promise<Note | void> {
    try {
      const n = await api.notes.create({
        title,
        content: `# ${title}\n`,
        tags: [],
      });
      notes = [n, ...notes];
      if (goal) goal.note_id = n.id;
      editNoteId = n.id;
      return n;
    } catch (e) {
      logger.error('Error al crear la nota vinculada:', e);
    }
  }

  async function handleComplete() {
    if (!goal) return;
    try {
      if (goal.is_completed) {
        const updated = await api.goals.update(goalId, { state: 'ACTIVE' });
        goal = updated;
      } else {
        const res = await api.goals.complete(goalId);
        goal = res.goal;
      }
    } catch (e) {
      logger.error('Error al cambiar estado de completado:', e);
    }
  }

  async function handleDelete() {
    if (!goal) return;
    try {
      await api.goals.delete(goalId);
      goto(resolve('/goals'));
    } catch (e) {
      logger.error('Error al eliminar objetivo:', e);
    }
  }

  // Context chips inside GoalEditor persist immediately — sync local state
  // so later content saves don't overwrite the new value (#1200).
  function handleContextChange(detail: { context: GoalContext; goal: Goal }) {
    if (goal) goal = { ...goal, ...detail.goal, context: detail.context };
  }

  // Properties panel edits (#935) also persist immediately — merge the
  // server-updated goal into local state for the same reason.
  function handleGoalUpdate(detail: { goal: Goal }) {
    if (goal) goal = { ...goal, ...detail.goal };
  }
</script>

<div class="goal-detail-page">
  {#if loading}
    <div class="loading">{$t('goalDetail.loading')}</div>
  {:else if loadError}
    <div class="error">{loadError}</div>
  {:else if goal}
    {#if GoalEditor}
      <GoalEditor
        {goal}
        content={goalContent}
        {notes}
        {tags}
        onCreateNote={createNoteAndLink}
        onSave={handleSave}
        onEdit={openSettings}
        onCancel={handleCancel}
        onComplete={handleComplete}
        onDelete={handleDelete}
        onContextChange={handleContextChange}
        onGoalUpdate={handleGoalUpdate}
      />
    {:else if editorChunkError}
      <div class="error">
        <span>{$t('common.loadFailed')}</span>
        <button class="btn btn-ghost" onclick={retryGoalEditor}>{$t('common.retry')}</button>
      </div>
    {:else}
      <div class="loading">{$t('goalDetail.editorLoading')}</div>
    {/if}
  {:else}
    <div class="error">{$t('goalDetail.notFound')}</div>
  {/if}
</div>

{#if showSettings}
  <!-- svelte-ignore a11y_click_events_have_key_events -->
  <!-- svelte-ignore a11y_no_static_element_interactions -->
  <div class="goal-settings-backdrop" onclick={() => showSettings = false} role="presentation">
    <!-- svelte-ignore a11y_click_events_have_key_events -->
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <div
      class="goal-settings-panel slide-down"
      role="dialog"
      aria-modal="true"
      aria-labelledby="goal-settings-heading"
      tabindex="-1"
      use:focusTrap={{ initialFocus: '#edit-goal-title', onEscape: () => (showSettings = false) }}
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
        <button class="history-close-btn" onclick={() => showSettings = false} title={$t('goalDetail.close')} aria-label={$t('goalDetail.close')}>×</button>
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
              <div class="ng-freq-grid">
                {#each TEMPORALITIES as temp (temp)}
                  <button class="ng-freq-btn" class:active={editTemporality === temp} onclick={() => editTemporality = temp}>
                    {temp === 'DAILY' ? 'Diario' : temp === 'WEEKLY' ? 'Semanal' : temp === 'MONTHLY' ? 'Mensual' : temp === 'ANNUAL' ? 'Anual' : 'Único'}
                  </button>
                {/each}
              </div>
            </div>
          </div>

          <div class="ng-section-fade settings-appearance">
            <div class="ng-section-heading">{$t('goalDetail.appearance')}</div>
            <div class="form-field appearance-icon">
              <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
                <span class="label" style="margin:0;">{$t('goalDetail.failIconEmoji')}</span>
                <div style="display:flex; align-items:center; gap:8px;">
                  {#if editHasSuggestion && (editUseFailIcon ? editFailIcon !== editSuggestedIcon : editFailEmoji !== editSuggestedEmoji)}
                    <button type="button" class="icon-suggest-btn" onclick={useFailSuggestion}>usar sugerencia</button>
                  {/if}
                  <div class="icon-toggle-row">
                    <button class="icon-type-btn" class:selected={!editUseFailIcon} onclick={() => editUseFailIcon = false}>{$t('goalDetail.emoji')}</button>
                    <button class="icon-type-btn" class:selected={editUseFailIcon} onclick={() => editUseFailIcon = true}>{$t('goalDetail.icon')}</button>
                  </div>
                </div>
              </div>
              {#if !editUseFailIcon}
                <div class="emoji-grid ng-large-grid">
                  {#each EMOJIS as e (e)}
                    <button class="emoji-btn" class:selected={editFailEmoji === e} onclick={() => { editFailEmoji = e; editFailEmojiManual = true; }}>{e}</button>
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
                  <button class="color-dot" class:selected={editColor === c.hex} aria-pressed={editColor === c.hex} style="background: {c.hex}; color: {c.hex};" onclick={() => editColor = c.hex} title={c.name} aria-label={c.name}></button>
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
              <div class="ng-fail-options">
                <button class="ng-fail-btn" class:active={editFailConfig === 'STATIC'} onclick={() => editFailConfig = 'STATIC'}>
                  <strong>{$t('goalDetail.static')}</strong>
                  <span>{$t('goalDetail.staticDesc')}</span>
                </button>
                <button class="ng-fail-btn" class:active={editFailConfig === 'ROLLOVER'} onclick={() => editFailConfig = 'ROLLOVER'}>
                  <strong>{$t('goalDetail.rollover')}</strong>
                  <span>{$t('goalDetail.rolloverDesc')}</span>
                </button>
                <button class="ng-fail-btn" class:active={editFailConfig === 'SNOWBALL'} onclick={() => editFailConfig = 'SNOWBALL'}>
                  <strong>{$t('goalDetail.snowball')}</strong>
                  <span>{$t('goalDetail.snowballDesc')}</span>
                </button>
              </div>
            </div>

            <div class="form-row adv-links">
              <div class="form-field" style="flex:1;">
                <label for="edit-goal-note" class="label">{$t('goalDetail.linkToProject')}</label>
                <NoteLinkPicker
                  {notes}
                  bind:value={editNoteId}
                  id="edit-goal-note"
                  placeholder={$t('goalDetail.searchNote')}
                  onCreateNote={createNoteAndLink}
                />
              </div>
              <div class="form-field" style="flex:1;">
                <label for="edit-goal-tag" class="label">{$t('goalDetail.tagSync')}</label>
                <select id="edit-goal-tag" class="input w-full" bind:value={editTagId}>
                  <option value={null}>{$t('goalDetail.manualUpdate')}</option>
                  {#each notes as n (n.id)}
                    {@const tagId = tags.find(t => t.name === n.title)?.id}
                    {#if tagId}
                      <option value={tagId}>{n.title} (Auto-rastreo)</option>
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
                {editTitle || 'Nombre del objetivo...'}
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="goal-settings-footer">
        <span></span>
        <div class="new-goal-actions">
          <button class="btn btn-ghost" onclick={() => showSettings = false}>{$t('goalDetail.cancel')}</button>
          <button class="btn btn-primary" onclick={saveSettings} disabled={savingSettings || !editTitle.trim()}>
            {savingSettings ? 'Guardando...' : 'Guardar cambios'}
          </button>
        </div>
      </div>
    </div>
  </div>
{/if}

<style>
  .goal-detail-page {
    height: 100%;
    display: flex;
    flex-direction: column;
    background: var(--bg);
  }

  .loading, .error {
    padding: 24px;
    color: var(--text-muted);
    font-size: 14px;
  }

  .error {
    color: var(--error);
  }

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
    border-radius: 16px;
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
    display: flex;
    align-items: center;
    justify-content: center;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    font-size: 18px;
    line-height: 1;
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
    border-radius: 8px;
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

  .ng-freq-grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 8px;
  }

  .ng-freq-btn {
    padding: 10px;
    font-size: 12px;
    background: var(--surface-hover);
    border: 1px solid var(--border);
    border-radius: 6px;
    color: var(--text-muted);
    cursor: pointer;
    transition: all 0.2s;
  }

  .ng-freq-btn:hover { border-color: var(--text-muted); }
  .ng-freq-btn.active { background: var(--hover); color: var(--text-primary); border-color: var(--text-primary); }

  .ng-large-grid {
    max-height: 280px;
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
    border-radius: 8px;
    text-align: left;
    cursor: pointer;
    transition: all 0.2s;
  }

  .ng-fail-btn strong { font-size: 13px; color: var(--text-secondary); }
  .ng-fail-btn span { font-size: 11px; color: var(--text-muted); margin-top: 2px; }
  .ng-fail-btn:hover { border-color: var(--text-muted); }
  .ng-fail-btn.active { background: rgba(var(--primary-rgb, 139, 92, 246), 0.1); border-color: var(--primary); }

  .ng-expanded-presets {
    justify-content: center;
    gap: 12px;
    padding: 12px;
    background: var(--surface-hover);
    border-radius: 8px;
    border: 1px solid var(--border);
  }

  .icon-toggle-row { display: flex; gap: 6px; }
  .icon-type-btn {
    flex: 1; padding: 4px 12px; font-size: 11px; font-family: var(--font-mono);
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 4px; color: var(--text-muted); cursor: pointer;
    transition: all 0.15s;
  }
  .icon-type-btn.selected { border-color: var(--text-primary); color: var(--text-primary); }
  .icon-suggest-btn {
    padding: 4px 10px; font-size: 10px; font-family: var(--font-mono);
    background: transparent; border: 1px solid var(--border); border-radius: 4px;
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
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 16px;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
    cursor: pointer;
    transition: all 0.2s;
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
    border-radius: 50%;
    border: 2px solid transparent;
    cursor: pointer;
    transition: all 0.15s;
    flex-shrink: 0;
  }

  .color-dot:hover { transform: scale(1.15); }
  .color-dot.selected { border-color: var(--text-primary); box-shadow: 0 0 0 2px var(--bg), 0 0 0 4px currentColor; }

  .color-custom {
    width: 24px;
    height: 24px;
    border-radius: 4px;
    overflow: hidden;
    border: 1px solid var(--border);
    position: relative;
    cursor: pointer;
    transition: all 0.15s;
  }

  .color-custom:hover { transform: scale(1.1); border-color: var(--text-muted); }

  .color-picker {
    position: absolute;
    top: 0;
    left: 0;
    width: 100%;
    height: 100%;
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

    .ng-freq-grid {
      grid-template-columns: repeat(2, 1fr);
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

    .ng-freq-grid {
      grid-template-columns: 1fr 1fr;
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

    .color-custom {
      width: 20px;
      height: 20px;
    }
  }
</style>