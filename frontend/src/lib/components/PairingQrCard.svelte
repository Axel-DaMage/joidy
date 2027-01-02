<script lang="ts">
  // In-chat scan-to-pair card (#2742, epic #2733): rendered when a confirmed
  // agent action result carries a joidy-pair:// payload. Same uqr → SVG-path
  // approach as the Settings → Mobile app section (#2741) — one QR contract.
  import { onDestroy } from 'svelte';
  import { t } from 'svelte-i18n';
  import { encode } from 'uqr';
  import { Smartphone } from '$lib/icons';
  import { logger } from '$lib/utils/logger';

  const {
    uri,
    code = null,
    expiresAt = null,
  }: {
    /** Fully resolved joidy-pair://v1 payload (or rebuilt locally). */
    uri: string;
    code?: string | null;
    /** ISO timestamp from the tool result — drives the expiry countdown. */
    expiresAt?: string | null;
  } = $props();

  // QR matrix → single SVG path — scanner-safe: explicit white quiet zone +
  // black modules so it scans regardless of the active theme.
  const qrViewBox = $derived.by(() => {
    if (!uri) return null;
    try {
      const { data } = encode(uri, { ecc: 'M' });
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

  const expiresAtMs = $derived(expiresAt ? Date.parse(expiresAt) : 0);
  let remaining = $state(0);
  let timer: ReturnType<typeof setInterval> | null = null;

  // Live countdown — the minted code is single-use and ~10-minute lived, so
  // the card must not outlive it visually.
  $effect(() => {
    if (timer) {
      clearInterval(timer);
      timer = null;
    }
    if (!expiresAtMs) {
      remaining = 0;
      return;
    }
    const tick = () => {
      remaining = Math.max(0, Math.round((expiresAtMs - Date.now()) / 1000));
      if (remaining <= 0 && timer) {
        clearInterval(timer);
        timer = null;
      }
    };
    tick();
    timer = setInterval(tick, 1000);
  });
  onDestroy(() => {
    if (timer) clearInterval(timer);
  });

  const expired = $derived(expiresAtMs > 0 && remaining <= 0);
  const mmss = $derived(
    `${String(Math.floor(remaining / 60)).padStart(2, '0')}:${String(remaining % 60).padStart(2, '0')}`
  );
</script>

<div class="pair-qr-card" data-testid="pair-qr-card" data-expired={expired || undefined}>
  {#if qrViewBox && !expired}
    <svg
      class="qr"
      viewBox="0 0 {qrViewBox.size} {qrViewBox.size}"
      role="img"
      aria-label={$t('settings.mobile.qrAlt')}
    >
      <rect width="100%" height="100%" fill="#ffffff" />
      <path d={qrViewBox.d} fill="#000000" />
    </svg>
    <p class="hint scan-hint">{$t('settings.mobile.scanHint')}</p>
  {:else}
    <p class="hint expired">
      <Smartphone size={13} /> {$t('settings.mobile.expired')}
    </p>
  {/if}
  <div class="pair-meta">
    {#if code}
      <span class="code mono">{$t('settings.mobile.code')} {code}</span>
    {/if}
    {#if expiresAtMs > 0 && !expired}
      <span class={['expires', { expiring: remaining <= 60 }]}>
        {$t('settings.mobile.expiresIn', { values: { time: mmss } })}
      </span>
    {/if}
  </div>
</div>

<style>
  .pair-qr-card {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s2);
    padding: var(--s3);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }

  .qr {
    width: 180px;
    height: 180px;
    /* Scanner-safe quiet zone: black-on-white regardless of theme (literal
       values in a var() fallback are allowed by the design-token gate). */
    --qr-paper: #ffffff;
    padding: 10px;
    background: var(--qr-paper);
    border-radius: var(--r);
  }

  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
    margin: 0;
  }

  .scan-hint {
    text-align: center;
  }

  .expired {
    color: var(--error);
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }

  .pair-meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s3);
    width: 100%;
  }

  .code {
    font-size: 13px;
    letter-spacing: 0.2em;
    color: var(--text-primary);
  }

  .expires {
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    margin-left: auto;
  }
  .expires.expiring {
    color: var(--error);
  }
</style>
