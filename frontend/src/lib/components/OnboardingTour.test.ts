import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, cleanup, fireEvent } from '@testing-library/svelte';
import { get } from 'svelte/store';

vi.mock('$lib/api', () => ({ api: {} }));

import OnboardingTour from './OnboardingTour.svelte';
import { onboarding, ONBOARDING_STEPS } from '$lib/stores/onboarding';

const OVERLAY_ID = 'joidy-spotlight-overlay';
const ONBOARDING_KEY = 'joidy-onboarding-complete';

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

  it('shows the welcome card with a 1-click skip and no blocking dim', () => {
    onboarding.startTour();
    const { container } = render(OnboardingTour);

    const card = container.querySelector('.tour-card');
    expect(card).not.toBeNull();
    expect(card!.getAttribute('role')).toBe('dialog');
    expect(container.querySelector('.skip-btn')).not.toBeNull();
    // The welcome step's nav target is absent in the test DOM — the tour
    // must NOT fall back to a blocking full-screen dim (#2222).
    expect(document.getElementById(OVERLAY_ID)).toBeNull();
  });

  it('spots a real target with a ring only — the app stays clickable', () => {
    const nav = document.createElement('a');
    nav.className = 'nav-item';
    nav.setAttribute('href', '/today');
    document.body.appendChild(nav);

    onboarding.startTour();
    const { container } = render(OnboardingTour);

    const overlay = document.getElementById(OVERLAY_ID);
    expect(overlay).not.toBeNull();
    expect(overlay!.querySelector('.joidy-spotlight-ring')).not.toBeNull();
    expect(overlay!.querySelectorAll('.joidy-spotlight-dim')).toHaveLength(0);
    // Card is anchored next to the target and advertises interactivity.
    expect(container.querySelector('.tour-card.anchored')).not.toBeNull();
    expect(container.querySelector('.interact-hint')).not.toBeNull();
  });

  it('skip dismisses the tour in one click and persists the flag', async () => {
    onboarding.startTour();
    const { container } = render(OnboardingTour);

    await fireEvent.click(container.querySelector('.skip-btn')!);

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

  it('Next advances through steps; the last step completes the tour', async () => {
    onboarding.startTour();
    const { container } = render(OnboardingTour);

    for (let i = 0; i < ONBOARDING_STEPS.length - 1; i++) {
      const next = container.querySelector('.btn-primary');
      expect(next).not.toBeNull();
      await fireEvent.click(next!);
    }

    // Last step (obsidian) — "Configure" completes the tour.
    await fireEvent.click(container.querySelector('.btn-primary')!);
    expect(get(onboarding).active).toBe(false);
    expect(get(onboarding).completed).toBe(true);
    expect(localStorage.getItem(ONBOARDING_KEY)).toBe('true');
  });
});
