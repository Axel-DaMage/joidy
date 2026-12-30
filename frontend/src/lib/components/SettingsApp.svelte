<script lang="ts">
  import { t } from 'svelte-i18n';
  import { CircleCheckBig, Download } from '$lib/icons';
  import { deferredPrompt, isAppInstalled, showInstallBanner } from '$lib/stores/pwa';
</script>

<!-- Aplicación (PWA) — el marco (título/descripción/borde) lo aporta SettingsSection (#1671). -->
{#if $isAppInstalled}
  <div class="section-content">
    <div class="row installed-row">
      <CircleCheckBig size={14} />
      <span>{$t('settings.app.installed')}</span>
    </div>
  </div>
{:else if $deferredPrompt}
  <div class="section-content">
    <div class="row" style="flex-direction: column; align-items: stretch; gap: 8px;">
      <p class="hint" style="margin-top: 0;">
        {$t('settings.app.hint')}
      </p>
      <button
        class="save-config-btn"
        style="background: var(--xp);"
        onclick={async () => {
          $deferredPrompt.prompt();
          const { outcome } = await $deferredPrompt.userChoice;
          if (outcome === 'accepted') {
            showInstallBanner.set(false);
          }
          deferredPrompt.set(null);
        }}
      >
        <Download size={12} /> {$t('settings.app.install')}
      </button>
    </div>
  </div>
{/if}

<style>
  /* Restaurada: se perdió en el split #1067; el markup usaba la clase
     inválida ":global(hint)" que nunca matcheaba. */
  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
    margin-top: 8px;
  }

  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 6px 0;
  }

  .installed-row {
    justify-content: flex-start;
    gap: 8px;
    font-size: 12px;
    color: var(--text-secondary);
  }
  .installed-row :global(svg) {
    color: var(--success, var(--xp));
    flex-shrink: 0;
  }

  .save-config-btn {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    width: 100%;
    padding: 10px 16px;
    background: var(--accent, var(--xp));
    border: none;
    border-radius: var(--r);
    color: var(--xp-contrast-text, var(--bg));
    font-size: 12px;
    font-family: var(--font-mono);
    cursor: pointer;
    transition: opacity var(--t-fast);
  }
  .save-config-btn:hover:not(:disabled) {
    opacity: 0.9;
  }
  .save-config-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
</style>
