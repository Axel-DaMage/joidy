<script lang="ts">
  import {
    ALargeSmall,
    ListIndentIncrease,
    ListOrdered,
    Pilcrow,
    SpellCheck2,
    SquarePen,
    Terminal,
    TextWrap,
    Timer,
    Type,
  } from '$lib/icons';
  import { vimModeEnabled, isTouchDevice } from '$lib/stores/vim';
  import {
    editorPrefs,
    FONT_STACKS,
    EDITOR_TAB_SIZES,
    EDITOR_FONT_SIZE_MIN,
    EDITOR_FONT_SIZE_MAX,
    EDITOR_AUTOSAVE_MIN_MS,
    EDITOR_AUTOSAVE_MAX_MS,
    type EditorFontFamily,
    type EditorDefaultMode,
  } from '$lib/stores/editorPrefs';
  import { t } from 'svelte-i18n';

  // Coarse-pointer-only devices can't use modal editing — show the toggle
  // disabled with the hint instead of hiding the row, so the setting's
  // behavior stays discoverable (#1666).
  const touchOnly = $derived(isTouchDevice());

  const FONT_FAMILIES: { value: EditorFontFamily; labelKey: string }[] = [
    { value: 'mono', labelKey: 'settings.editor.fontMono' },
    { value: 'sans', labelKey: 'settings.editor.fontSans' },
    { value: 'serif', labelKey: 'settings.editor.fontSerif' },
  ];

  const AUTOSAVE_DELAYS_MS = [500, 1000, 2000, 3000, 5000, 10000, 30000];

  function setDefaultMode(mode: EditorDefaultMode) {
    editorPrefs.patch({ defaultMode: mode });
  }

  function onFontSizeChange(e: Event) {
    const v = Number((e.currentTarget as HTMLInputElement).value);
    if (!Number.isFinite(v)) return;
    const clamped = Math.min(EDITOR_FONT_SIZE_MAX, Math.max(EDITOR_FONT_SIZE_MIN, Math.round(v)));
    editorPrefs.patch({ fontSize: clamped });
  }
</script>

