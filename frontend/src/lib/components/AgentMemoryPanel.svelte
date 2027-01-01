<script lang="ts">
  import { onMount } from 'svelte';
  import {
    api,
    type AgentMemory,
    type AgentMemoryKind,
    type AgentMemorySettings,
  } from '$lib/api';
  import Card from './Card.svelte';
  import ConfirmDialog from './ConfirmDialog.svelte';
  import { Brain, Download, Pencil, Plus, Trash2 } from '$lib/icons';
  import { getLocale } from '$lib/stores/locale';
  import { t } from 'svelte-i18n';

  const KINDS: AgentMemoryKind[] = ['fact', 'preference', 'commitment', 'person'];
  const EXPORT_FILENAME = 'agent-memories.json';

  let memories = $state<AgentMemory[]>([]);
  let settings = $state<AgentMemorySettings | null>(null);
  let loading = $state(true);
  let error = $state<string | null>(null);
  let filterKind = $state<AgentMemoryKind | ''>('');
  let showExpired = $state(false);
  let confirmClearOpen = $state(false);
  let clearing = $state(false);
  let exporting = $state(false);

  // Add form
  let newKind = $state<AgentMemoryKind>('fact');
  let newContent = $state('');
  let newExpires = $state('');
  let adding = $state(false);

  // Inline edit
  let editingId = $state<number | null>(null);
  let editContent = $state('');

  onMount(() => load());

  async function load() {
    loading = true;
    error = null;
    try {
      const data = await api.ai.memories.list(filterKind || undefined, showExpired);
      memories = data.memories;
      settings = data.settings;
    } catch {
      error = $t('ai.memory.loadError');
      memories = [];
    } finally {
      loading = false;
    }
  }

  async function updateSettings(patch: Parameters<typeof api.ai.memories.settings>[0]) {
    try {
      const res = await api.ai.memories.settings(patch);
      settings = res.settings;
    } catch {
      // notification already shown by api.ts
    }
  }

  async function addMemory() {
    const content = newContent.trim();
    if (!content || adding) return;
    adding = true;
    try {
      const memory = await api.ai.memories.create({
        kind: newKind,
        content,
        expires_at: newExpires ? new Date(newExpires).toISOString() : null,
      });
      memories = [memory, ...memories];
      newContent = '';
      newExpires = '';
    } catch {
      // notification already shown by api.ts
    } finally {
      adding = false;
    }
  }

  function startEdit(memory: AgentMemory) {
    editingId = memory.id;
    editContent = memory.content;
  }

  async function saveEdit(memory: AgentMemory) {
    const content = editContent.trim();
    if (!content) return;
    try {
      const updated = await api.ai.memories.update(memory.id, { content });
      memories = memories.map((m) => (m.id === memory.id ? updated : m));
      editingId = null;
    } catch {
      // notification already shown by api.ts
    }
  }

  async function forget(memory: AgentMemory) {
    try {
      await api.ai.memories.remove(memory.id);
      memories = memories.filter((m) => m.id !== memory.id);
    } catch {
      // notification already shown by api.ts
    }
  }

  async function clearAll() {
    clearing = true;
    try {
      await api.ai.memories.clear(filterKind || undefined);
      await load();
    } catch {
      // notification already shown by api.ts
    } finally {
      clearing = false;
    }
  }

  async function exportMemories() {
    exporting = true;
    try {
      const data = await api.ai.memories.export();
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = EXPORT_FILENAME;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      // notification already shown by api.ts
    } finally {
      exporting = false;
    }
  }

  function formatDate(iso: string | null): string {
    if (!iso) return '—';
    return new Date(iso).toLocaleDateString(getLocale());
  }
</script>

