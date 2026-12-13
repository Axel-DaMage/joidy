<script lang="ts">
  import { Wrench, RotateCcw } from '$lib/icons';
  import { devMode } from '$lib/stores/settings';
  import { onboarding } from '$lib/stores/onboarding';
</script>

<!-- Desarrollador — el marco (título/descripción/borde) lo aporta SettingsSection (#1671). -->
<div class="section-content">
  <div class="row">
    <div class="row-label"><span>Repositorio</span></div>
    <a
      href="https://github.com/Axel-DaMage/joidy"
      target="_blank"
      rel="noopener noreferrer"
      class="mono"
      style="font-size:11px; color: var(--text-secondary);">github.com/Axel-DaMage/joidy</a
    >
  </div>

  <div class="row">
    <div class="row-label">
      <Wrench size={13} />
      <span>Modo Desarrollo</span>
    </div>
    <button class="toggle" onclick={() => devMode.toggle()}>
      <span class:active={!$devMode}>off</span>
      <span class="sep">/</span>
      <span class:active={$devMode}>on</span>
    </button>
  </div>
  <p class="hint">Activa para mostrar contenido avanzado e integraciones experimentales.</p>

  <div class="row">
    <div class="row-label">
      <RotateCcw size={13} />
      <span>Tour de bienvenida</span>
    </div>
    <button class="toggle" onclick={() => onboarding.startTour()}>Reiniciar</button>
  </div>
  <p class="hint">Vuelve a lanzar el tour de onboarding (spotlight + tarjetas) desde el paso 1.</p>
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

  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
    margin-top: 8px;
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
</style>