<!-- Editor — el marco (título/descripción/borde) lo aporta SettingsSection (#1671). -->
<div class="section-content">
  <!-- Default editing surface (#2556) -->
  <div class="row">
    <div class="row-label">
      <SquarePen size={13} />
      <span>{$t('settings.editor.defaultMode')}</span>
    </div>
    <button
      class="toggle"
      role="switch"
      aria-checked={$editorPrefs.defaultMode === 'raw'}
      aria-label={$t('settings.editor.defaultMode')}
      onclick={() => setDefaultMode($editorPrefs.defaultMode === 'wysiwyg' ? 'raw' : 'wysiwyg')}
      title={$t('settings.editor.defaultModeHint')}
    >
      <span class={{ active: $editorPrefs.defaultMode === 'wysiwyg' }}>
        {$t('settings.editor.modeVisual')}
      </span>
      <span class="sep">/</span>
      <span class={{ active: $editorPrefs.defaultMode === 'raw' }}>
        {$t('settings.editor.modeRaw')}
      </span>
    </button>
  </div>
  <div class="row-hint">{$t('settings.editor.defaultModeHint')}</div>

  <div class="row">
    <div class="row-label">
      <Terminal size={13} />
      <span>{$t('settings.editor.vimMode')}</span>
    </div>
    <button
      class="toggle"
      disabled={touchOnly}
      onclick={() => vimModeEnabled.toggle()}
    >
      <span class={{ active: !$vimModeEnabled }}>{$t('settings.editor.off')}</span>
      <span class="sep">/</span>
      <span class={{ active: $vimModeEnabled }}>{$t('settings.editor.on')}</span>
    </button>
  </div>

  <!-- Typography (#2555) -->
  <div class="row">
    <div class="row-label">
      <Type size={13} />
      <span id="se-font-family-label">{$t('settings.editor.fontFamily')}</span>
    </div>
    <select
      class="setting-input mono inline-select"
      aria-labelledby="se-font-family-label"
      value={$editorPrefs.fontFamily}
      onchange={(e) =>
        editorPrefs.patch({ fontFamily: (e.currentTarget as HTMLSelectElement).value as EditorFontFamily })}
    >
      {#each FONT_FAMILIES as f (f.value)}
        <option value={f.value}>{$t(f.labelKey)}</option>
      {/each}
    </select>
  </div>

  <div class="row">
    <div class="row-label">
      <ALargeSmall size={13} />
      <span id="se-font-size-label">{$t('settings.editor.fontSize')}</span>
    </div>
    <input
      type="number"
      class="setting-input mono inline-select"
      min={EDITOR_FONT_SIZE_MIN}
      max={EDITOR_FONT_SIZE_MAX}
      step="1"
      aria-labelledby="se-font-size-label"
      value={$editorPrefs.fontSize}
      onchange={onFontSizeChange}
    />
  </div>
  <div class="row-hint">{$t('settings.editor.fontSizeHint')}</div>

  <div class="row">
    <div class="row-label">
      <ListIndentIncrease size={13} />
      <span id="se-tab-size-label">{$t('settings.editor.tabSize')}</span>
    </div>
    <select
      class="setting-input mono inline-select"
      aria-labelledby="se-tab-size-label"
      value={$editorPrefs.tabSize}
      onchange={(e) =>
        editorPrefs.patch({ tabSize: Number((e.currentTarget as HTMLSelectElement).value) })}
    >
      {#each EDITOR_TAB_SIZES as size (size)}
        <option value={size}>{size}</option>
      {/each}
    </select>
  </div>

  <!-- Reading aids -->
  <div class="row">
    <div class="row-label">
      <SpellCheck2 size={13} />
      <span>{$t('settings.editor.spellcheck')}</span>
    </div>
    <button
      class="toggle"
      role="switch"
      aria-checked={$editorPrefs.spellcheck}
      aria-label={$t('settings.editor.spellcheck')}
      onclick={() => editorPrefs.patch({ spellcheck: !$editorPrefs.spellcheck })}
    >
      <span class={{ active: !$editorPrefs.spellcheck }}>{$t('settings.editor.off')}</span>
      <span class="sep">/</span>
      <span class={{ active: $editorPrefs.spellcheck }}>{$t('settings.editor.on')}</span>
    </button>
  </div>
  <div class="row-hint">{$t('settings.editor.spellcheckHint')}</div>

  <div class="row">
    <div class="row-label">
      <ListOrdered size={13} />
      <span>{$t('settings.editor.lineNumbers')}</span>
    </div>
    <button
      class="toggle"
      role="switch"
      aria-checked={$editorPrefs.lineNumbers}
      aria-label={$t('settings.editor.lineNumbers')}
      onclick={() => editorPrefs.patch({ lineNumbers: !$editorPrefs.lineNumbers })}
    >
      <span class={{ active: !$editorPrefs.lineNumbers }}>{$t('settings.editor.off')}</span>
      <span class="sep">/</span>
      <span class={{ active: $editorPrefs.lineNumbers }}>{$t('settings.editor.on')}</span>
    </button>
  </div>

  <div class="row">
    <div class="row-label">
      <TextWrap size={13} />
      <span>{$t('settings.editor.wordWrap')}</span>
    </div>
    <button
      class="toggle"
      role="switch"
      aria-checked={$editorPrefs.wordWrap}
      aria-label={$t('settings.editor.wordWrap')}
      onclick={() => editorPrefs.patch({ wordWrap: !$editorPrefs.wordWrap })}
    >
      <span class={{ active: !$editorPrefs.wordWrap }}>{$t('settings.editor.off')}</span>
      <span class="sep">/</span>
      <span class={{ active: $editorPrefs.wordWrap }}>{$t('settings.editor.on')}</span>
    </button>
  </div>

  <div class="row">
    <div class="row-label">
      <Pilcrow size={13} />
      <span>{$t('settings.editor.typewriterMode')}</span>
    </div>
    <button
      class="toggle"
      role="switch"
      aria-checked={$editorPrefs.typewriterMode}
      aria-label={$t('settings.editor.typewriterMode')}
      onclick={() => editorPrefs.patch({ typewriterMode: !$editorPrefs.typewriterMode })}
      title={$t('settings.editor.typewriterModeHint')}
    >
      <span class={{ active: !$editorPrefs.typewriterMode }}>{$t('settings.editor.off')}</span>
      <span class="sep">/</span>
      <span class={{ active: $editorPrefs.typewriterMode }}>{$t('settings.editor.on')}</span>
    </button>
  </div>
  <div class="row-hint">{$t('settings.editor.typewriterModeHint')}</div>

  <!-- Autosave -->
  <div class="row">
    <div class="row-label">
      <Timer size={13} />
      <span id="se-autosave-label">{$t('settings.editor.autosaveDelay')}</span>
    </div>
    <select
      class="setting-input mono inline-select"
      aria-labelledby="se-autosave-label"
      value={$editorPrefs.autosaveDelayMs}
      onchange={(e) =>
        editorPrefs.patch({
          autosaveDelayMs: Number((e.currentTarget as HTMLSelectElement).value),
        })}
    >
      {#each AUTOSAVE_DELAYS_MS as ms (ms)}
        <option value={ms} disabled={ms < EDITOR_AUTOSAVE_MIN_MS || ms > EDITOR_AUTOSAVE_MAX_MS}>
          {ms >= 1000 ? `${ms / 1000}s` : `${ms}ms`}
        </option>
      {/each}
    </select>
  </div>
  <div class="row-hint">{$t('settings.editor.autosaveDelayHint')}</div>

  <!-- Live preview: static sample note styled by every visual pref — the
       typography, tab indent, line-number gutter and layout changes are
       visible without opening a real note. -->
  <div class="row-hint">{$t('settings.editor.previewLabel')}</div>
  <div
    class={[
      'editor-preview',
      { typewriter: $editorPrefs.typewriterMode, nowrap: !$editorPrefs.wordWrap },
    ]}
    style="font-family: {FONT_STACKS[$editorPrefs.fontFamily]}; font-size: {$editorPrefs.fontSize}px; tab-size: {$editorPrefs.tabSize};"
    aria-hidden="true"
  >
    <div
      class={['preview-inner', { 'with-gutter': $editorPrefs.lineNumbers }]}
      spellcheck={$editorPrefs.spellcheck}
    >
      {#if $editorPrefs.lineNumbers}<span class="preview-ln">1</span>{/if}
      <div class="preview-heading">Sample note</div>
      {#if $editorPrefs.lineNumbers}<span class="preview-ln">2</span>{/if}
      <p class="preview-text">The quick brown fox jumps over the lazy dog.</p>
      {#if $editorPrefs.lineNumbers}<span class="preview-ln">3</span>{/if}
      <pre class="preview-code">for fox in forest:</pre>
      {#if $editorPrefs.lineNumbers}<span class="preview-ln">4</span>{/if}
      <pre class="preview-code">&#9;jump() — indented by one tab</pre>
      {#if $editorPrefs.lineNumbers}<span class="preview-ln">5</span>{/if}
      <div class="preview-task"><span class="preview-checkbox"></span>Task item</div>
    </div>
  </div>
</div>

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

  .row-hint {
    font-size: 10px;
    color: var(--text-muted);
    line-height: 1.4;
    padding: 0 0 4px;
  }

  .toggle {
    background: none;
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 3px 8px;
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    cursor: pointer;
    display: flex;
    align-items: center;
    gap: 4px;
    white-space: nowrap;
    transition: border-color var(--t-fast);
  }
  .toggle:hover:not(:disabled) {
    border-color: var(--text-muted);
  }
  .toggle:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
  .toggle .active {
    color: var(--text-primary);
  }
  .toggle .sep {
    color: var(--border);
  }

  .setting-input {
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 4px 8px;
    font-size: 11px;
    color: var(--text-primary);
    outline: none;
    transition: border-color var(--t-fast);
  }
  .setting-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }
  .inline-select {
    width: auto;
    min-width: 96px;
    text-align: right;
  }
  /* number input shares the select box look */
  input.inline-select {
    text-align: right;
    max-width: 96px;
  }

  /* Live preview — a mini note surface reusing the panel border standard. */
  .editor-preview {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 10px 12px;
    margin: 2px 0 8px;
    color: var(--text-primary);
    line-height: 1.6;
    overflow-x: auto;
  }
  /* Typewriter mode's readable column: centered ~75ch on the panel bg. */
  .editor-preview.typewriter .preview-inner {
    max-width: 75ch;
    margin-inline: auto;
  }
  /* Line-number gutter: one slim muted number per sample line, aligned to
     each line's baseline via a 2-col grid when the pref is on. */
  .preview-inner.with-gutter {
    display: grid;
    grid-template-columns: min-content 1fr;
    column-gap: 10px;
    align-items: baseline;
  }
  .preview-ln {
    font-family: var(--font-mono);
    font-size: 10px;
    color: var(--text-muted);
    text-align: right;
    user-select: none;
  }
  /* Code sample lines keep the chosen editor font/size so `tab-size` is
     the only visible difference when the pref changes. */
  .preview-code {
    margin: 0;
    font: inherit;
  }
  .preview-heading {
    font-size: 1.25em;
    font-weight: 600;
    margin-bottom: 4px;
  }
  .preview-text {
    margin: 0 0 4px;
  }
  .editor-preview.nowrap .preview-inner {
    white-space: nowrap;
  }
  .preview-task {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .preview-checkbox {
    flex: none;
    width: 10px;
    height: 10px;
    border: 1px solid var(--text-muted);
    border-radius: 2px;
  }
</style>
