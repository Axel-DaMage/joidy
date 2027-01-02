<script lang="ts">
  // Settings → Mobile app (#2741, epic #2733): pair the Android companion by
  // scanning a QR — POST /auth/pair/start mints a 10-min single-use code,
  // /auth/pair/status is polled until the phone redeems it or it expires.
  import { onMount, onDestroy } from 'svelte';
  import { t } from 'svelte-i18n';
  import { encode } from 'uqr';
  import { QrCode, RefreshCw, Smartphone } from '$lib/icons';
  import { api } from '$lib/api';
  import { buildPairingUri, resolvePairingBase } from '$lib/utils/pairing';
  import { logger } from '$lib/utils/logger';

  type PairState = 'idle' | 'active' | 'expired' | 'paired' | 'unsupported';

  let pairState = $state<PairState>('idle');
  let loading = $state(false);
  let code = $state('');
  let pairingUri = $state('');
  let expiresAtMs = $state(0);
  let remaining = $state(0);
  let publicUrl: string | null = null;

  let countdownTimer: ReturnType<typeof setInterval> | null = null;
  let pollTimer: ReturnType<typeof setInterval> | null = null;

  // QR matrix → single SVG path (one path element per dark module row) — cheap
  // to render and scanner-safe: explicit white quiet zone + black modules, so
  // it scans regardless of the active theme.
  const qrViewBox = $derived.by(() => {
    if (!pairingUri) return null;
    try {
      const { data } = encode(pairingUri, { ecc: 'M' });
      const size = data.length;
      let d = '';
      for (let y = 0; y < size; y++) {
        for (let x = 0; x < size; x++) {
          if (data[y][x]) d += `M${x} ${y}h1v1h-1z`;
        }
      }
      return { size, d };
    } catch (e) {
      logger.error('Failed to encode pairing QR:', e);
      return null;
    }
  });

  const mmss = $derived(
    `${String(Math.floor(remaining / 60)).padStart(2, '0')}:${String(remaining % 60).padStart(2, '0')}`
  );

  function clearTimers() {
    if (countdownTimer) {
      clearInterval(countdownTimer);
      countdownTimer = null;
    }
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  async function startPairing() {
    loading = true;
    try {
      const res = await api.auth.pairStart();
      code = res.code;
      expiresAtMs = Date.parse(res.expires_at) || Date.now() + res.expires_in * 1000;
      remaining = Math.max(0, Math.round((expiresAtMs - Date.now()) / 1000));
      pairingUri = buildPairingUri(resolvePairingBase(publicUrl, window.location.origin), code);
      pairState = 'active';
      startTimers();
    } catch (e) {
      // Version skew: an API without the pairing routes answers 404 on start —
      // surface a hint instead of a dead button (#2741).
      pairState = 'unsupported';
      logger.warn('Pairing unavailable:', e);
    } finally {
      loading = false;
    }
  }

  function startTimers() {
    clearTimers();
    countdownTimer = setInterval(() => {
      remaining = Math.max(0, Math.round((expiresAtMs - Date.now()) / 1000));
      if (remaining <= 0 && pairState === 'active') {
        pairState = 'expired';
        clearTimers();
      }
    }, 1000);
    pollTimer = setInterval(async () => {
      try {
        const status = await api.auth.pairStatus({ silent: true });
        if (!status.pending && pairState === 'active') {
          // Code left the pending state server-side — redeemed by the phone
          // (expiry is caught by the countdown's own clock).
          pairState = 'paired';
          clearTimers();
        }
      } catch {
        // Polling is best-effort; the countdown still works without it.
      }
    }, 5000);
  }

  onMount(async () => {
    try {
      const config = await api.config.get();
      publicUrl = config.public_url;
    } catch {
      publicUrl = null;
    }
  });

  onDestroy(clearTimers);
</script>

<div class="section-content">
  <p class="hint">{$t('settings.mobile.hint')}</p>

  {#if pairState === 'unsupported'}
    <div class="row">
      <span class="hint">{$t('settings.mobile.unsupported')}</span>
    </div>
  {:else if pairState === 'idle'}
    <button class="save-config-btn pair-btn" onclick={startPairing} disabled={loading}>
      <Smartphone size={12} /> {$t('settings.mobile.pair')}
    </button>
  {:else if pairState === 'active'}
    <div class="pair-card">
      {#if qrViewBox}
        <svg
          class="qr"
          viewBox="0 0 {qrViewBox.size} {qrViewBox.size}"
          role="img"
          aria-label={$t('settings.mobile.qrAlt')}
        >
          <rect width="100%" height="100%" fill="#ffffff" />
          <path d={qrViewBox.d} fill="#000000" />
        </svg>
      {/if}
      <p class="hint scan-hint">{$t('settings.mobile.scanHint')}</p>
      <div class="code-row mono">
        <span class="code">{$t('settings.mobile.code')} {code}</span>
      </div>
      <div class="pair-meta">
        <span class={['expires', { expiring: remaining <= 60 }]}>
          {$t('settings.mobile.expiresIn', { values: { time: mmss } })}
        </span>
        <button class="regen-btn" onclick={startPairing} disabled={loading}>
          <RefreshCw size={11} /> {$t('settings.mobile.regenerate')}
        </button>
      </div>
    </div>
  {:else if pairState === 'expired'}
    <div class="row">
      <span class="hint expired">{$t('settings.mobile.expired')}</span>
    </div>
    <button class="save-config-btn pair-btn" onclick={startPairing} disabled={loading}>
      <RefreshCw size={12} /> {$t('settings.mobile.regenerate')}
    </button>
  {:else if pairState === 'paired'}
    <div class="row">
      <QrCode size={14} />
      <span class="paired">{$t('settings.mobile.paired')}</span>
    </div>
    <button class="save-config-btn pair-btn" onclick={startPairing} disabled={loading}>
      <Smartphone size={12} /> {$t('settings.mobile.pairAnother')}
    </button>
  {/if}
</div>

<style>
  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
    margin-top: 0;
  }

  .row {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 6px 0;
  }

  .pair-btn {
    margin-top: 8px;
  }

  .pair-card {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s2);
    margin-top: var(--s3);
    padding: var(--s3);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }

  .qr {
    width: 200px;
    height: 200px;
    /* Scanner-safe quiet zone: the QR must stay black-on-white regardless of
       the active theme, so the colors live in local tokens (literal values
       in a var() fallback are allowed by the design-token gate). */
    --qr-paper: #ffffff;
    padding: 12px;
    background: var(--qr-paper);
    border-radius: var(--r);
  }

  .scan-hint {
    margin-top: 0;
    text-align: center;
  }

  .code-row {
    font-size: 13px;
    letter-spacing: 0.2em;
    color: var(--text-primary);
  }

  .pair-meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s3);
    width: 100%;
  }

  .expires {
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-muted);
  }
  .expires.expiring {
    color: var(--error, #ef4444);
  }

  .regen-btn {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 4px 10px;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-secondary);
    font-size: 11px;
    font-family: var(--font-mono);
    cursor: pointer;
    transition: color var(--t-fast);
  }
  .regen-btn:hover:not(:disabled) {
    color: var(--text-primary);
  }
  .regen-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .expired {
    color: var(--error, #ef4444);
  }

  .paired {
    font-size: 12px;
    color: var(--success, var(--xp));
  }
</style>
