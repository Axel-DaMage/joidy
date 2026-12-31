import { describe, it, expect, vi } from 'vitest';
import { get } from 'svelte/store';
import {
	registerEditorActions,
	editorActionsActive,
	dispatchEditorCommand,
	isEditorCommandAvailable,
} from './editorActions';

describe('editorActions registry (#2558)', () => {
	it('is inactive with no handle registered', () => {
		expect(get(editorActionsActive)).toBe(false);
		expect(isEditorCommandAvailable('editor.save')).toBe(false);
		// Dispatch is a safe no-op.
		dispatchEditorCommand('editor.save');
	});

	it('routes commands to the registered handle', () => {
		const dispatch = vi.fn();
		const unregister = registerEditorActions({ dispatch });
		expect(get(editorActionsActive)).toBe(true);

		dispatchEditorCommand('editor.toggleZen');
		expect(dispatch).toHaveBeenCalledWith('editor.toggleZen');

		unregister();
		expect(get(editorActionsActive)).toBe(false);
	});

	it('honours the isAvailable gate', () => {
		const dispatch = vi.fn();
		const unregister = registerEditorActions({
			dispatch,
			isAvailable: (id) => id !== 'editor.delete',
		});

		expect(isEditorCommandAvailable('editor.delete')).toBe(false);
		expect(isEditorCommandAvailable('editor.save')).toBe(true);
		dispatchEditorCommand('editor.delete');
		expect(dispatch).not.toHaveBeenCalled();
		dispatchEditorCommand('editor.save');
		expect(dispatch).toHaveBeenCalledWith('editor.save');

		unregister();
	});

	it('a stale unregister does not clear a newer handle', () => {
		const first = { dispatch: vi.fn() };
		const second = { dispatch: vi.fn() };
		const un1 = registerEditorActions(first);
		registerEditorActions(second);
		un1(); // stale cleanup — must not wipe the newer registration
		dispatchEditorCommand('editor.save');
		expect(second.dispatch).toHaveBeenCalledTimes(1);
		expect(first.dispatch).not.toHaveBeenCalled();
	});
});
