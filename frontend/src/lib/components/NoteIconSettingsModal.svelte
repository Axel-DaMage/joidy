<script lang="ts">
  import { t } from 'svelte-i18n';
  import LazyIconPicker from './LazyIconPicker.svelte';
  import IconColorField from './IconColorField.svelte';
  import ModalDialog from './ModalDialog.svelte';

  interface Props {
    open: boolean;
    customColor: string;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    updateFrontmatter: (key: string, value: string) => void;
    /** Batch variant so multi-key updates trigger a single save (#1307). */
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    updateFrontmatterMany?: (entries: [string, string][]) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    pickIcon: (icon: string) => void;
  }

  /* eslint-disable prefer-const -- destructure includes $bindable props rebound inside this component; must stay let */
  let {
    open = $bindable(),
    customColor = $bindable(),
    updateFrontmatter,
    updateFrontmatterMany,
    pickIcon,
  }: Props = $props();
  /* eslint-enable prefer-const */

  function resetIcon() {
    const entries: [string, string][] = [
      ['iconColor', ''],
      ['icon', ''],
      ['iconPack', ''],
    ];
    if (updateFrontmatterMany) {
      updateFrontmatterMany(entries);
    } else {
      for (const [key, value] of entries) updateFrontmatter(key, value);
    }
    customColor = '#ffffff';
    open = false;
  }
</script>

<!-- Icon customize modal -->
<ModalDialog
  {open}
  title={$t('noteEditor.customizeIcon')}
  size="lg"
  bodyClass="customize-body"
  onClose={() => (open = false)}
>
  <div class="field">
    <span class="field-label" id="nism-color-label">{$t('notesPage.color')}</span>
    <IconColorField
      bind:value={customColor}
      colorLabel={$t('notesPage.color')}
      onCommit={(v) => updateFrontmatter('iconColor', v)}
    />
  </div>

  <div class="field icon-field">
    <LazyIconPicker
      color={customColor}
      onSelect={(ic) => {
        pickIcon(ic);
        open = false;
      }}
    />
  </div>

  {#snippet footer()}
    <button class="btn btn-ghost" type="button" onclick={resetIcon}
      >{$t('noteEditor.resetIcon')}</button
    >
    <button class="btn btn-primary" type="button" onclick={() => (open = false)}
      >{$t('common.close')}</button
    >
  {/snippet}
</ModalDialog>

<style>
  .field {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .field-label {
    font-size: 10px;
    font-weight: 600;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }
</style>
