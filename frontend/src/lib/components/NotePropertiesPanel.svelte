<script lang="ts">
  // Frontmatter properties panel (#2529) — Obsidian-style typed property rows
  // over the note's YAML frontmatter. Edits rebuild a flat `key: value` body
  // (lib/utils/frontmatter.ts) and write back through setFrontmatterInContent
  // in NoteEditor, so the hidden-slice model and the REST autosave path stay
  // intact in both WYSIWYG and raw textarea modes.
  //
  // Collab caveat: frontmatter lives OUTSIDE the Yjs document — property
  // edits persist only via REST autosave and are not synced to collab peers
  // in realtime.
  import { t } from 'svelte-i18n';
  import { ChevronDown, ChevronRight, Info, Lock, Plus, X } from '$lib/icons';
  import { rise } from '$lib/utils/motion';
  import {
    emitFrontmatterBody,
    frontmatterBody,
    inferScalarRow,
    isManagedFrontmatter,
    isReadonlyKey,
    parseFrontmatterRows,
    SAFE_KEY_RE,
    type FrontmatterRow,
  } from '$lib/utils/frontmatter';

  interface Props {
    /** Raw `---\n…\n---` frontmatter block (empty when the note has none). */
    rawFrontmatter: string;
    /** Commits a rebuilt YAML body back into the note content. */
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onFrontmatterChange?: (yamlBody: string) => void;
  }

  const { rawFrontmatter, onFrontmatterChange }: Props = $props();

  const rows = $derived(parseFrontmatterRows(frontmatterBody(rawFrontmatter)));
  const managed = $derived(isManagedFrontmatter(rows));

  // null → auto: expanded when the note already carries frontmatter.
  let open = $state<boolean | null>(null);
  const expanded = $derived(open ?? rows.length > 0);

  let adding = $state(false);
  let newKey = $state('');
  let newValue = $state('');

  const newKeyValid = $derived(
    SAFE_KEY_RE.test(newKey) &&
      !rows.some((r) => r.key === newKey) &&
      !isReadonlyKey(newKey, managed)
  );

  function emit(nextRows: FrontmatterRow[]) {
    onFrontmatterChange?.(emitFrontmatterBody(nextRows));
  }

  function commitValue(index: number, value: string) {
    const row = rows[index];
    if (!row || isReadonlyKey(row.key, managed) || row.type === 'complex' || row.type === 'raw') {
      return;
    }
    const next = { ...row, value };
    if (row.type === 'list') {
      next.items = value
        .split(',')
        .map((s) => s.trim())
        .filter((s) => s !== '');
    }
    emit(rows.map((r, i) => (i === index ? next : r)));
  }

  function commitCheckbox(index: number, checked: boolean) {
    commitValue(index, String(checked));
  }

  function removeRow(index: number) {
    const row = rows[index];
    if (!row || isReadonlyKey(row.key, managed)) return;
    emit(rows.filter((_, i) => i !== index));
  }

  function commitNew() {
    const key = newKey.trim();
    if (!newKeyValid || !key) return;
    emit([...rows, inferScalarRow(key, newValue.trim())]);
    adding = false;
    newKey = '';
    newValue = '';
  }

  function cancelNew() {
    adding = false;
    newKey = '';
    newValue = '';
  }

  function startAdding() {
    adding = true;
    open = true;
  }

  function onNewKeydown(e: KeyboardEvent) {
    if (e.key === 'Enter') {
      e.preventDefault();
      commitNew();
    } else if (e.key === 'Escape') {
      cancelNew();
    }
  }

  /** Whether a row renders an editable control. */
  function isEditable(row: FrontmatterRow): boolean {
    return row.key !== '' && row.type !== 'complex' && row.type !== 'raw' && !isReadonlyKey(row.key, managed);
  }
</script>

