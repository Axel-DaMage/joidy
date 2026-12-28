<script lang="ts">
  import { onDestroy } from 'svelte';
  import { onboarding, ONBOARDING_STEPS } from '$lib/stores/onboarding';
  import { highlightElement, clearHighlight, isInsideTarget } from '$lib/utils/spotlight';
  import { enter, backdropIn, prefersReducedMotion } from '$lib/utils/motion';
  import { ArrowRight, ArrowLeft, X, Check } from '$lib/icons';
        import { t } from 'svelte-i18n';

  const step = $derived(ONBOARDING_STEPS[$onboarding.currentStep]);
  const isLastStep = $derived($onboarding.currentStep === ONBOARDING_STEPS.length - 1);
  const isFirstStep = $derived($onboarding.currentStep === 0);
  const progress = $derived((($onboarding.currentStep + 1) / ONBOARDING_STEPS.length) * 100);

  // Card anchoring (#2222): the card floats NEXT to the spotlighted element
  // instead of covering the app. Measure the target + card and place the
  // card on the side with room (right → below → above → centered fallback).
  let cardW = $state(0);
  let cardH = $state(0);
  let viewportW = $state(0);
  let viewportH = $state(0);
  /** True while the current step's target exists in the DOM. */
  let targetFound = $state(false);
  let cardPos: { left: number; top: number } | null = $state(null);

  /** `target` steps advance by tapping the highlighted element itself —
   *  Next is hidden while the target exists (degraded steps get it back). */
  const requiresTargetClick = $derived(step?.advanceOn === 'target' && targetFound);
  const showNext = $derived(!requiresTargetClick);

  const CARD_GAP = 16;
  const CARD_MARGIN = 12;

  // Reposition spotlight + card whenever the step (and thus the target)
  // changes, the card resizes, or the viewport changes.
  $effect(() => {
    // Reactive reads tracked: step changes, card size, viewport size.
    const current = $onboarding.active ? step : null;
    const w = cardW;
    const h = cardH;
    const vw = viewportW || (typeof window !== 'undefined' ? window.innerWidth : 0);
    const vh = viewportH || (typeof window !== 'undefined' ? window.innerHeight : 0);

    if (!current || !current.target) {
      targetFound = false;
      cardPos = null;
      if (current) highlightElement(null);
      return;
    }

    highlightElement(current.target);

    const el = document.querySelector<HTMLElement>(current.target);
    if (!el || vw === 0 || vh === 0) {
      // Missing target (e.g. dev-only nav item): degrade to a centered
      // card — the spotlight renders a light full-screen dim so the rest
      // of the UI stays blocked and Next remains the way forward (#2222).
      targetFound = false;
      cardPos = null;
      return;
    }
    // Bring the target into view before measuring so the cutout and the
    // anchored card always land on a visible element.
    if (typeof el.scrollIntoView === 'function') {
      el.scrollIntoView({
        block: 'center',
        inline: 'nearest',
        behavior: prefersReducedMotion() ? 'auto' : 'smooth',
      });
    }
    targetFound = true;

    const r = el.getBoundingClientRect();
    const wEff = Math.min(w || 420, vw - CARD_MARGIN * 2);
    const hEff = h || 240;

    let left: number;
    let top: number;
    if (r.right + CARD_GAP + wEff <= vw - CARD_MARGIN) {
      // Room on the right (sidebar targets land here).
      left = r.right + CARD_GAP;
      top = r.top + r.height / 2 - hEff / 2;
    } else if (r.bottom + CARD_GAP + hEff <= vh - CARD_MARGIN) {
      left = r.left + r.width / 2 - wEff / 2;
      top = r.bottom + CARD_GAP;
    } else if (r.top - CARD_GAP - hEff >= CARD_MARGIN) {
      left = r.left + r.width / 2 - wEff / 2;
      top = r.top - CARD_GAP - hEff;
    } else {
      left = (vw - wEff) / 2;
      top = (vh - hEff) / 2;
    }

    cardPos = {
      left: Math.max(CARD_MARGIN, Math.min(left, Math.max(CARD_MARGIN, vw - wEff - CARD_MARGIN))),
      top: Math.max(CARD_MARGIN, Math.min(top, Math.max(CARD_MARGIN, vh - hEff - CARD_MARGIN))),
    };
  });

  function handleKeydown(event: KeyboardEvent) {
    if (!$onboarding.active) return;
    // Don't hijack arrows while the user is typing in a field (#1268).
    const target = event.target;
    if (
      target instanceof HTMLInputElement ||
      target instanceof HTMLTextAreaElement ||
      target instanceof HTMLSelectElement ||
      (target instanceof HTMLElement && target.isContentEditable)
    ) {
      return;
    }
    if (event.key === 'Escape') {
      event.preventDefault();
      onboarding.skipTour();
      return;
    }
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
    event.preventDefault();
    if (event.key === 'ArrowRight') {
      handleNext();
    } else {
      onboarding.prevStep();
    }
  }

  // Non-modal tour card: move focus into it on open and return it to the
  // previously focused element when the card unmounts. Focus is NOT trapped —
  // the spotlighted page element must stay reachable by keyboard.
  function focusOnMount(node: HTMLElement) {
    const previous = document.activeElement;
    node.focus();
    return () => {
      if (previous instanceof HTMLElement && previous.isConnected) {
        previous.focus();
      }
    };
  }

  function handleNext() {
    if (isLastStep) {
      onboarding.completeTour();
    } else {
      onboarding.nextStep();
    }
  }

  /**
   * Capture-phase pointer gate (#2222 guided tour): while the tour is
   * active every press is inspected BEFORE the app sees it.
   * - Inside the tour chrome (card, corner close): handled normally.
   * - Inside the spotlighted target's cutout: the event passes through to
   *   the real element; `target` steps additionally advance on 'click'.
   * - Anywhere else (a dim block or stray document target): swallowed via
   *   preventDefault + stopImmediatePropagation so neither the underlying
   *   element nor app-level delegated handlers can react.
   */
  function gatePointer(event: Event) {
    const current = step;
    if (!current || !$onboarding.active || !(event instanceof MouseEvent)) return;
    const target = event.target;
    if (target instanceof Element && target.closest('.onboarding-tour')) return;

    if (
      current.target &&
      isInsideTarget(current.target, event.clientX, event.clientY)
    ) {
      if (event.type === 'click' && (current.advanceOn ?? 'next') === 'target') {
        handleNext();
      }
      return;
    }

    if (event.type === 'click' && current.advanceOn === 'click') {
      handleNext();
      return;
    }

    event.preventDefault();
    event.stopImmediatePropagation();
  }

  // Events that reach the app even when the hit lands on a dim block
  // (delegated/bubbling listeners) — gate all of them so "nothing else is
  // interactive" holds for presses, drags and context menus alike.
  const GATED_EVENTS = ['pointerdown', 'mousedown', 'click', 'contextmenu'] as const;

  $effect(() => {
    if (!$onboarding.active) return;
    for (const type of GATED_EVENTS) {
      document.addEventListener(type, gatePointer, true);
    }
    return () => {
      for (const type of GATED_EVENTS) {
        document.removeEventListener(type, gatePointer, true);
      }
    };
  });

  function handleSkip() {
    onboarding.skipTour();
  }

  function openSettings() {
    window.dispatchEvent(new CustomEvent('joidy:open-settings'));
    onboarding.completeTour();
  }

  // Clean up the spotlight overlay when the tour ends or component unmounts.
  $effect(() => {
    if (!$onboarding.active) {
      clearHighlight();
    }
  });
  onDestroy(clearHighlight);
