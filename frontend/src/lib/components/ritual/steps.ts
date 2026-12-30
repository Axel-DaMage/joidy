/**
 * Step component registry (#2511).
 *
 * `RITUAL_ROUTES` (pipeline.ts) references step ids freely; a route step
 * whose component is not registered here is auto-skipped by the
 * `implemented()` gate in pipeline.ts — so routes degrade gracefully while
 * sibling issues land their UI.
 *
 * Adding a new step component (sibling issue #2512 `goals_review`):
 *   1. Create `Step<Name>.svelte` in this directory.
 *   2. Register it in `STEP_COMPONENTS` below.
 *   3. Add its render branch inside RitualTakeover's `{#key currentStep.id}`
 *      block (steps take different props — the switch stays explicit).
 * The pipeline needs no further edits unless the step's `isApplicable` /
 * `canContinue` conditions should be tightened beyond "implemented".
 */
import type { Component } from 'svelte';
import type { RitualStepId } from './pipeline';
import StepCloseYesterday from './StepCloseYesterday.svelte';
import StepCheckin from './StepCheckin.svelte';
import StepEmpty from './StepEmpty.svelte';
import StepChoose from './StepChoose.svelte';
import StepSchedule from './StepSchedule.svelte';
import StepLaunch from './StepLaunch.svelte';
import StepDailyNote from './StepDailyNote.svelte';
import StepEmails from './StepEmails.svelte';

/* eslint-disable-next-line @typescript-eslint/no-explicit-any -- step
 * components take heterogeneous required props; the map is a registry, not
 * a render target (RitualTakeover's explicit {#key} switch renders them). */
type StepComponent = Component<any>;

export const STEP_COMPONENTS: Partial<Record<RitualStepId, StepComponent>> = {
  close_yesterday: StepCloseYesterday,
  checkin: StepCheckin,
  empty: StepEmpty,
  choose: StepChoose,
  schedule: StepSchedule,
  launch: StepLaunch,
  // goals_review — #2512 registers its component here.
  daily_note: StepDailyNote,
  emails: StepEmails,
};

/** Step ids with a UI implementation — the takeover feeds this into
 * `RitualContext.implementedSteps` so unregistered route steps auto-skip. */
export const IMPLEMENTED_STEP_IDS: ReadonlySet<RitualStepId> = new Set(
  Object.keys(STEP_COMPONENTS) as RitualStepId[]
);
