<script lang="ts">
  // Per-service log viewer for Settings → Developer (#2553).
  // Poll-on-open v1: fetches on mount, on filter change and on manual
  // refresh — no live tail.
  import { t } from 'svelte-i18n';
  import { onMount } from 'svelte';
  import { LoaderCircle, RefreshCw, Search } from '$lib/icons';
  import { api } from '$lib/api';

  interface LogEntry {
    raw: string;
    level: string | null;
    ts: string | null;
    logger?: string;
    message: string;
  }
  interface ServiceInfo {
    service: string;
    file: string;
    available: boolean;
    size_bytes: number | null;
    modified: string | null;
  }

  const SERVICES = ['api', 'worker', 'ai-service'] as const;
  const LEVELS = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'] as const;

  let serviceInfos = $state<ServiceInfo[]>([]);
  let service = $state<string>('api');
  let level = $state<string>('');
  let search = $state('');
  let entries = $state<LogEntry[]>([]);
  let matched = $state(0);
  let truncated = $state(false);
  let loading = $state(false);
  let error = $state('');
  let fileMissing = $state(false);
  let logEl: HTMLElement | undefined = $state(undefined);
  let searchTimer: ReturnType<typeof setTimeout> | undefined;
  // Monotonic request id: responses from superseded loads are discarded so a
  // slower earlier fetch can't overwrite newer results (#2684).
  let loadSeq = 0;

  onMount(() => {
    loadServices();
    loadLogs();
    return () => clearTimeout(searchTimer);
  });

  async function loadServices() {
    try {
      const data = await api.diagnostics.logServices();
      serviceInfos = data.services;
    } catch {
      serviceInfos = [];
    }
  }

  async function loadLogs() {
    const reqId = ++loadSeq;
    loading = true;
    error = '';
    fileMissing = false;
    try {
      const data = await api.diagnostics.logs(service, {
        lines: 200,
        level: level || undefined,
        search: search.trim() || undefined,
      });
      if (reqId !== loadSeq) return;
      entries = data.lines;
      matched = data.matched;
      truncated = data.truncated;
      scrollToBottom();
    } catch (e) {
      if (reqId !== loadSeq) return;
      entries = [];
      matched = 0;
      const status = (e as { status?: number }).status;
      if (status === 404) {
        fileMissing = true;
      } else {
        error = e instanceof Error ? e.message : $t('developer.logsError');
      }
    } finally {
      if (reqId === loadSeq) loading = false;
    }
  }

  function scrollToBottom() {
    requestAnimationFrame(() => {
      if (logEl) logEl.scrollTop = logEl.scrollHeight;
    });
  }

  function onSearchInput() {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(loadLogs, 400);
  }

  function isAvailable(name: string): boolean {
    const info = serviceInfos.find((s) => s.service === name);
    return info ? info.available : true;
  }

  function formatTs(ts: string | null): string {
    if (!ts) return '';
    // ISO-8601 → HH:MM:SS for compact display.
    const match = ts.match(/T(\d{2}:\d{2}:\d{2})/);
    return match ? match[1] : ts;
  }
</script>

