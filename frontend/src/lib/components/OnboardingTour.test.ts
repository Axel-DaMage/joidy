import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, cleanup, fireEvent } from '@testing-library/svelte';
import { get } from 'svelte/store';

vi.mock('$lib/api', () => ({ api: {} }));

import OnboardingTour from './OnboardingTour.svelte';
import { onboarding, ONBOARDING_STEPS } from '$lib/stores/onboarding';

const OVERLAY_ID = 'joidy-spotlight-overlay';
const ONBOARDING_KEY = 'joidy-onboarding-complete';

function addNavItem(href: string): HTMLAnchorElement {
  const nav = document.createElement('a');
  nav.className = 'nav-item';
  nav.setAttribute('href', href);
  document.body.appendChild(nav);
  return nav;
}

beforeEach(() => {
  // Run spotlight rAF scheduling synchronously.
  vi.stubGlobal('requestAnimationFrame', (cb: (_time: number) => void) => {
    cb(0);
    return 1;
  });
  vi.stubGlobal('cancelAnimationFrame', () => {});
  cleanup();
  localStorage.clear();
  onboarding.skipTour();
  document.body
    .querySelectorAll('a.nav-item, [data-tour="settings"]')
    .forEach((el) => el.remove());
});

afterEach(() => {
  onboarding.skipTour();
  cleanup();
  vi.unstubAllGlobals();
});

describe('OnboardingTour', () => {
  it('renders nothing while the tour is inactive', () => {
    const { container } = render(OnboardingTour);
    expect(container.querySelector('.tour-card')).toBeNull();
    expect(document.getElementById(OVERLAY_ID)).toBeNull();
  });

  it('degrades a missing target to a centered card + blocking full dim + Next (#2222)', () => {
    onboarding.startTour();
    const { container } = render(OnboardingTour);

    const card = container.querySelector('.tour-card');
    expect(card).not.toBeNull();
    expect(card!.getAttribute('role')).toBe('dialog');
    expect(container.querySelector('.tour-card.centered')).not.toBeNull();
    // Both exits stay reachable in one click.
    expect(container.querySelector('.skip-btn')).not.toBeNull();
    expect(container.querySelector('.tour-close')).not.toBeNull();
    // The welcome step's nav target is absent in the test DOM — the tour
    // blocks the rest of the UI with a light full dim and keeps Next.
    const overlay = document.getElementById(OVERLAY_ID);
    expect(overlay).not.toBeNull();
    expect(overlay!.querySelector('.joidy-spotlight-full')).not.toBeNull();
    expect(container.querySelector('.actions .btn-primary')).not.toBeNull();
  });

  it('spots a real target with a blocked cutout (4 dims + ring) and hides Next', () => {
    addNavItem('/today');

    onboarding.startTour();
    const { container } = render(OnboardingTour);

    const overlay = document.getElementById(OVERLAY_ID);
    expect(overlay).not.toBeNull();
    expect(overlay!.querySelectorAll('.joidy-spotlight-dim')).toHaveLength(4);
    expect(overlay!.querySelector('.joidy-spotlight-ring')).not.toBeNull();
    // Card is anchored next to the target and tells the user what to tap.
    expect(container.querySelector('.tour-card.anchored')).not.toBeNull();
    expect(container.querySelector('.interact-hint')).not.toBeNull();
    // `target` steps hide Next — the only way forward is the element itself.
    expect(container.querySelector('.actions .btn-primary')).toBeNull();
  });

  it('advances when the user clicks the spotlighted target — the click passes through', async () => {
    const nav = addNavItem('/today');
    let reached = false;
    nav.addEventListener('click', (e) => {
      reached = true;
      e.preventDefault(); // keep jsdom from attempting a real navigation
    });

    onboarding.startTour();
    render(OnboardingTour);

    await fireEvent.click(nav); // jsdom rect is 0×0 → (0,0) is inside the padded cutout

    expect(reached).toBe(true);
    expect(get(onboarding).currentStep).toBe(1);
    expect(get(onboarding).active).toBe(true);
  });

  it('swallows clicks outside the cutout — tour does not advance, app sees nothing', async () => {
    addNavItem('/today');

    onboarding.startTour();
    render(OnboardingTour);

    // A delegated handler registered after the tour must never see a
    // swallowed click (gate uses capture + stopImmediatePropagation).
    let appSawClick = false;
    document.addEventListener('click', () => (appSawClick = true));

    const dim = document.querySelector(`#${OVERLAY_ID} .joidy-spotlight-dim`)!;
    await fireEvent.click(dim, { clientX: 500, clientY: 500 });
    await fireEvent.click(document.body, { clientX: 500, clientY: 500 });

    expect(get(onboarding).currentStep).toBe(0);
    expect(appSawClick).toBe(false);
  });

  it('falls back to Next when the target is missing — no dead-ends', async () => {
    onboarding.startTour();
    const { container } = render(OnboardingTour);

    // No nav items in the DOM → centered card, Next enabled.
    const next = container.querySelector('.actions .btn-primary')!;
    expect(next).not.toBeNull();
    await fireEvent.click(next);
    expect(get(onboarding).currentStep).toBe(1);
  });

  it('skip dismisses the tour in one click and persists the flag', async () => {
    onboarding.startTour();
    const { container } = render(OnboardingTour);

    await fireEvent.click(container.querySelector('.skip-btn')!);

    expect(get(onboarding).active).toBe(false);
    expect(localStorage.getItem(ONBOARDING_KEY)).toBe('true');
  });

  it('the corner close dismisses the tour in one click', async () => {
    onboarding.startTour();
    const { container } = render(OnboardingTour);

    await fireEvent.click(container.querySelector('.tour-close')!);

    expect(get(onboarding).active).toBe(false);
    expect(localStorage.getItem(ONBOARDING_KEY)).toBe('true');
  });

  it('Escape also dismisses the tour in one action', async () => {
    onboarding.startTour();
    render(OnboardingTour);

    await fireEvent.keyDown(document.body, { key: 'Escape' });

    expect(get(onboarding).active).toBe(false);
    expect(localStorage.getItem(ONBOARDING_KEY)).toBe('true');
  });

  it('Next advances degraded steps; clicking the settings gear finishes the tour', async () => {
    const gear = document.createElement('button');
    gear.setAttribute('data-tour', 'settings');
    document.body.appendChild(gear);

    onboarding.startTour();
    const { container } = render(OnboardingTour);

    for (let i = 0; i < ONBOARDING_STEPS.length - 1; i++) {
      const next = container.querySelector('.actions .btn-primary');
      expect(next).not.toBeNull();
      await fireEvent.click(next!);
    }

    // Last step (id 'obsidian' — the vault-connect step): clicking the real settings gear completes the
    // tour via the target-click path (not the CTA button).
    await fireEvent.click(gear);

    expect(get(onboarding).active).toBe(false);
    expect(get(onboarding).completed).toBe(true);
    expect(localStorage.getItem(ONBOARDING_KEY)).toBe('true');
  });
});
