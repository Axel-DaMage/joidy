<script lang="ts">
  import { t } from 'svelte-i18n';
  import { browser } from '$app/env';
  import { Check, X, Wrench, LoaderCircle } from '$lib/icons';
  import { api, type AgentActionView } from '$lib/api';
  import { showNotification } from '$lib/stores/notifications';
  import { logger } from '$lib/utils/logger';
  import { extractPairingPayload, resolvePairingUri } from '$lib/utils/pairing';
  import PairingQrCard from './PairingQrCard.svelte';

  // Confirmation card for a pending agent write action (#2552). The backend
  // never executes a write tool inline — it dry-runs it, stores an
  // AgentAction row and returns the preview; this card is the single user
  // confirmation gate that promotes it to a real write (or rejects it).
  const {
    action,
    onResolved,
  }: {
    action: AgentActionView;
    onResolved?: (_id: number, _status: string) => void;
  } = $props();

  let status = $state('pending');
  let resultSummary = $state<string | null>(null);
  let errorText = $state<string | null>(null);
  let actionResult = $state<Record<string, unknown> | null>(null);
  let busy = $state(false);

  // A batch "approve all" in the parent replaces the action objects in the
  // store — re-sync local state when the prop actually changes.
  $effect(() => {
    status = action.status;
    resultSummary = action.result_summary ?? null;
    errorText = action.error ?? null;
    actionResult = action.result ?? null;
  });

  // Scan-to-pair card (#2742): when the executed write produced a
  // joidy-pair:// payload, render the QR inline — zero context switch.
  const pairing = $derived(
    status === 'executed' ? extractPairingPayload(actionResult ?? action) : null
  );
  const pairingUri = $derived(
    pairing ? resolvePairingUri(pairing, browser ? window.location.origin : '') : null
  );

  const digest = $derived(action.args_digest.slice(0, 8));
  const previewArgs = $derived(
    Object.entries(action.preview?.arguments ?? {}).map(([k, v]) => {
      const raw = typeof v === 'string' ? v : JSON.stringify(v);
      const text = raw.length > 120 ? `${raw.slice(0, 120)}…` : raw;
      return { key: k, text };
    })
  );
  const summary = $derived(
    action.preview?.summary ?? action.tool
  );

  async function confirm() {
    if (busy || status !== 'pending') return;
    busy = true;
    try {
      const res = await api.agentTools.confirm([action.id]);
      const r = res.results.find((x) => x.id === action.id);
      // The batch contract reports `already_resolved`/`error` alongside
      // `executed` — normalize to a card status.
      status =
        r?.status === 'already_resolved'
          ? ((r as { resolved_as?: string }).resolved_as ?? 'executed')
          : r?.status === 'error'
            ? 'failed'
            : (r?.status ?? 'executed');
      actionResult = (r?.result as Record<string, unknown> | undefined) ?? null;
      if (status === 'executed') {
        resultSummary =
          (r?.result as Record<string, unknown> | undefined)?.summary as
            | string
            | undefined ?? $t('chat.agent.actionDone');
      } else {
        errorText = r?.error ?? $t('chat.agent.actionFailed');
      }
      onResolved?.(action.id, status);
    } catch (err) {
      logger.warn('Agent action confirm failed:', err);
      showNotification($t('chat.agent.actionFailed'), 'error');
    } finally {
      busy = false;
    }
  }

  async function reject() {
    if (busy || status !== 'pending') return;
    busy = true;
    try {
      const res = await api.agentTools.reject(action.id);
      status = res.action.status;
      onResolved?.(action.id, status);
    } catch (err) {
      logger.warn('Agent action reject failed:', err);
      showNotification($t('chat.agent.actionFailed'), 'error');
    } finally {
      busy = false;
    }
  }
</script>

