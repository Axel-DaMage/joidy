<script lang="ts">
  import { t } from 'svelte-i18n';
  import { splitInlineCode } from '$lib/utils/inlineCode';
  import { devMode } from '$lib/stores/settings';
  import type { SystemConfig } from '$lib/utils/settingsTypes';

  interface Props {
    systemConfig: SystemConfig;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    isConfigured: (key: string) => boolean;
  }

  const { systemConfig = $bindable(), isConfigured }: Props = $props();
</script>

{#if $devMode}
  <!-- IA — el marco (título/descripción/borde) lo aporta SettingsSection (#1671). -->
  <div class="section-content">
    <div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
      <div class="row-label">
        <span id="sai-gemini-label">Gemini API Key</span>
        {#if isConfigured('gemini_api_key')}<span class="configured-badge">✓</span>{/if}
      </div>
      <input
        type="password"
        class="setting-input mono"
        placeholder="AIzaSy..."
        aria-labelledby="sai-gemini-label"
        autocomplete="off"
        bind:value={systemConfig.gemini_api_key}
      />
    </div>
    <p class="hint">{$t('settings.ai.geminiHint')}</p>

    <div
      class="row"
      style="flex-direction: column; align-items: stretch; gap: 8px; margin-top: 12px; border-top: 1px solid var(--border-light); padding-top: 10px;"
    >
      <div class="row-label">
        <span id="sai-openai-label">{$t('settings.ai.openaiKey')}</span>
        {#if isConfigured('openai_api_key')}<span class="configured-badge">✓</span>{/if}
      </div>
      <input
        type="password"
        class="setting-input mono"
        placeholder="sk_live_..."
        aria-labelledby="sai-openai-label"
        autocomplete="off"
        bind:value={systemConfig.openai_api_key}
      />
      <div class="row-label">
        <span id="sai-baseurl-label">Base URL</span>
        {#if isConfigured('openai_base_url')}<span class="configured-badge">✓</span>{/if}
      </div>
      <input
        type="text"
        class="setting-input mono"
        placeholder="https://api.stdcmpt.com/v1"
        aria-labelledby="sai-baseurl-label"
        autocomplete="off"
        bind:value={systemConfig.openai_base_url}
      />
      <div class="row-label">
        <span id="sai-llm-label">{$t('settings.ai.llmModel')}</span>
      </div>
      <input
        type="text"
        class="setting-input mono"
        placeholder="openai:standardcompute"
        aria-labelledby="sai-llm-label"
        autocomplete="off"
        bind:value={systemConfig.llm_model}
      />
      <div class="row-label">
        <span id="sai-embed-label">{$t('settings.ai.embeddingsModel')}</span>
      </div>
      <input
        type="text"
        class="setting-input mono"
        placeholder="ollama:nomic-embed-text"
        aria-labelledby="sai-embed-label"
        autocomplete="off"
        bind:value={systemConfig.embedding_model}
      />
      <p class="hint" style="margin-bottom: 0;">
        {#each splitInlineCode($t('settings.ai.openaiHint')) as part, i (i)}{#if part.code}<span class="mono">{part.text}</span>{:else}{part.text}{/if}{/each}
      </p>
    </div>
  </div>
{/if}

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

  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
    margin-top: 8px;
  }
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

  .configured-badge {
    font-size: 10px;
    color: var(--success);
    margin-left: 4px;
  }
</style>
