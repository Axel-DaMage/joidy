import { writable } from 'svelte/store';
import { browser } from '$app/env';
import { loadUserSettings } from '$lib/utils/userSettings';

/**
 * Overlay flag for the setup wizard in re-run mode (#1819). In first-run
 * mode the wizard is rendered by +layout when `needs_setup` is true; the
 * same component mounts as an overlay over the app shell when a user
 * re-opens it from Settings or when an interrupted first-run resumes.
 */
export const setupWizardOpen = writable(false);

export function openSetupWizard(): void {
  setupWizardOpen.set(true);
}

export function closeSetupWizard(): void {
  setupWizardOpen.set(false);
}

// One-shot guard: the pending check must fire exactly once per page load —
// re-opening after the user dismissed the overlay would trap them in a loop.
let resumeChecked = false;

/**
 * Auto-open the wizard overlay when a first-run was interrupted after the
 * core setup POST (`onboarding.pending` in the settings blob). Called from
 * +layout once the remote-backed settings blob has hydrated, so a flag that
 * only exists remotely still reaches the merge before we read it.
 */
export function maybeResumeSetupWizard(): void {
  if (!browser || resumeChecked) return;
  resumeChecked = true;
  if (loadUserSettings().onboarding?.pending === true) {
    setupWizardOpen.set(true);
  }
}
