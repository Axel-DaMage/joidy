import { describe, it, expect, vi } from 'vitest';
import { handleEditorKeydown, type EditorKeyContext } from './editorKeys';

function ctx(overrides: Partial<EditorKeyContext> = {}): EditorKeyContext {
	return {
		save: vi.fn(),
		undo: vi.fn(),
		redo: vi.fn(),
		togglePreview: vi.fn(),
		toggleWysiwyg: vi.fn(),
		exitZen: vi.fn(),
		zenMode: false,
		hasPrev: false,
		hasNext: false,
		prev: vi.fn(),
		next: vi.fn(),
		...overrides
	};
}

function key(opts: {
	key: string;
	ctrl?: boolean;
	meta?: boolean;
	shift?: boolean;
	alt?: boolean;
}): KeyboardEvent {
	return new KeyboardEvent('keydown', {
		key: opts.key,
		ctrlKey: opts.ctrl ?? false,
		metaKey: opts.meta ?? false,
		shiftKey: opts.shift ?? false,
		altKey: opts.alt ?? false,
		cancelable: true, // required for preventDefault() to latch defaultPrevented
		bubbles: true
	});
}

describe('handleEditorKeydown', () => {
	it('Ctrl/Cmd+S saves and prevents default', () => {
		const c = ctx();
		const e = key({ key: 's', ctrl: true });
		handleEditorKeydown(e, c);
		expect(c.save).toHaveBeenCalledTimes(1);
		expect(e.defaultPrevented).toBe(true);
	});

	it('Ctrl/Cmd+P toggles preview', () => {
		const c = ctx();
		handleEditorKeydown(key({ key: 'p', meta: true }), c);
		expect(c.togglePreview).toHaveBeenCalledTimes(1);
	});

	it('Ctrl/Cmd+Shift+V toggles wysiwyg', () => {
		const c = ctx();
		handleEditorKeydown(key({ key: 'V', ctrl: true, shift: true }), c);
		expect(c.toggleWysiwyg).toHaveBeenCalledTimes(1);
	});

	it('Ctrl+Z undoes, Ctrl+Shift+Z redoes', () => {
		const c = ctx();
		handleEditorKeydown(key({ key: 'z', ctrl: true }), c);
		expect(c.undo).toHaveBeenCalledTimes(1);
		expect(c.redo).not.toHaveBeenCalled();
		handleEditorKeydown(key({ key: 'z', ctrl: true, shift: true }), c);
		expect(c.redo).toHaveBeenCalledTimes(1);
	});

	it('Ctrl+Y redoes', () => {
		const c = ctx();
		handleEditorKeydown(key({ key: 'y', ctrl: true }), c);
		expect(c.redo).toHaveBeenCalledTimes(1);
	});

	it('Escape exits zen mode only when zenMode is on', () => {
		const zen = ctx({ zenMode: true });
		handleEditorKeydown(key({ key: 'Escape' }), zen);
		expect(zen.exitZen).toHaveBeenCalledTimes(1);

		const notZen = ctx({ zenMode: false });
		handleEditorKeydown(key({ key: 'Escape' }), notZen);
		expect(notZen.exitZen).not.toHaveBeenCalled();
	});

	it('Alt+ArrowLeft/Right navigate history only when it exists', () => {
		const c = ctx({ hasPrev: true, hasNext: false });
		handleEditorKeydown(key({ key: 'ArrowLeft', alt: true }), c);
		expect(c.prev).toHaveBeenCalledTimes(1);
		handleEditorKeydown(key({ key: 'ArrowRight', alt: true }), c);
		expect(c.next).not.toHaveBeenCalled();

		const c2 = ctx({ hasPrev: false, hasNext: true });
		handleEditorKeydown(key({ key: 'ArrowRight', alt: true }), c2);
		expect(c2.next).toHaveBeenCalledTimes(1);
	});

	it('unmodified keys do nothing', () => {
		const c = ctx();
		handleEditorKeydown(key({ key: 's' }), c);
		expect(c.save).not.toHaveBeenCalled();
	});
});
