<script lang="ts">
  import { Code, EyeOff, Globe, RotateCcw, Tag, Trash2 } from '$lib/icons';
  import { showFrontmatter, showTrash, showHiddenFiles, hideTagsLine } from '$lib/stores/settings';
  import { openSetupWizard } from '$lib/stores/setupWizard';
  import { t } from 'svelte-i18n';
  import type { SystemConfig } from '$lib/utils/settingsTypes';

  interface Props {
    systemConfig: SystemConfig;
  }

  const { systemConfig = $bindable() }: Props = $props();
</script>

<!-- Avanzado — el marco (título/descripción/borde) lo aporta SettingsSection (#1671). -->
<div class="section-content">
  <div class="row">
    <div class="row-label">
      <RotateCcw size={13} />
      <span>{$t('settings.onboarding.title')}</span>
    </div>
    <button class="toggle" onclick={() => openSetupWizard()}>
      {$t('settings.onboarding.rerun')}
    </button>
  </div>
  <p class="hint">{$t('settings.onboarding.hint')}</p>

  <div class="row">
    <div class="row-label">
      <Code size={13} />
      <span>{$t('settings.view.metadata')}</span>
    </div>
    <button class="toggle" onclick={() => showFrontmatter.toggle()}>
      <span class={{ active: !$showFrontmatter }}>{$t('settings.view.hidden')}</span>
      <span class="sep">/</span>
      <span class={{ active: $showFrontmatter }}>{$t('settings.view.visible')}</span>
    </button>
  </div>

  <div class="row">
    <div class="row-label">
      <EyeOff size={13} />
      <span>{$t('settings.view.hiddenFolders')}</span>
    </div>
    <button class="toggle" onclick={() => showHiddenFiles.toggle()}>
      <span class={{ active: !$showHiddenFiles }}>{$t('settings.view.hidden')}</span>
      <span class="sep">/</span>
      <span class={{ active: $showHiddenFiles }}>{$t('settings.view.visible')}</span>
    </button>
  </div>

  <div class="row">
    <div class="row-label">
      <Trash2 size={13} />
      <span>{$t('settings.view.trash')}</span>
    </div>
    <button class="toggle" onclick={() => showTrash.toggle()}>
      <span class={{ active: !$showTrash }}>{$t('settings.view.hidden')}</span>
      <span class="sep">/</span>
      <span class={{ active: $showTrash }}>{$t('settings.view.visible')}</span>
    </button>
  </div>

  <div class="row">
    <div class="row-label">
      <Tag size={13} />
      <span>{$t('settings.view.tagsLine')}</span>
    </div>
    <button class="toggle" onclick={() => hideTagsLine.toggle()}>
      <span class={{ active: $hideTagsLine }}>{$t('settings.view.hiddenFem')}</span>
      <span class="sep">/</span>
      <span class={{ active: !$hideTagsLine }}>{$t('settings.view.visible')}</span>
    </button>
  </div>

  <div class="row column">
    <div class="row-label">
      <Globe size={13} />
      <span id="sa-public-url-label">{$t('settings.publicUrl.title')}</span>
    </div>
    <div class="input-wrapper">
      <input
        type="text"
        class="setting-input mono"
        placeholder={$t('settings.publicUrl.placeholder')}
        aria-labelledby="sa-public-url-label"
        autocomplete="off"
        bind:value={systemConfig.public_url}
      />
    </div>
    <p class="hint">{$t('settings.publicUrl.hint')}</p>
  </div>
</div>

<style>
  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 6px 0;
  }
  .row.column {
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
  }

  .row-label {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 12px;
    color: var(--text-secondary);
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
  .toggle:hover {
    border-color: var(--text-muted);
  }
  .toggle .active {
    color: var(--text-primary);
  }
  .toggle .sep {
    color: var(--border);
  }

  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
    margin-top: 4px;
  }

  .input-wrapper {
    display: flex;
    align-items: center;
    gap: 2px;
    padding: 0 10px;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }
  .input-wrapper:focus-within {
    border-color: var(--text-muted);
  }

  .setting-input {
    border: none;
    background: transparent;
    flex: 1;
    padding: 6px 10px 6px 2px;
    font-size: 11px;
    color: var(--text-primary);
    outline: none;
    width: 100%;
  }
  .setting-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }
</style>
