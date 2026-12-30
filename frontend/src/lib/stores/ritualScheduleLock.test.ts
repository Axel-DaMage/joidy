import { describe, it, expect } from 'vitest';
import { get } from 'svelte/store';
import { ritualCalendarLock } from './ritualScheduleLock';

describe('ritualCalendarLock', () => {
	it('defaults to null (normal calendar mode) and accepts a lock', () => {
		expect(get(ritualCalendarLock)).toBeNull();
		ritualCalendarLock.set({
			goals: [],
			primaryId: null,
			templates: [],
			templateNoteIds: {}
		});
		expect(get(ritualCalendarLock)).not.toBeNull();
		ritualCalendarLock.set(null);
	});
});
