import { describe, it, expect, beforeEach, vi } from 'vitest';
import { get } from 'svelte/store';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

import { locale, setLocale, getLocale } from './locale';

describe('locale store', () => {
	beforeEach(() => localStorage.clear());

	it('defaults to es-CL when nothing is stored (#560)', () => {
		expect(getLocale()).toBe('es-CL');
	});

	it('setLocale updates the store and persists the override', () => {
		setLocale('en');
		expect(get(locale)).toBe('en');
		expect(localStorage.getItem('joidy:locale')).toBe('en');
	});

	it('setLocale keeps <html lang> in sync (WCAG 3.1.1, #1269)', () => {
		setLocale('en');
		expect(document.documentElement.lang).toBe('en');
		setLocale('es-CL');
	});

	it('getLocale reads the store value synchronously', () => {
		setLocale('en');
		expect(getLocale()).toBe('en');
	});
});
