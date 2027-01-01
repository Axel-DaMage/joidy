<script lang="ts">
  // Vault-managed folder picker (#2481): a dropdown of the vault's existing
  // folders (GET /folders/) plus a "new folder" option that swaps the select
  // for a free-text input. The bound `value` stays the raw persisted folder
  // name — '' keeps the backend default.
  import { _ } from 'svelte-i18n';
  import { isValidFolderPath } from '$lib/utils/onboardingPrefs';

  interface Props {
    /** Bound persisted vault-relative folder path. '' = backend default. */
    value: string;
    /** Existing vault folders from GET /folders/. */
    folders?: string[];
    /** id of the labelling element (aria-labelledby). */
    labelId: string;
    /** Effective default name shown when `value` is empty (e.g. "Diario")
     *  — also the input's placeholder in custom mode. */
    placeholder?: string;
  }

  // eslint-disable-next-line prefer-const -- destructure includes $bindable props rebound inside this component; must stay let
  let { value = $bindable(''), folders = [], labelId, placeholder = '' }: Props = $props();

  // Sentinel dropdown entry that swaps the select for the free-text input.
  const CUSTOM = '__joidy_new_folder__';

  // customTouched remembers the user explicitly asked to type a new name so
  // a late-arriving config refresh cannot collapse the input back into the
  // dropdown mid-edit.
  let customMode = $state(false);
  let customTouched = $state(false);

  const trimmed = $derived((value ?? '').trim());
  const showInvalid = $derived(trimmed !== '' && !isValidFolderPath(trimmed));
  // The name the dropdown shows as selected: the persisted value when it is
  // a valid folder path, otherwise the backend default placeholder.
  const effective = $derived(isValidFolderPath(trimmed) ? trimmed : placeholder);
  // Options: the effective selection first, then every existing vault folder
  // (deduped — the managed folder may not exist on disk yet, the backend
  // materializes it lazily on first write).
  const options = $derived(
    [...new Set([...(effective ? [effective] : []), ...folders])].filter(isValidFolderPath)
  );
  const selection = $derived(customMode ? CUSTOM : effective);

  // External value changes re-sync the mode unless the user explicitly chose
  // "new folder" this session: an invalid persisted value (e.g. a hand-edited
  // .env) opens the input so the mistake is visible and fixable. The effect
  // only auto-OPENS — closing on a now-valid value would snap the dropdown
  // back mid-edit on the first valid keystroke; "choose existing" owns that.
  $effect(() => {
    if (customTouched) return;
    if (trimmed !== '' && !isValidFolderPath(trimmed)) customMode = true;
  });

  function onSelectChange(e: Event) {
    const sel = (e.target as HTMLSelectElement).value;
    if (sel === CUSTOM) {
      customMode = true;
      customTouched = true;
      // Seed the input with the effective name for quick edits
      // ("Diario" → "Diario/2025").
      value = effective;
    } else {
      customMode = false;
      customTouched = false;
      value = sel;
    }
  }

  function backToList() {
    customMode = false;
    customTouched = false;
    // Discard invalid free text deliberately — the dropdown re-shows the
    // effective/default selection.
    value = effective;
  }
</script>

{#if customMode}
  <div
    style="display: flex; align-items: center; gap: 2px; padding: 0 10px; background: var(--elevated); border: 1px solid var(--border); border-radius: var(--r);"
    class="input-wrapper"
  >
    <input
      type="text"
      class="setting-input mono"
      style="border: none; background: transparent; flex: 1; padding-left: 2px;"
      {placeholder}
      aria-labelledby={labelId}
      aria-invalid={showInvalid}
      autocomplete="off"
      bind:value
    />
    <button type="button" class="picker-back" onclick={backToList}>
      {$_('settings.vault.folderPickExisting')}
    </button>
  </div>
  {#if showInvalid}
    <p class="hint picker-error">{$_('settings.vault.folderInvalid')}</p>
  {/if}
{:else}
  <select
    class="setting-input mono picker-select"
    aria-labelledby={labelId}
    value={selection}
    onchange={onSelectChange}
  >
    {#each options as opt (opt)}
      <option value={opt}>{opt}</option>
    {/each}
    <option value={CUSTOM}>{$_('settings.vault.folderNewOption')}</option>
  </select>
{/if}

<style>
  /* Field chrome mirrors SettingsVault's .input-wrapper rows (#2481). */
  .setting-input {
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 6px 10px;
    font-size: 11px;
    color: var(--text-primary);
    outline: none;
    transition: border-color var(--t-fast);
    width: 100%;
  }
  .setting-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }
  .input-wrapper:focus-within {
    border-color: var(--text-muted);
  }
  .picker-select {
    cursor: pointer;
  }
  .picker-back {
    flex-shrink: 0;
    padding: 2px 8px;
    background: none;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-secondary);
    font-size: 10px;
    cursor: pointer;
    white-space: nowrap;
  }
  .picker-back:hover {
    background: var(--hover);
    color: var(--text-primary);
  }
  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
    margin-top: 8px;
  }
  .picker-error {
    color: var(--error, #ef4444);
  }
</style>
