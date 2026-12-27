// @vitest-environment node
// SPDX-FileCopyrightText: 2026 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import {
	BASELINE_PATH,
	countFromEslintJson,
	formatBaseline,
	parseBaseline,
	readBaseline,
	updateBaseline
} from './eslint-ratchet.js';

function createBuffer() {
	let output = '';
	return {
		write(chunk) {
			output += String(chunk);
		},
		toString() {
			return output;
		}
	};
}

describe('eslint-ratchet', () => {
	let tempDir = null;

	afterEach(() => {
		if (tempDir) {
			rmSync(tempDir, { recursive: true, force: true });
			tempDir = null;
		}
	});

	it('parses a baseline with comments and blank lines', () => {
		const raw = '# header\n\n  56  # inline comment\n';
		expect(parseBaseline(raw)).toBe(56);
		expect(parseBaseline('0\n')).toBe(0);
	});

	it('rejects malformed baseline contents', () => {
		expect(() => parseBaseline('# only comments\n')).toThrow(/Invalid ESLint baseline/);
		expect(() => parseBaseline('-5\n')).toThrow(/Invalid ESLint baseline/);
		expect(() => parseBaseline('abc\n')).toThrow(/Invalid ESLint baseline/);
		expect(() => parseBaseline('10\n20\n')).toThrow(/Invalid ESLint baseline/);
	});

	it('formats baseline with burn-down documentation and round-trips', () => {
		const formatted = formatBaseline(42);
		expect(formatted).toContain('npm run lint:update-baseline');
		expect(formatted).toContain('Reductions');
		expect(parseBaseline(formatted)).toBe(42);
	});

	it('counts errors and warnings from ESLint JSON output', () => {
		const json = JSON.stringify([
			{ filePath: 'a.ts', errorCount: 0, warningCount: 3 },
			{ filePath: 'b.svelte', errorCount: 1, warningCount: 2 }
		]);
		expect(countFromEslintJson(json)).toEqual({ errors: 1, warnings: 5 });
	});

	it('tightens baseline when warnings decrease', () => {
		tempDir = mkdtempSync(join(tmpdir(), 'eslint-ratchet-'));
		const baselinePath = join(tempDir, 'eslint-baseline.txt');
		writeFileSync(baselinePath, formatBaseline(56), 'utf8');

		const stdout = createBuffer();
		const stderr = createBuffer();
		const code = updateBaseline({ baselinePath, errors: 0, warnings: 40, stdout, stderr });

		expect(code).toBe(0);
		expect(stderr.toString()).toBe('');
		expect(stdout.toString()).toContain('56 -> 40');
		expect(parseBaseline(readFileSync(baselinePath, 'utf8'))).toBe(40);
	});

	it('keeps baseline unchanged when warnings match', () => {
		tempDir = mkdtempSync(join(tmpdir(), 'eslint-ratchet-'));
		const baselinePath = join(tempDir, 'eslint-baseline.txt');
		writeFileSync(baselinePath, formatBaseline(56), 'utf8');

		const stdout = createBuffer();
		const stderr = createBuffer();
		const code = updateBaseline({ baselinePath, errors: 0, warnings: 56, stdout, stderr });

		expect(code).toBe(0);
		expect(stdout.toString()).toContain('already at 56');
		expect(parseBaseline(readFileSync(baselinePath, 'utf8'))).toBe(56);
	});

	it('refuses to raise baseline when warnings increase', () => {
		tempDir = mkdtempSync(join(tmpdir(), 'eslint-ratchet-'));
		const baselinePath = join(tempDir, 'eslint-baseline.txt');
		writeFileSync(baselinePath, formatBaseline(56), 'utf8');

		const stdout = createBuffer();
		const stderr = createBuffer();
		const code = updateBaseline({ baselinePath, errors: 0, warnings: 60, stdout, stderr });

		expect(code).toBe(1);
		expect(stderr.toString()).toContain('Refusing to raise');
		expect(parseBaseline(readFileSync(baselinePath, 'utf8'))).toBe(56);
	});

	it('refuses to update baseline when ESLint errors exist', () => {
		tempDir = mkdtempSync(join(tmpdir(), 'eslint-ratchet-'));
		const baselinePath = join(tempDir, 'eslint-baseline.txt');
		writeFileSync(baselinePath, formatBaseline(56), 'utf8');

		const stdout = createBuffer();
		const stderr = createBuffer();
		const code = updateBaseline({ baselinePath, errors: 2, warnings: 40, stdout, stderr });

		expect(code).toBe(1);
		expect(stderr.toString()).toContain('2 ESLint error(s)');
		expect(parseBaseline(readFileSync(baselinePath, 'utf8'))).toBe(56);
	});

	it('checked-in frontend/eslint-baseline.txt is valid', () => {
		const baseline = readBaseline(BASELINE_PATH);
		expect(Number.isInteger(baseline)).toBe(true);
		expect(baseline).toBeGreaterThanOrEqual(0);
	});
});
