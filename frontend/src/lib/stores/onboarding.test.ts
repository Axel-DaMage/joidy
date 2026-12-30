import { describe, it, expect, beforeEach, vi } from 'vitest';
import { get } from 'svelte/store';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

const { apiMock } = vi.hoisted(() => ({
	apiMock: {
		notes: { list: vi.fn(async () => [] as unknown[]) },
		goals: { list: vi.fn(async () => [] as unknown[]) }
	}
}));
vi.mock('$lib/api', () => ({ api: apiMock }));

import { ONBOARDING_STEPS, onboarding } from './onboarding';

const KEY = 'joidy-onboarding-complete';

describe('ONBOARDING_STEPS', () => {
	it('ships a non-empty guided tour with a welcome step first', () => {
		expect(ONBOARDING_STEPS.length).toBeGreaterThan(0);
		expect(ONBOARDING_STEPS[0].id).toBe('welcome');
	});

	it('every step carries title/content i18n keys and a valid advance model', () => {
		for (const s of ONBOARDING_STEPS) {
			expect(s.titleKey).toMatch(/^onboarding\./);
			expect(s.contentKey).toMatch(/^onboarding\./);
			if (s.advanceOn) {
				expect(['target', 'next', 'click']).toContain(s.advanceOn);
			}
		}
	});
});

describe('onboarding store', () => {
	beforeEach(() => {
		localStorage.clear();
		vi.clearAllMocks();
		onboarding.close();
		onboarding.currentStep.set(0);
	});

	it('shouldShowOnboarding is true only for a fresh, empty account', async () => {
		await expect(onboarding.shouldShowOnboarding()).resolves.toBe(true);

		apiMock.notes.list.mockResolvedValueOnce([{ id: 1 }]);
		await expect(onboarding.shouldShowOnboarding()).resolves.toBe(false);

		localStorage.setItem(KEY, 'true');
		await expect(onboarding.shouldShowOnboarding()).resolves.toBe(false);
	});

	it('treats an unreachable API as an empty account (per-call catch)', async () => {
		// Both list calls fail-soft to [] inside the store, so Promise.all sees
		// two empty arrays → fresh account → tour is offered.
		apiMock.notes.list.mockRejectedValueOnce(new Error('down'));
		apiMock.goals.list.mockRejectedValueOnce(new Error('down'));
		await expect(onboarding.shouldShowOnboarding()).resolves.toBe(true);
	});

	it('startTour activates the tour at step 0 and clears the flag', () => {
		localStorage.setItem(KEY, 'true');
		onboarding.startTour();
		const state = get(onboarding);
		expect(state.active).toBe(true);
		expect(state.currentStep).toBe(0);
		expect(localStorage.getItem(KEY)).toBeNull();
	});

	it('nextStep walks the steps and completes at the end', () => {
		onboarding.startTour();
		for (let i = 0; i < ONBOARDING_STEPS.length; i++) onboarding.nextStep();
		const state = get(onboarding);
		expect(state.active).toBe(false);
		expect(state.completed).toBe(true);
		expect(localStorage.getItem(KEY)).toBe('true');
	});

	it('prevStep clamps at 0', () => {
		onboarding.startTour();
		onboarding.prevStep();
		expect(get(onboarding).currentStep).toBe(0);
	});

	it('skipTour/completeTour mark the tour completed and persist the flag', () => {
		onboarding.startTour();
		onboarding.skipTour();
		expect(get(onboarding).completed).toBe(true);
		expect(localStorage.getItem(KEY)).toBe('true');
	});
});
