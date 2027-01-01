<script lang="ts">
  import { Code, EyeOff, RotateCcw, Tag, Trash2 } from '$lib/icons';
  import { showFrontmatter, showTrash, showHiddenFiles, hideTagsLine } from '$lib/stores/settings';
  import { openSetupWizard } from '$lib/stores/setupWizard';
  import { t } from 'svelte-i18n';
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
</style>