<div class="agent-action-card" data-status={status} data-testid="agent-action-card">
  <header class="card-head">
    <Wrench size={14} />
    <span class="tool-name">{action.tool}</span>
    <code class="digest">#{digest}</code>
    <span class="status-pill" data-status={status}>
      {$t(`chat.agent.status.${status}`)}
    </span>
  </header>

  <p class="summary">{summary}</p>

  {#if previewArgs.length}
    <dl class="args">
      {#each previewArgs as arg (arg.key)}
        <div class="arg-row">
          <dt>{arg.key}</dt>
          <dd>{arg.text}</dd>
        </div>
      {/each}
    </dl>
  {/if}

  {#if status === 'pending'}
    <footer class="actions">
      <button
        class="btn approve"
        type="button"
        disabled={busy}
        onclick={confirm}
        aria-label={$t('chat.agent.approve')}
      >
        {#if busy}<span class="spin"><LoaderCircle size={14} /></span>{:else}<Check size={14} />{/if}
        {$t('chat.agent.approve')}
      </button>
      <button
        class="btn reject"
        type="button"
        disabled={busy}
        onclick={reject}
        aria-label={$t('chat.agent.reject')}
      >
        <X size={14} />
        {$t('chat.agent.reject')}
      </button>
    </footer>
  {:else if status === 'executed'}
    <!-- For pairing results the audit summary is raw JSON — the QR card is the outcome. -->
    <p class="outcome ok">{pairing ? $t('chat.agent.actionDone') : (resultSummary ?? $t('chat.agent.actionDone'))}</p>
    {#if pairing && pairingUri}
      <PairingQrCard uri={pairingUri} code={pairing.code} expiresAt={pairing.expiresAt} />
    {/if}
  {:else if status === 'failed'}
    <p class="outcome err">{errorText ?? $t('chat.agent.actionFailed')}</p>
  {/if}
</div>

<style>
  .agent-action-card {
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    padding: 10px 12px;
    margin-top: 8px;
    display: flex;
    flex-direction: column;
    gap: 8px;
    font-size: 12px;
  }

  .card-head {
    display: flex;
    align-items: center;
    gap: 6px;
    color: var(--text-secondary);
  }

  .tool-name {
    font-weight: 600;
    color: var(--text-primary);
  }

  .digest {
    font-size: 10px;
    color: var(--text-muted);
    font-family: var(--font-mono, monospace);
  }

  .status-pill {
    margin-left: auto;
    font-size: 10px;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    padding: 1px 8px;
    border-radius: var(--r);
    border: 1px solid var(--border);
    color: var(--text-muted);
  }

  .status-pill[data-status='executed'] {
    color: var(--success);
    border-color: var(--success);
  }

  .status-pill[data-status='failed'],
  .status-pill[data-status='expired'] {
    color: var(--error);
    border-color: var(--error);
  }

  .summary {
    margin: 0;
    color: var(--text-primary);
    line-height: 1.45;
    word-break: break-word;
  }

  .args {
    margin: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .arg-row {
    display: flex;
    gap: 8px;
  }

  .arg-row dt {
    color: var(--text-muted);
    min-width: 72px;
    font-family: var(--font-mono, monospace);
  }

  .arg-row dd {
    margin: 0;
    color: var(--text-secondary);
    word-break: break-word;
  }

  .actions {
    display: flex;
    gap: 8px;
  }

  .btn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-height: 40px;
    padding: 8px 14px;
    border-radius: var(--r);
    font-size: 12px;
    cursor: pointer;
    border: 1px solid var(--border);
    background: var(--bg);
    color: var(--text-secondary);
  }

  .btn:disabled {
    opacity: 0.6;
    cursor: default;
  }

  .btn.approve {
    background: var(--accent);
    border-color: var(--accent);
    color: var(--surface);
  }

  .btn.reject:hover {
    border-color: var(--error);
    color: var(--error);
  }

  .outcome {
    margin: 0;
    line-height: 1.45;
    word-break: break-word;
  }

  .outcome.ok {
    color: var(--success);
  }

  .outcome.err {
    color: var(--error);
  }

  .spin {
    animation: agent-card-spin 0.9s linear infinite;
  }

  @keyframes agent-card-spin {
    to {
      transform: rotate(360deg);
    }
  }
</style>
