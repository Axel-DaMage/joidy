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
  import GoalSettingsModal from '$lib/components/goalDetail/GoalSettingsModal.svelte';
  import { DEFAULT_GOAL_COLOR } from '$lib/utils/goalColors';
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

  let showSettings = $state(false);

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
      loadError = e instanceof Error ? e.message : $t('goalDetail.loadError');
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
    showSettings = true;
  }

  function handleSettingsSaved(updated: Goal) {
    goal = updated;
    showSettings = false;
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
  // Returns the created note so callers (settings modal, the editor's
  // pomodoro link action #2522) can persist the link via api.goals.update.
  async function createNoteAndLink(title: string): Promise<Note | void> {
    try {
      const n = await api.notes.create({
        title,
        content: `# ${title}\n`,
        tags: [],
      });
      notes = [n, ...notes];
      if (goal) goal.note_id = n.id;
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

  // Editor-side updates that bypass the settings modal (the pomodoro
  // popover's create-and-link-note action, #2522) persist immediately —
  // merge the server-updated goal into local state for the same reason.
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

{#if showSettings && goal}
  <GoalSettingsModal
    {goal}
    {notes}
    {tags}
    onClose={() => (showSettings = false)}
    onSaved={handleSettingsSaved}
    onCreateNote={createNoteAndLink}
  />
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
</style>