<div class="props-panel">
  <div class="props-head">
    <button
      class="props-toggle"
      onclick={() => (open = !expanded)}
      aria-expanded={expanded}
      aria-controls="note-props-body"
      title={$t('noteEditor.properties')}
    >
      {#if expanded}
        <ChevronDown size={14} />
      {:else}
        <ChevronRight size={14} />
      {/if}
      <span class="props-title">{$t('noteEditor.properties')}</span>
      {#if rows.length > 0}<span class="props-count">{rows.length}</span>{/if}
    </button>
    {#if !adding}
      <button class="icon-btn" onclick={startAdding} title={$t('noteEditor.propertiesAdd')} aria-label={$t('noteEditor.propertiesAdd')}>
        <Plus size={14} />
      </button>
    {/if}
  </div>

  {#if expanded}
    <div id="note-props-body" class="props-body" in:rise={{ duration: 200, y: 4 }}>
      {#if managed}
        <p class="managed-banner" role="note">
          <Info size={13} />
          <span>{$t('noteEditor.propertiesManaged')}</span>
        </p>
      {/if}

      {#each rows as row, i (i)}
        {#if row.type === 'raw'}
          <!-- Verbatim passthrough line (unparseable top-level content). -->
          <div class="prop-row raw" title={$t('noteEditor.propertiesRaw')}>
            <code class="prop-raw">{row.rawLines[0]}</code>
          </div>
        {:else if !isEditable(row)}
          <div class="prop-row">
            <span class="prop-key" title={row.key}>
              {row.key}
              <Lock
                size={11}
                aria-label={$t(
                  row.type === 'complex'
                    ? 'noteEditor.propertiesComplex'
                    : 'noteEditor.propertiesLocked'
                )}
              />
            </span>
            <code class="prop-value raw-value">{row.value || row.rawLines.join(' ').trim()}</code>
          </div>
        {:else}
          <div class="prop-row">
            <span class="prop-key" title={row.key}>{row.key}</span>

            {#if row.type === 'checkbox'}
              <input
                class="prop-check"
                type="checkbox"
                checked={row.value === 'true'}
                onchange={(e) => commitCheckbox(i, e.currentTarget.checked)}
                aria-label={row.key}
              />
            {:else if row.type === 'number'}
              <input
                class="prop-input"
                type="number"
                step="any"
                value={row.value}
                onchange={(e) => commitValue(i, e.currentTarget.value)}
                aria-label={row.key}
              />
            {:else if row.type === 'date'}
              <input
                class="prop-input"
                type="date"
                value={row.value}
                onchange={(e) => commitValue(i, e.currentTarget.value)}
                aria-label={row.key}
              />
            {:else}
              <input
                class="prop-input"
                type="text"
                value={row.value}
                onchange={(e) => commitValue(i, e.currentTarget.value)}
                placeholder={row.type === 'list' ? $t('noteEditor.propertiesListHint') : ''}
                aria-label={row.key}
              />
            {/if}

            <button
              class="icon-btn remove"
              onclick={() => removeRow(i)}
              title={$t('noteEditor.propertiesRemove')}
              aria-label={$t('noteEditor.propertiesRemove')}
            >
              <X size={12} />
            </button>
          </div>
        {/if}
      {/each}

      {#if rows.length === 0 && !adding}
        <p class="props-empty">{$t('noteEditor.propertiesEmpty')}</p>
      {/if}

      {#if adding}
        <div class="prop-row add-row">
          <input
            class="prop-input key-input"
            type="text"
            bind:value={newKey}
            onkeydown={onNewKeydown}
            placeholder={$t('noteEditor.propertiesKeyPlaceholder')}
            aria-label={$t('noteEditor.propertiesKeyPlaceholder')}
          />
          <input
            class="prop-input"
            type="text"
            bind:value={newValue}
            onkeydown={onNewKeydown}
            placeholder={$t('noteEditor.propertiesValuePlaceholder')}
            aria-label={$t('noteEditor.propertiesValuePlaceholder')}
          />
          <button class="icon-btn" onclick={commitNew} disabled={!newKeyValid} title={$t('noteEditor.propertiesAdd')} aria-label={$t('noteEditor.propertiesAdd')}>
            <Plus size={12} />
          </button>
          <button class="icon-btn" onclick={cancelNew} title={$t('common.cancel')} aria-label={$t('common.cancel')}>
            <X size={12} />
          </button>
        </div>
      {/if}
    </div>
  {/if}
</div>

<style>
  .props-panel {
    margin: 8px 24px 0;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    flex-shrink: 0;
  }

  .props-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 4px 8px;
  }

  .props-toggle {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 4px 4px;
    background: none;
    border: none;
    color: var(--text-muted);
    font-family: var(--font-mono);
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.1em;
    cursor: pointer;
  }

  .props-count {
    color: var(--accent);
    font-weight: 400;
  }

  .icon-btn {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 24px;
    height: 24px;
    padding: 0;
    background: none;
    border: none;
    color: var(--text-muted);
    cursor: pointer;
  }

  .icon-btn:hover {
    color: var(--text-primary);
  }

  .icon-btn:disabled {
    opacity: 0.4;
    cursor: default;
  }

  .props-body {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 0 8px 8px;
  }

  .managed-banner {
    display: flex;
    align-items: center;
    gap: 6px;
    margin: 0 0 4px;
    padding: 5px 8px;
    font-size: 11px;
    color: var(--text-muted);
    background: var(--surface-hover);
    border-radius: var(--r);
  }

  .prop-row {
    display: flex;
    align-items: center;
    gap: 8px;
    min-height: 28px;
  }

  .prop-row.raw {
    overflow: hidden;
  }

  .prop-raw {
    font-family: var(--font-mono);
    font-size: 11px;
    color: var(--text-muted);
    white-space: nowrap;
    text-overflow: ellipsis;
    overflow: hidden;
  }

  .prop-key {
    display: flex;
    align-items: center;
    gap: 5px;
    width: 140px;
    min-width: 80px;
    flex-shrink: 0;
    font-family: var(--font-mono);
    font-size: 12px;
    color: var(--text-muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .prop-input {
    flex: 1;
    min-width: 0;
    padding: 3px 6px;
    font-size: 12px;
    font-family: var(--font-sans);
    color: var(--text-primary);
    background: transparent;
    border: 1px solid transparent;
    border-radius: var(--r);
  }

  .prop-input:hover {
    background: var(--surface-hover);
  }

  .prop-input:focus-visible {
    outline: none;
    border-color: var(--border);
    background: var(--surface-hover);
  }

  .key-input {
    width: 140px;
    min-width: 80px;
    flex: 0 0 auto;
    font-family: var(--font-mono);
    border-color: var(--border);
  }

  .prop-check {
    margin: 0 0 0 6px;
    accent-color: var(--accent);
  }

  .raw-value {
    flex: 1;
    min-width: 0;
    font-size: 11px;
    color: var(--text-muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .props-empty {
    margin: 0;
    padding: 4px 0;
    font-size: 11px;
    color: var(--text-muted);
  }

  .add-row {
    margin-top: 2px;
  }
</style>
