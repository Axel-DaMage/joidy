<script lang="ts">
  import { t } from 'svelte-i18n';
  import DynamicIcon from './DynamicIcon.svelte';

  interface Props {
    /** Hex color value (#rrggbb); bindable so parents own the state. */
    value: string;
    /** Icon name shown in the live preview chip. */
    icon?: string;
    /** Accessible label for the swatch (defaults to the color field label). */
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    colorLabel?: string;
    /** Fires on `change` (picker closed / hex field committed) — for callers
     * that persist immediately instead of on Save. */
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onCommit?: (value: string) => void;
  }

  let {
    value = $bindable(''),
    icon = 'Folder',
    colorLabel = '',
    onCommit,
  }: Props = $props();

  const validHex = $derived(/^#[0-9a-fA-F]{6}$/.test(value.trim()) ? value.trim() : null);
</script>

<div class="icon-color-field">
  <label
    class="color-swatch"
    style:background-color={validHex ?? 'var(--border)'}
    title={colorLabel || $t('notesPage.color')}
  >
    <input
      type="color"
      class="swatch-input"
      bind:value={value}
      aria-label={colorLabel || $t('notesPage.color')}
      onchange={(e) => onCommit?.(e.currentTarget.value)}
    />
  </label>
  <input
    type="text"
    class="hex-input mono"
    maxlength="7"
    bind:value={value}
    placeholder="#RRGGBB"
    spellcheck="false"
    aria-label={$t('noteEditor.iconColorHex')}
    onchange={(e) => onCommit?.(e.currentTarget.value)}
  />
  <span class="icon-preview" aria-hidden="true">
    <DynamicIcon name={icon} size={16} color={validHex ?? undefined} />
  </span>
</div>

<style>
  .icon-color-field {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
  }

  .color-swatch {
    position: relative;
    flex-shrink: 0;
    width: 34px;
    height: 34px;
    border-radius: var(--r);
    border: 1px solid var(--border);
    cursor: pointer;
    overflow: hidden;
    transition: border-color var(--t-fast, 0.15s);
  }

  .color-swatch:hover {
    border-color: var(--text-muted);
  }

  /* The native picker stays in the DOM (keyboard/screen-reader accessible)
     but is visually hidden behind the swatch. */
  .swatch-input {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    opacity: 0;
    cursor: pointer;
    padding: 0;
    border: none;
  }

  .hex-input {
    width: 110px;
    padding: 7px 10px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--bg);
    color: var(--text-primary);
    font-size: 12px;
    text-align: center;
    text-transform: uppercase;
    box-sizing: border-box;
  }

  .hex-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
    border-color: transparent;
  }

  .icon-preview {
    margin-left: auto;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 34px;
    height: 34px;
    border: 1px solid var(--border-light);
    border-radius: var(--r);
    background: var(--bg);
    color: var(--text-secondary);
    flex-shrink: 0;
  }
</style>
