<script lang="ts">
  // Developer tools for Settings → Developer (#2553): diagnostics bundle
  // export, prefilled GitHub issue report, agent-context copy, dev-mode
  // /debug surfacing and deep links into docs/troubleshooting.md.
  import { t } from 'svelte-i18n';
  import {
    Activity,
    BookOpen,
    Check,
    Copy,
    Download,
    ExternalLink,
    LoaderCircle,
    Terminal,
  } from '$lib/icons';
  import { api } from '$lib/api';
  import { devMode } from '$lib/stores/settings';
  import { showNotification } from '$lib/stores/notifications';
  import { copyToClipboard } from '$lib/utils/clipboard';
  import { openExternal } from '$lib/utils/openExternal';

  const REPO = 'https://github.com/Axel-DaMage/joidy';
  const TROUBLESHOOTING = `${REPO}/blob/development/docs/troubleshooting.md`;

  const DOC_LINKS: { key: string; anchor: string }[] = [
    { key: 'docsStartup', anchor: '#1-problemas-de-inicio' },
    { key: 'docsApi', anchor: '#2-problemas-de-la-api' },
    { key: 'docsWorker', anchor: '#4-problemas-del-worker' },
    { key: 'docsAi', anchor: '#5-problemas-del-ai-service' },
    { key: 'docsDb', anchor: '#6-problemas-de-base-de-datos' },
  ];

  let bundleLoading = $state(false);
  let reportLoading = $state(false);
  let contextLoading = $state(false);
  let contextCopied = $state(false);

  let debugData = $state<Record<string, unknown> | null>(null);
  let debugError = $state('');
  let debugLoading = $state(false);

  function downloadJson(data: unknown, filename: string) {
    const blob = new Blob([JSON.stringify(data, null, 2)], {
      type: 'application/json',
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  }

  async function exportDiagnostics() {
    bundleLoading = true;
    try {
      const bundle = await api.diagnostics.bundle();
      const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
      downloadJson(bundle, `joidy-diagnostics-${stamp}.json`);
      showNotification($t('developer.diagnosticsExported'), 'success');
    } catch (e) {
      showNotification(
        e instanceof Error ? e.message : $t('developer.diagnosticsError'),
        'error'
      );
    } finally {
      bundleLoading = false;
    }
  }

  async function reportIssue() {
    reportLoading = true;
    try {
      const bundle = await api.diagnostics.bundle();
      const joidy = (bundle.joidy ?? {}) as Record<string, unknown>;
      const errors = (bundle.recent_errors ?? []) as { service?: string; message?: string }[];
      const errorLines = errors
        .slice(-5)
        .map((e) => `- [${e.service ?? '?'}] ${String(e.message ?? '').slice(0, 200)}`)
        .join('\n');
      const body = [
        '## Description',
        '',
        '<!-- What happened? What did you expect? -->',
        '',
        '## Environment',
        '',
        `- Joidy version: ${joidy.version ?? 'unknown'}`,
        `- App env: ${joidy.app_env ?? 'unknown'}`,
        `- Python: ${bundle.python_version ?? 'unknown'}`,
        '',
        '## Recent errors (auto-redacted)',
        '',
        errorLines || '- none captured',
        '',
        '_Attach the diagnostics bundle (Settings → Developer → Download diagnostics) if relevant._',
      ].join('\n');
      const url = `${REPO}/issues/new?title=${encodeURIComponent('Bug: ')}&body=${encodeURIComponent(body)}`;
      await openExternal(url);
    } catch {
      await openExternal(`${REPO}/issues/new`);
    } finally {
      reportLoading = false;
    }
  }

  async function copyAgentContext() {
    contextLoading = true;
    try {
      const ctx = await api.diagnostics.agentContext();
      const ok = await copyToClipboard(JSON.stringify(ctx, null, 2));
      if (ok) {
        contextCopied = true;
        setTimeout(() => (contextCopied = false), 2000);
        showNotification($t('developer.copied'), 'success');
      } else {
        showNotification($t('developer.copyFailed'), 'error');
      }
    } catch (e) {
      showNotification(
        e instanceof Error ? e.message : $t('developer.contextError'),
        'error'
      );
    } finally {
      contextLoading = false;
    }
  }

  async function loadDebug() {
    debugLoading = true;
    debugError = '';
    try {
      debugData = await api.diagnostics.debug();
    } catch (e) {
      debugData = null;
      debugError = e instanceof Error ? e.message : $t('developer.debugError');
    } finally {
      debugLoading = false;
    }
  }

  // /debug is dev-only server-side too (404 in production) — load lazily and
  // only while dev mode is on.
  $effect(() => {
    if ($devMode && debugData === null && !debugLoading && !debugError) {
      loadDebug();
    }
  });
</script>

<div class="dev-tools">
  <!-- Diagnostics -->
  <div class="row">
    <div class="row-label">
      <Download size={13} />
      <span>{$t('developer.diagnostics')}</span>
    </div>
    <div class="btn-group">
      <button class="toggle" onclick={exportDiagnostics} disabled={bundleLoading}>
        {#if bundleLoading}<LoaderCircle size={12} />{/if}
        {$t('developer.exportDiagnostics')}
      </button>
      <button class="toggle" onclick={reportIssue} disabled={reportLoading}>
        {#if reportLoading}<LoaderCircle size={12} />{:else}<ExternalLink size={12} />{/if}
        {$t('developer.reportIssue')}
      </button>
    </div>
  </div>
  <p class="hint">{$t('developer.diagnosticsHint')}</p>

  <!-- Agent context -->
  <div class="row">
    <div class="row-label">
      <Terminal size={13} />
      <span>{$t('developer.agentContext')}</span>
    </div>
    <button class="toggle" onclick={copyAgentContext} disabled={contextLoading}>
      {#if contextLoading}
        <LoaderCircle size={12} />
      {:else if contextCopied}
        <Check size={12} />
      {:else}
        <Copy size={12} />
      {/if}
      {$t('developer.copyAgentContext')}
    </button>
  </div>
  <p class="hint">{$t('developer.agentContextHint')}</p>

  <!-- Dev-mode /debug surfacing -->
  {#if $devMode}
    <div class="row">
      <div class="row-label">
        <Activity size={13} />
        <span>{$t('developer.debugInfo')}</span>
      </div>
      <button class="toggle" onclick={loadDebug} disabled={debugLoading}>
        {#if debugLoading}<LoaderCircle size={12} />{/if}
        {$t('developer.refresh')}
      </button>
    </div>
    {#if debugError}
      <p class="hint" style="color: var(--error);">{debugError}</p>
    {:else if debugData}
      <pre class="debug-payload">{JSON.stringify(debugData, null, 2)}</pre>
    {/if}
  {/if}

  <!-- Docs deep links -->
  <div class="row">
    <div class="row-label">
      <BookOpen size={13} />
      <span>{$t('developer.docs')}</span>
    </div>
  </div>
  <div class="doc-links">
    {#each DOC_LINKS as link (link.key)}
      <button
        class="doc-link"
        onclick={() => openExternal(`${TROUBLESHOOTING}${link.anchor}`)}
      >
        <ExternalLink size={10} />
        {$t(`developer.${link.key}`)}
      </button>
    {/each}
  </div>
</div>

<style>
  .dev-tools {
    margin-top: 4px;
  }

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

  .btn-group {
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
    justify-content: flex-end;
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
  .toggle:hover:not(:disabled) {
    border-color: var(--text-muted);
    color: var(--text-primary);
  }
  .toggle:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .debug-payload {
    max-height: 180px;
    overflow: auto;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    padding: 8px;
    font-family: var(--font-mono);
    font-size: 10.5px;
    line-height: 1.5;
    color: var(--text-secondary);
    margin: 4px 0 0;
    white-space: pre-wrap;
    word-break: break-word;
  }

  .doc-links {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 4px;
  }

  .doc-link {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    background: none;
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 3px 8px;
    font-size: 10.5px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    cursor: pointer;
    transition: border-color var(--t-fast);
  }
  .doc-link:hover {
    border-color: var(--text-muted);
    color: var(--text-primary);
  }
</style>
