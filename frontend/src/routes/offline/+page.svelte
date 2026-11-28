<script lang="ts">
  import { browser } from '$app/env';
  import { t } from 'svelte-i18n';

  function reload() {
    if (browser) {
      window.location.reload();
    }
  }
</script>

<svelte:head>
  <title>{$t('offlinePage.pageTitle')}</title>
</svelte:head>

<section class="offline-page">
  <h1>{$t('offlinePage.title')}</h1>
  <p>{$t('offlinePage.description')}</p>
  <button onclick={reload} class="reload-button">{$t('offlinePage.retry')}</button>
</section>

<style>
  .offline-page {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    min-height: 100vh;
    padding: var(--s5, 24px);
    text-align: center;
    color: var(--text-primary, #ffffff);
    background: var(--bg, #000000);
  }

  h1 {
    margin-bottom: var(--s4, 16px);
    font-size: 2rem;
  }

  p {
    max-width: 30rem;
    margin-bottom: var(--s5, 24px);
    color: var(--text-secondary, #d0d0d0);
  }

  .reload-button {
    padding: 0.75rem 1.5rem;
    border: none;
    border-radius: var(--r-lg, 8px);
    background: var(--xp, #c8a96e);
    color: var(--xp-contrast-text, var(--bg));
    font-weight: 600;
    cursor: pointer;
  }

  .reload-button:hover {
    background: var(--xp-2, #9f8660);
  }

  /* ── Responsive ── */
  @media (max-width: 768px) {
    .offline-page {
      padding: var(--s4, 16px);
    }

    h1 {
      font-size: 1.6rem;
    }

    p {
      max-width: 100%;
      font-size: 0.95rem;
    }
  }

  @media (max-width: 480px) {
    .offline-page {
      padding: var(--s3, 12px);
    }

    h1 {
      font-size: 1.4rem;
    }

    p {
      font-size: 0.85rem;
    }

    .reload-button {
      padding: 0.6rem 1.2rem;
      font-size: 0.9rem;
    }
  }
</style>