</script>

<svelte:window
  onkeydown={handleKeydown}
  bind:innerWidth={viewportW}
  bind:innerHeight={viewportH}
/>

{#if $onboarding.active && step}
  <div class="onboarding-tour" in:backdropIn>
    <!-- Spotlight cutout overlay is injected into <body> by spotlight.ts.
         This corner close stays reachable at every step — the only way
         out besides finishing the tour or pressing Escape (#2222). -->
    <button
      class="tour-close"
      onclick={handleSkip}
      title={$t('onboarding.skipTour')}
      aria-label={$t('onboarding.skipTour')}
    >
      <X size={14} />
    </button>

    {#key step.id}
      <div
        bind:clientWidth={cardW}
        bind:clientHeight={cardH}
        class={['tour-card', { centered: cardPos === null, anchored: cardPos !== null }]}
        style={cardPos ? `left: ${cardPos.left}px; top: ${cardPos.top}px;` : undefined}
        in:enter={{ y: 12 }}
        role="dialog"
        aria-labelledby="onboarding-title"
        tabindex="-1"
        {@attach focusOnMount}
      >
        <div class="progress-bar" aria-hidden="true">
          <div class="progress-fill" style="width: {progress}%"></div>
        </div>

        <button class="skip-btn" onclick={handleSkip} aria-label={$t('onboarding.skipTour')}>
          <X size={16} />
          <span>{$t('common.skip')}</span>
        </button>

        <div class="content">
          <h2 id="onboarding-title" class="title">{step ? $t(step.titleKey) : ''}</h2>
          <p class="description">{step ? $t(step.contentKey) : ''}</p>
          {#if targetFound}
            <p class="interact-hint">{$t(step.hintKey ?? 'onboarding.interactHint')}</p>
          {/if}
        </div>

        <div class="footer">
          <span class="step-indicator" aria-live="polite">
            {$t('onboarding.stepIndicator', {
              values: { current: $onboarding.currentStep + 1, total: ONBOARDING_STEPS.length },
            })}
          </span>

          <div class="actions">
            {#if !isFirstStep}
              <button
                class="btn btn-secondary"
                onclick={() => onboarding.prevStep()}
                aria-label={$t('onboarding.previousStep')}
              >
                <ArrowLeft size={16} />
                <span>{$t('common.previous')}</span>
              </button>
            {/if}

            {#if isLastStep && step.id === 'obsidian'}
              <button class="btn btn-secondary" onclick={handleSkip}>
                {$t('onboarding.skipForNow')}
              </button>
              <button class="btn btn-primary" onclick={openSettings}>
                <span>{$t('onboarding.configureObsidian')}</span>
                <ArrowRight size={16} />
              </button>
            {:else if isLastStep}
              <button class="btn btn-primary" onclick={handleNext}>
                <Check size={16} />
                <span>{$t('common.start')}</span>
              </button>
            {:else if showNext}
              <button
                class="btn btn-primary"
                onclick={handleNext}
                aria-label={$t('onboarding.nextStep')}
              >
                <span>{$t('common.next')}</span>
                <ArrowRight size={16} />
              </button>
            {/if}
          </div>
        </div>

        <div class="dots" aria-hidden="true">
          {#each ONBOARDING_STEPS as _, i (i)}
            <span class={['dot', { active: i === $onboarding.currentStep }]}></span>
          {/each}
        </div>
      </div>
    {/key}
  </div>
{/if}

<style>
  .onboarding-tour {
    position: fixed;
    inset: 0;
    z-index: var(--z-tour);
    pointer-events: none;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  /* Minimal always-visible exit (#2222): a small close control pinned to
     the viewport corner, independent of where the card is anchored. */
  .tour-close {
    position: absolute;
    top: 12px;
    right: 12px;
    pointer-events: auto;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 28px;
    height: 28px;
    padding: 0;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--elevated);
    color: var(--text-muted);
    cursor: pointer;
    transition: all var(--t-normal);
  }

  .tour-close:hover {
    color: var(--text-primary);
    border-color: var(--text-muted);
    background: var(--hover);
  }

  /* The card and the corner close re-enable pointer events; the cutout
     overlay (in <body>) blocks everything else (#2222). */
  .tour-card {
    pointer-events: auto;
    position: relative;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r-xl);
    padding: 24px 28px 20px;
    max-width: 420px;
    width: 90%;
    max-height: calc(100vh - 24px);
    overflow-y: auto;
    box-shadow: 0 20px 50px rgba(0, 0, 0, 0.6);
  }

  /* Anchored cards are taken out of the centered flex flow and placed next
     to the spotlighted element via inline left/top. */
  .tour-card.anchored {
    position: absolute;
    width: min(420px, calc(100vw - 24px));
  }

  .tour-card.centered {
    text-align: center;
  }

  .progress-bar {
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    height: 3px;
    background: var(--border);
    border-radius: var(--r-xl) var(--r-xl) 0 0;
    overflow: hidden;
  }

  .progress-fill {
    height: 100%;
    background: var(--xp);
    transition: width var(--t-slow);
  }

  .skip-btn {
    position: absolute;
    top: 12px;
    right: 12px;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    background: transparent;
    border: none;
    color: var(--text-muted);
    font-size: 12px;
    cursor: pointer;
    padding: 4px 8px;
    border-radius: var(--r);
    transition: all var(--t-normal);
  }

  .skip-btn:hover {
    color: var(--text-primary);
    background: var(--hover);
  }

  .content {
    margin: 16px 0 20px;
  }

  .title {
    font-size: 18px;
    font-weight: 600;
    color: var(--text-primary);
    margin: 0 0 10px 0;
  }

  .description {
    font-size: 13px;
    color: var(--text-secondary);
    line-height: 1.55;
    margin: 0;
  }

  .interact-hint {
    margin: 10px 0 0;
    font-size: 12px;
    color: var(--xp);
    line-height: 1.5;
  }

  .tour-card.centered .interact-hint {
    text-align: center;
  }

  .footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }

  .step-indicator {
    font-size: 11px;
    color: var(--text-muted);
    font-variant-numeric: tabular-nums;
  }

  .actions {
    display: flex;
    gap: 8px;
    align-items: center;
    flex-wrap: wrap;
  }

  .btn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 8px 16px;
    border-radius: var(--r);
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
    transition: all var(--t-normal);
    border: 1px solid transparent;
  }

  .btn-primary {
    background: var(--xp);
    color: var(--xp-contrast-text, var(--bg));
  }

  .btn-primary:hover {
    border-color: var(--text-primary);
  }

  .btn-secondary {
    background: transparent;
    border-color: var(--border);
    color: var(--text-primary);
  }

  .btn-secondary:hover {
    background: var(--hover);
    border-color: var(--text-muted);
  }

  .dots {
    display: flex;
    justify-content: center;
    gap: 6px;
    margin-top: 16px;
  }

  .dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--border);
    transition: all var(--t-normal);
  }

  .dot.active {
    background: var(--xp);
    transform: scale(1.3);
  }

  :global(#joidy-spotlight-overlay) {
    position: fixed;
    inset: 0;
    z-index: var(--z-spotlight);
    pointer-events: none;
    overflow: hidden;
  }

  /* The four dim blocks paint the light scrim and absorb every pointer
     event outside the cutout — the app stays readable but nothing outside
     the highlighted element is interactive (#2222). */
  :global(.joidy-spotlight-dim) {
    position: absolute;
    background: rgba(0, 0, 0, 0.32);
    pointer-events: auto;
    cursor: not-allowed;
  }

  /* Fallback when a step's target is missing: a full-screen light dim
     keeps the rest of the UI blocked while the centered card offers Next. */
  :global(.joidy-spotlight-full) {
    position: absolute;
    inset: 0;
    background: rgba(0, 0, 0, 0.32);
    pointer-events: auto;
    cursor: not-allowed;
  }

  :global(.joidy-spotlight-ring) {
    position: absolute;
    border: 2px solid var(--xp);
    border-radius: var(--r);
    box-shadow:
      0 0 0 4px rgba(0, 0, 0, 0.25),
      0 0 20px rgba(0, 0, 0, 0.5);
    pointer-events: none;
    transition: all var(--t-slow);
  }
</style>