<div class="log-viewer">
  <div class="log-toolbar">
    <div class="log-tabs" role="tablist">
      {#each SERVICES as svc (svc)}
        <button
          role="tab"
          class={['log-tab', { active: service === svc }]}
          onclick={() => {
            service = svc;
            loadLogs();
          }}
        >
          {svc}
          {#if !isAvailable(svc)}<span class="dot-missing"></span>{/if}
        </button>
      {/each}
    </div>
    <select
      class="log-select"
      bind:value={level}
      onchange={loadLogs}
      aria-label={$t('developer.level')}
    >
      <option value="">{$t('developer.allLevels')}</option>
      {#each LEVELS as lvl (lvl)}
        <option value={lvl}>{lvl}</option>
      {/each}
    </select>
    <button
      class="log-icon-btn"
      onclick={loadLogs}
      disabled={loading}
      title={$t('developer.refresh')}
      aria-label={$t('developer.refresh')}
    >
      {#if loading}<LoaderCircle size={13} />{:else}<RefreshCw size={13} />{/if}
    </button>
  </div>

  <div class="log-search">
    <Search size={12} />
    <input
      type="text"
      bind:value={search}
      oninput={onSearchInput}
      placeholder={$t('developer.searchLogs')}
      aria-label={$t('developer.searchLogs')}
    />
  </div>

  {#if fileMissing}
    <p class="hint">{$t('developer.noLogs')}</p>
  {:else if error}
    <p class="hint" style="color: var(--error);">{error}</p>
  {:else if entries.length === 0 && !loading}
    <p class="hint">{$t('developer.logsEmpty')}</p>
  {:else}
    <div class="log-body" bind:this={logEl}>
      {#each entries as entry, i (i)}
        <div class={['log-line', `lv-${(entry.level || 'info').toLowerCase()}`]}>
          {#if entry.ts}<span class="log-ts">{formatTs(entry.ts)}</span>{/if}
          {#if entry.level}<span class="log-level">{entry.level}</span>{/if}
          <span class="log-msg">{entry.message}</span>
        </div>
      {/each}
    </div>
    <p class="log-meta">
      {$t('developer.showingLines', {
        values: { shown: entries.length, matched },
      })}
      {#if truncated}<span class="log-trunc">{$t('developer.logTruncated')}</span>{/if}
    </p>
  {/if}
</div>

<style>
  .log-viewer {
    margin-top: 6px;
  }

  .log-toolbar {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-bottom: 6px;
  }

  .log-tabs {
    display: flex;
    gap: 2px;
    flex: 1;
  }

  .log-tab {
    background: none;
    border: 1px solid transparent;
    border-radius: var(--r);
    padding: 3px 8px;
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    cursor: pointer;
    display: flex;
    align-items: center;
    gap: 4px;
    transition: all var(--t-fast);
  }
  .log-tab:hover {
    color: var(--text-primary);
  }
  .log-tab.active {
    border-color: var(--border);
    color: var(--text-primary);
    background: var(--surface);
  }
  .dot-missing {
    width: 5px;
    height: 5px;
    border-radius: 50%;
    background: var(--text-muted);
  }

  .log-select {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-secondary);
    font-size: 11px;
    font-family: var(--font-mono);
    padding: 3px 6px;
    cursor: pointer;
  }

  .log-icon-btn {
    background: none;
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 4px 7px;
    color: var(--text-muted);
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    transition: border-color var(--t-fast);
  }
  .log-icon-btn:hover:not(:disabled) {
    border-color: var(--text-muted);
    color: var(--text-primary);
  }
  .log-icon-btn:disabled {
    opacity: 0.5;
  }

  .log-search {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 0 8px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--text-muted);
    margin-bottom: 6px;
  }
  .log-search input {
    flex: 1;
    background: none;
    border: none;
    outline: none;
    color: var(--text-primary);
    font-size: 11px;
    font-family: var(--font-mono);
    padding: 5px 0;
  }

  .log-body {
    max-height: 220px;
    overflow-y: auto;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    padding: 6px 8px;
    font-family: var(--font-mono);
    font-size: 10.5px;
    line-height: 1.55;
  }

  .log-line {
    display: flex;
    gap: 6px;
    align-items: baseline;
    white-space: pre-wrap;
    word-break: break-word;
  }
  .log-ts {
    color: var(--text-muted);
    flex-shrink: 0;
  }
  .log-level {
    flex-shrink: 0;
    font-size: 9px;
    letter-spacing: 0.04em;
  }
  .log-msg {
    color: var(--text-secondary);
    min-width: 0;
  }
  .lv-debug .log-level {
    color: var(--text-muted);
  }
  .lv-info .log-level {
    color: var(--info, var(--accent));
  }
  .lv-warning .log-level {
    color: var(--warning, #d8a657);
  }
  .lv-error .log-level,
  .lv-critical .log-level {
    color: var(--error);
  }
  .lv-error .log-msg,
  .lv-critical .log-msg {
    color: var(--error);
  }

  .log-meta {
    font-size: 10px;
    color: var(--text-muted);
    margin-top: 4px;
    display: flex;
    gap: 8px;
  }
  .log-trunc {
    color: var(--warning, #d8a657);
  }

  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
    margin-top: 8px;
  }
</style>
