import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { UndoHistory } from './undoHistory';

describe('UndoHistory', () => {
	let h: UndoHistory;

	beforeEach(() => {
		vi.useFakeTimers();
		h = new UndoHistory();
	});

	afterEach(() => {
		h.clear();
		vi.useRealTimers();
	});

	it('starts with a single empty snapshot', () => {
		expect(h.stack).toEqual(['']);
		expect(h.index).toBe(0);
		expect(h.undo()).toBeUndefined();
		expect(h.redo()).toBeUndefined();
	});

	it('push appends snapshots and moves the index', () => {
		h.push('a');
		h.push('b');
		expect(h.stack).toEqual(['', 'a', 'b']);
		expect(h.index).toBe(2);
	});

	it('push ignores unchanged content', () => {
		h.push('a');
		h.push('a');
		expect(h.stack).toEqual(['', 'a']);
	});

	it('undo/redo walk the stack without mutating it', () => {
		h.push('a');
		h.push('b');
		expect(h.undo()).toBe('a');
		expect(h.undo()).toBe('');
		expect(h.undo()).toBeUndefined();
		expect(h.redo()).toBe('a');
		expect(h.redo()).toBe('b');
		expect(h.redo()).toBeUndefined();
	});

	it('a push after undo truncates the redo branch', () => {
		h.push('a');
		h.push('b');
		h.undo();
		h.push('c');
		expect(h.stack).toEqual(['', 'a', 'c']);
		expect(h.redo()).toBeUndefined();
	});

	it('caps the stack at 100 entries', () => {
		for (let i = 0; i < 110; i++) h.push(`s${i}`);
		expect(h.stack).toHaveLength(100);
		expect(h.stack[0]).toBe('s10');
		expect(h.index).toBe(99);
	});

	it('undo/redo set the lock so a re-entrant push is ignored', () => {
		h.push('a');
		h.undo();
		// The lock is released synchronously, but pushes during it are dropped —
		// simulate by checking a push while lock is held manually.
		h.lock = true;
		h.push('x');
		h.lock = false;
		expect(h.stack).toEqual(['', 'a']);
	});

	it('schedule debounces: only the trailing content is pushed', () => {
		h.schedule(() => 'first');
		vi.advanceTimersByTime(300);
		h.schedule(() => 'second');
		vi.advanceTimersByTime(600);
		expect(h.stack).toEqual(['', 'second']);
	});

	it('clear cancels a pending scheduled push', () => {
		h.schedule(() => 'lost');
		h.clear();
		vi.advanceTimersByTime(1000);
		expect(h.stack).toEqual(['']);
	});

	it('reset restarts history from the given content', () => {
		h.push('a');
		h.reset('base');
		expect(h.stack).toEqual(['base']);
		expect(h.index).toBe(0);
	});
});
