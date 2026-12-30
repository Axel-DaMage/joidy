import { describe, it, expect, beforeEach, vi } from 'vitest';
import { get } from 'svelte/store';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

const { loadUserSettingsMock } = vi.hoisted(() => ({
	loadUserSettingsMock: vi.fn(() => ({} as Record<string, unknown>))
}));
vi.mock('$lib/utils/userSettings', () => ({ loadUserSettings: loadUserSettingsMock }));

import { setupWizardOpen, openSetupWizard, closeSetupWizard } from './setupWizard';

describe('setupWizard store', () => {
	beforeEach(() => {
		vi.clearAllMocks();
		setupWizardOpen.set(false);
	});

	it('open/close toggle the overlay flag', () => {
		openSetupWizard();
		expect(get(setupWizardOpen)).toBe(true);
		closeSetupWizard();
		expect(get(setupWizardOpen)).toBe(false);
	});
});

describe('maybeResumeSetupWizard', () => {
	async function freshModule(pending: boolean | undefined) {
		vi.resetModules();
		loadUserSettingsMock.mockReturnValue({ onboarding: { pending } });
		return import('./setupWizard');
	}

	it('auto-opens when an interrupted first-run is pending (#1819)', async () => {
		const mod = await freshModule(true);
		mod.maybeResumeSetupWizard();
		expect(get(mod.setupWizardOpen)).toBe(true);
	});

	it('stays closed without the pending flag, and only checks once', async () => {
		const mod = await freshModule(undefined);
		mod.maybeResumeSetupWizard();
		expect(get(mod.setupWizardOpen)).toBe(false);
		loadUserSettingsMock.mockReturnValue({ onboarding: { pending: true } });
		mod.maybeResumeSetupWizard(); // second call is a no-op (one-shot guard)
		expect(get(mod.setupWizardOpen)).toBe(false);
	});
});
