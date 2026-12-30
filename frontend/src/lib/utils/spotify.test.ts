import { describe, it, expect, beforeEach, vi } from 'vitest';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

import {
	getSpotifyTokenOverride,
	setSpotifyTokenOverride,
	clearSpotifyTokenOverride,
	spotifyErrorStatus,
	formatDuration
} from './spotify';

describe('spotify token override (localStorage only)', () => {
	beforeEach(() => localStorage.clear());

	it('round-trips a trimmed token', () => {
		expect(getSpotifyTokenOverride()).toBe('');
		setSpotifyTokenOverride('  abc123  ');
		expect(getSpotifyTokenOverride()).toBe('abc123');
		expect(localStorage.getItem('joidy_spotify_token')).toBe('abc123');
	});

	it('an empty token clears the stored value', () => {
		setSpotifyTokenOverride('abc');
		setSpotifyTokenOverride('   ');
		expect(getSpotifyTokenOverride()).toBe('');
		expect(localStorage.getItem('joidy_spotify_token')).toBeNull();
	});

	it('clearSpotifyTokenOverride removes the key', () => {
		setSpotifyTokenOverride('abc');
		clearSpotifyTokenOverride();
		expect(getSpotifyTokenOverride()).toBe('');
	});
});

describe('spotifyErrorStatus', () => {
	it('reads a numeric .status first', () => {
		expect(spotifyErrorStatus({ status: 401 })).toBe(401);
	});

	it('falls back to the "→ NNN:" message shape', () => {
		expect(spotifyErrorStatus(new Error('request failed → 403: forbidden'))).toBe(403);
	});

	it('returns null for unknown shapes', () => {
		expect(spotifyErrorStatus(null)).toBeNull();
		expect(spotifyErrorStatus(new Error('nope'))).toBeNull();
		expect(spotifyErrorStatus({ status: '401' })).toBeNull();
	});
});

describe('formatDuration', () => {
	it('formats m:ss', () => {
		expect(formatDuration(0)).toBe('0:00');
		expect(formatDuration(61_000)).toBe('1:01');
		expect(formatDuration(9_999)).toBe('0:09');
	});

	it('formats h:mm:ss past one hour', () => {
		expect(formatDuration(3_661_000)).toBe('1:01:01');
	});

	it('guards null/NaN/negative input', () => {
		expect(formatDuration(null)).toBe('0:00');
		expect(formatDuration(undefined)).toBe('0:00');
		expect(formatDuration(Number.NaN)).toBe('0:00');
		expect(formatDuration(-5)).toBe('0:00');
	});
});
