import { writable } from 'svelte/store';
import { browser } from '$app/env';
import { api } from '$lib/api';

const ONBOARDING_KEY = 'joidy-onboarding-complete';

/**
 * How a step advances (#2222 guided tour):
 * - `'target'` — the user must click/tap the spotlighted element itself
 *   (driver.js-style). The Next button is hidden while the target exists;
 *   a missing target falls back to a centered card with Next enabled.
 * - `'next'` — pure info step; advances via the Next button only. A
 *   spotlighted target (if any) stays clickable but doesn't advance.
 * - `'click'` — any click outside the card advances.
 */
export type StepAdvance = 'target' | 'next' | 'click';

export interface OnboardingStep {
  id: string;
  /** i18n key prefix, e.g. "onboarding.welcome" — title/content resolved via $t(). */
  titleKey: string;
  contentKey: string;
  /** i18n key for the "tap X to continue" instruction shown on target steps. */
  hintKey?: string;
  /** CSS selector for the element to spotlight. null = centered (no target). */
  target: string | null;
  /** Advance model for this step. Default: 'next'. */
  advanceOn?: StepAdvance;
}

export const ONBOARDING_STEPS: OnboardingStep[] = [
  {
    id: 'welcome',
    titleKey: 'onboarding.welcome.title',
    contentKey: 'onboarding.welcome.content',
    hintKey: 'onboarding.welcome.hint',
    // Spotlight the real "Today" nav entry so the tour is interactive from
    // step 1 (#2222). The rail is always mounted post-auth.
    target: 'a.nav-item[href="/today"]',
    advanceOn: 'target',
  },
  {
    id: 'notes',
    titleKey: 'onboarding.notes.title',
    contentKey: 'onboarding.notes.content',
    hintKey: 'onboarding.notes.hint',
    target: 'a.nav-item[href="/notes"]',
    advanceOn: 'target',
  },
  {
    id: 'tags',
    titleKey: 'onboarding.tags.title',
    contentKey: 'onboarding.tags.content',
    hintKey: 'onboarding.tags.hint',
    target: 'a.nav-item[href="/graph"]',
    advanceOn: 'target',
  },
  {
    id: 'goals',
    titleKey: 'onboarding.goals.title',
    contentKey: 'onboarding.goals.content',
    hintKey: 'onboarding.goals.hint',
    target: 'a.nav-item[href="/goals"]',
    advanceOn: 'target',
  },
  {
    id: 'streaks',
    titleKey: 'onboarding.streaks.title',
    contentKey: 'onboarding.streaks.content',
    hintKey: 'onboarding.streaks.hint',
    target: 'a.nav-item[href="/streaks"]',
    advanceOn: 'target',
  },
  {
    id: 'obsidian',
    titleKey: 'onboarding.obsidian.title',
    contentKey: 'onboarding.obsidian.content',
    hintKey: 'onboarding.obsidian.hint',
    // Spotlight the real header Settings gear — tapping it finishes the
    // tour while opening that same settings panel (#2222).
    target: '[data-tour="settings"]',
    advanceOn: 'target',
  },
];

interface OnboardingState {
  completed: boolean;
  currentStep: number;
  active: boolean;
}

function createOnboardingStore() {
  const { subscribe, set, update } = writable<OnboardingState>({
    completed: false,
    currentStep: 0,
    active: false,
  });

  const markCompleted = () => {
    if (browser) {
      localStorage.setItem(ONBOARDING_KEY, 'true');
    }
  };

  return {
    subscribe,
    init() {
      if (browser) {
        const completed = localStorage.getItem(ONBOARDING_KEY) === 'true';
        set({ completed, currentStep: 0, active: false });
      }
    },
    /** Current step index (0-based). */
    currentStep: writable<number>(0),
    /**
     * Returns true on a first visit: no localStorage flag AND no notes/goals
     * exist yet. Resolves asynchronously; returns false when not in browser.
     */
    async shouldShowOnboarding(): Promise<boolean> {
      if (!browser) return false;
      if (localStorage.getItem(ONBOARDING_KEY) === 'true') return false;

      try {
        const [notes, goals] = await Promise.all([
          api.notes.list().catch(() => []),
          api.goals.list().catch(() => []),
        ]);
        return notes.length === 0 && goals.length === 0;
      } catch {
        // If we can't reach the API, fall back to the localStorage flag only.
        return false;
      }
    },
    startTour() {
      update((state) => ({ ...state, currentStep: 0, active: true }));
      if (browser) localStorage.removeItem(ONBOARDING_KEY);
    },
    nextStep() {
      update((state) => {
        const next = state.currentStep + 1;
        if (next >= ONBOARDING_STEPS.length) {
          markCompleted();
          return { completed: true, currentStep: 0, active: false };
        }
        return { ...state, currentStep: next };
      });
    },
    prevStep() {
      update((state) => ({ ...state, currentStep: Math.max(0, state.currentStep - 1) }));
    },
    skipTour() {
      markCompleted();
      set({ completed: true, currentStep: 0, active: false });
    },
    completeTour() {
      markCompleted();
      set({ completed: true, currentStep: 0, active: false });
    },
    /** Legacy alias kept for backwards compatibility. */
    skip() {
      markCompleted();
      set({ completed: true, currentStep: 0, active: false });
    },
    close() {
      update((state) => ({ ...state, active: false }));
    },
  };
}

export const onboarding = createOnboardingStore();
