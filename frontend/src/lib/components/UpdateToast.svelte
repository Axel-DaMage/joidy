<script lang="ts">
  // Sticky update-notification card (#2087): shared surface for the
  // service-worker "new version" CTA and the stale-chunk reload prompt
  // (#1459). Viewport positioning and stacking are owned by the layout
  // (.update-toast-stack in routes/layout.css) — this is only the boxed card.
  import { rise } from '$lib/utils/motion';
  import { RefreshCw, X } from '$lib/icons';

  interface Props {
    /** Already-translated body copy. */
    message: string;
    /** Primary action label (e.g. Update / Reload). */
    actionLabel: string;
    onAction: () => void;
    /** aria-label for the dismiss control. */
    dismissLabel: string;
    onDismiss: () => void;
    /** Live-region role: 'status' (polite) for SW updates, 'alert' for stale chunks. */
    role?: 'status' | 'alert';
  }

  const {
    message,
    actionLabel,
    onAction,
    dismissLabel,
    onDismiss,
    role = 'status',
  }: Props = $props();
</script>

<div class="update-toast" {role} in:rise={{ duration: 240, y: 8 }}>
  <RefreshCw size={14} color="var(--xp)" />
  <span class="update-toast-text">{message}</span>
  <button
    type="button"
    class="btn btn-primary update-toast-action"
    onclick={onAction}
  >
    {actionLabel}
  </button>
  <button
    type="button"
    class="btn btn-ghost btn-icon update-toast-dismiss"
    aria-label={dismissLabel}
    onclick={onDismiss}
  >
    <X size={12} />
  </button>
</div>

<style>
  /* Panel Border Standard: boxed card on --surface. */
  .update-toast {
    display: flex;
    align-items: center;
    gap: var(--s3);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: var(--s2) var(--s3);
    font-size: 12px;
    color: var(--text-primary);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
  }
  .update-toast-text {
    flex: 1 1 auto;
    min-width: 0;
    color: var(--text-secondary);
  }
  .update-toast-action {
    flex-shrink: 0;
    padding: var(--s1) var(--s3);
    font-size: 12px;
  }
  .update-toast-dismiss {
    flex-shrink: 0;
    width: 26px;
    height: 26px;
    color: var(--text-muted);
  }
</style>