<Card padding="md">
  <div class="memory-panel">
    <div class="memory-header">
      <h3><Brain size={18} /> {$t('ai.memory.title')}</h3>
      <div class="memory-actions">
        <button class="btn-sm" onclick={exportMemories} disabled={exporting}>
          <Download size={14} /> {$t('ai.memory.export')}
        </button>
        {#if memories.length > 0}
          <button
            class="btn-sm btn-danger"
            onclick={() => (confirmClearOpen = true)}
            disabled={clearing}
          >
            <Trash2 size={14} /> {$t('ai.memory.forgetAll')}
          </button>
        {/if}
      </div>
    </div>
    <p class="memory-help">{$t('ai.memory.help')}</p>

    {#if loading}
      <p class="muted">{$t('ai.memory.loading')}</p>
    {:else if error}
      <p class="muted">{error}</p>
    {:else}
      {#if settings}
        <div class="memory-settings">
          <label class="toggle">
            <input
              type="checkbox"
              checked={settings.enabled}
              onchange={() => updateSettings({ enabled: !settings?.enabled })}
            />
            {$t('ai.memory.enabled')}
          </label>
          <label class="toggle">
            <input
              type="checkbox"
              checked={settings.extraction_enabled}
              disabled={!settings.enabled}
              onchange={() =>
                updateSettings({ extraction_enabled: !settings?.extraction_enabled })}
            />
            {$t('ai.memory.extraction')}
          </label>
          <div class="categories">
            <span class="categories-label">{$t('ai.memory.categories')}</span>
            {#each KINDS as kind (kind)}
              <label class="toggle">
                <input
                  type="checkbox"
                  checked={settings.categories[kind]}
                  disabled={!settings.enabled}
                  onchange={() =>
                    updateSettings({
                      categories: { [kind]: !settings?.categories[kind] },
                    })}
                />
                {$t(`ai.memory.kinds.${kind}`)}
              </label>
            {/each}
          </div>
        </div>
      {/if}

      <form
        class="add-form"
        onsubmit={(e) => {
          e.preventDefault();
          void addMemory();
        }}
      >
        <select class="input kind-select" bind:value={newKind} aria-label={$t('ai.memory.kindLabel')}>
          {#each KINDS as kind (kind)}
            <option value={kind}>{$t(`ai.memory.kinds.${kind}`)}</option>
          {/each}
        </select>
        <input
          class="input"
          type="text"
          bind:value={newContent}
          placeholder={$t('ai.memory.contentPlaceholder')}
          maxlength={1000}
        />
        <input
          class="input date-input"
          type="date"
          bind:value={newExpires}
          title={$t('ai.memory.expiresLabel')}
        />
        <button class="btn-sm" type="submit" disabled={adding || !newContent.trim()}>
          <Plus size={14} /> {$t('ai.memory.add')}
        </button>
      </form>

      <div class="list-controls">
        <select
          class="input filter-select"
          bind:value={filterKind}
          onchange={() => load()}
          aria-label={$t('ai.memory.filterLabel')}
        >
          <option value="">{$t('ai.memory.filterAll')}</option>
          {#each KINDS as kind (kind)}
            <option value={kind}>{$t(`ai.memory.kinds.${kind}`)}</option>
          {/each}
        </select>
        <label class="toggle">
          <input type="checkbox" bind:checked={showExpired} onchange={() => load()} />
          {$t('ai.memory.showExpired')}
        </label>
      </div>

      {#if memories.length === 0}
        <p class="muted">{$t('ai.memory.empty')}</p>
      {:else}
        <div class="memory-list">
          {#each memories as memory (memory.id)}
            <div class="memory-item">
              <div class="memory-info">
                <div class="memory-meta">
                  <span class="kind-badge">{$t(`ai.memory.kinds.${memory.kind}`)}</span>
                  <span class="source">{$t(`ai.memory.sources.${memory.source}`)}{memory.source_label ? ` · ${memory.source_label}` : ''}</span>
                  {#if memory.expired}
                    <span class="expired-badge">{$t('ai.memory.expired')}</span>
                  {:else if memory.expires_at}
                    <span class="source">{$t('ai.memory.expiresOn', { values: { date: formatDate(memory.expires_at) } })}</span>
                  {/if}
                </div>
                {#if editingId === memory.id}
                  <div class="edit-row">
                    <input class="input" type="text" bind:value={editContent} maxlength={1000} />
                    <button class="btn-sm" onclick={() => saveEdit(memory)}>{$t('common.save')}</button>
                    <button class="btn-sm" onclick={() => (editingId = null)}>{$t('common.cancel')}</button>
                  </div>
                {:else}
                  <span class="memory-content">{memory.content}</span>
                  <span class="memory-date">{formatDate(memory.updated_at)}</span>
                {/if}
              </div>
              {#if editingId !== memory.id}
                <div class="item-actions">
                  <button class="btn-icon" title={$t('ai.memory.edit')} onclick={() => startEdit(memory)}>
                    <Pencil size={14} />
                  </button>
                  <button class="btn-icon" title={$t('ai.memory.forget')} onclick={() => forget(memory)}>
                    <Trash2 size={14} />
                  </button>
                </div>
              {/if}
            </div>
          {/each}
        </div>
      {/if}
    {/if}
  </div>
</Card>

<ConfirmDialog
  open={confirmClearOpen}
  title={$t('ai.memory.forgetAllTitle')}
  message={$t('ai.memory.forgetAllMessage')}
  confirmLabel={$t('ai.memory.forgetAll')}
  danger
  onConfirm={() => void clearAll()}
  onClose={() => (confirmClearOpen = false)}
/>

<style>
  .memory-panel {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .memory-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .memory-header h3 {
    margin: 0;
    font-size: 1rem;
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .memory-actions {
    display: flex;
    gap: 6px;
  }
  .memory-help {
    margin: 0;
    font-size: 0.8rem;
    color: var(--text-muted, #888888);
  }
  .muted {
    color: var(--text-muted, #888888);
    font-size: 0.85rem;
    text-align: center;
    padding: 16px 0;
    margin: 0;
  }
  .memory-settings {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 8px;
    border: 1px solid var(--border, #1a1a1a);
    border-radius: var(--r, 6px);
    background: var(--surface, transparent);
  }
  .toggle {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 0.85rem;
    cursor: pointer;
  }
  .categories {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
  }
  .categories-label {
    font-size: 0.85rem;
    color: var(--text-muted, #888888);
  }
  .add-form {
    display: flex;
    gap: 6px;
    align-items: center;
  }
  .add-form .input {
    flex: 1;
    min-width: 0;
    font-size: 0.85rem;
    padding: 6px 8px;
  }
  .kind-select {
    flex: 0 0 auto;
    width: auto;
  }
  .date-input {
    flex: 0 0 auto;
    width: auto;
  }
  .list-controls {
    display: flex;
    align-items: center;
    gap: 12px;
  }
  .filter-select {
    font-size: 0.85rem;
    padding: 4px 6px;
    width: auto;
  }
  .memory-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .memory-item {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 8px;
    padding: 8px;
    border-radius: var(--r);
    background: var(--elevated, transparent);
    border: 1px solid var(--border, transparent);
  }
  .memory-info {
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 0;
    flex: 1;
  }
  .memory-meta {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
  }
  .kind-badge {
    font-size: 0.7rem;
    padding: 1px 8px;
    border-radius: 999px;
    border: 1px solid var(--accent, #7c3aed);
    color: var(--accent, #7c3aed);
  }
  .expired-badge {
    font-size: 0.7rem;
    padding: 1px 8px;
    border-radius: 999px;
    border: 1px solid var(--error, #ef4444);
    color: var(--error, #ef4444);
  }
  .source {
    font-size: 0.75rem;
    color: var(--text-muted, #888888);
  }
  .memory-content {
    font-size: 0.9rem;
    word-break: break-word;
  }
  .memory-date {
    font-size: 0.75rem;
    color: var(--text-muted, #888888);
  }
  .edit-row {
    display: flex;
    gap: 6px;
    align-items: center;
  }
  .edit-row .input {
    flex: 1;
    min-width: 0;
    font-size: 0.85rem;
    padding: 4px 8px;
  }
  .item-actions {
    display: flex;
    gap: 4px;
    flex-shrink: 0;
  }
  .btn-sm {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 0.78rem;
    padding: 4px 10px;
    border-radius: var(--r);
    border: 1px solid var(--border, #1a1a1a);
    background: var(--surface, transparent);
    color: var(--text, inherit);
    cursor: pointer;
    white-space: nowrap;
  }
  .btn-sm:hover {
    background: var(--hover, rgba(128, 128, 128, 0.15));
  }
  .btn-sm:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
  .btn-danger {
    color: var(--error, #ef4444);
    border-color: var(--error, #ef4444);
  }
  .btn-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    padding: 4px;
    border: none;
    border-radius: var(--r);
    background: transparent;
    color: var(--text-muted, #888888);
    cursor: pointer;
  }
  .btn-icon:hover {
    background: var(--hover, rgba(128, 128, 128, 0.15));
    color: var(--text, inherit);
  }
  @media (max-width: 640px) {
    .add-form {
      flex-wrap: wrap;
    }
  }
</style>
