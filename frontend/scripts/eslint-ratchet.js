#!/usr/bin/env node
// SPDX-FileCopyrightText: 2026 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * ESLint warning-count ratchet (#2042) — mirrors scripts/check_quality_baselines.py.
 *
 * Reads the maximum allowed warning count from `frontend/eslint-baseline.txt`
 * and runs ESLint with `--max-warnings=<baseline>`:
 *   - Warnings > baseline: fails CI (blocks new debt).
 *   - Warnings <= baseline: passes CI (never blocks warning reductions).
 *
 * Usage:
 *   node scripts/eslint-ratchet.js             # run eslint with --max-warnings
 *   node scripts/eslint-ratchet.js --update    # tighten eslint-baseline.txt after fixing warnings
 */

import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url));
export const FRONTEND_DIR = resolve(SCRIPT_DIR, '..');
export const BASELINE_PATH = resolve(FRONTEND_DIR, 'eslint-baseline.txt');
const ESLINT_BIN = resolve(FRONTEND_DIR, 'node_modules', 'eslint', 'bin', 'eslint.js');

export const BASELINE_HEADER = `# SPDX-FileCopyrightText: 2026 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# ESLint warning baseline (#2042) — the ratchet ceiling.
#
# Maximum number of ESLint warnings allowed by \`npm run lint\`
# (\`eslint . --max-warnings=<baseline>\`). Pre-existing findings in
# frontend/eslint.config.js are downgraded to \`'warn'\` so CI fails on NEW
# error-severity violations; this ratchet pins the warning count so debt
# cannot grow invisibly while it is burned down toward 0.
#
# Policy:
#   - Increases (> baseline): FAIL CI — fix the new warnings instead of
#     raising the number.
#   - Reductions (< baseline): PASS CI (never blocks burn-down).
#
# After fixing warnings, tighten this baseline to lock in the progress:
#     cd frontend && npm run lint:update-baseline
`;

/**
 * Parse a single non-negative integer from the baseline file content.
 */
export function parseBaseline(content) {
	const values = content
		.split(/\r?\n/u)
		.map((line) => line.split('#', 1)[0].trim())
		.filter((line) => line.length > 0);

	if (values.length !== 1 || !/^\d+$/u.test(values[0])) {
		throw new Error(
			`Invalid ESLint baseline: expected a single non-negative integer, got ${JSON.stringify(values)}`
		);
	}

	return Number.parseInt(values[0], 10);
}

export function formatBaseline(count) {
	if (!Number.isInteger(count) || count < 0) {
		throw new Error(`Invalid baseline count: ${count}`);
	}
	return `${BASELINE_HEADER}${count}\n`;
}

export function readBaseline(baselinePath = BASELINE_PATH) {
	return parseBaseline(readFileSync(baselinePath, 'utf8'));
}

export function countFromEslintJson(rawJson) {
	const results = JSON.parse(rawJson);
	let errors = 0;
	let warnings = 0;
	for (const file of results) {
		errors += file.errorCount ?? 0;
		warnings += file.warningCount ?? 0;
	}
	return { errors, warnings };
}

export function updateBaseline({
	baselinePath = BASELINE_PATH,
	errors,
	warnings,
	stdout = process.stdout,
	stderr = process.stderr
}) {
	if (errors > 0) {
		stderr.write(
			`Cannot update eslint-baseline.txt while ${errors} ESLint error(s) exist — fix errors first.\n`
		);
		return 1;
	}

	const current = readBaseline(baselinePath);
	if (warnings > current) {
		stderr.write(
			`Refusing to raise ESLint warning baseline from ${current} to ${warnings} — the ratchet only tightens.\n` +
				`Fix the ${warnings - current} new warning(s) instead.\n`
		);
		return 1;
	}

	writeFileSync(baselinePath, formatBaseline(warnings), 'utf8');
	if (warnings < current) {
		stdout.write(`Updated frontend/eslint-baseline.txt: ${current} -> ${warnings} warnings.\n`);
	} else {
		stdout.write(`frontend/eslint-baseline.txt already at ${warnings} warnings.\n`);
	}
	return 0;
}

function runCheck(extraArgs) {
	const baseline = readBaseline();
	const result = spawnSync(
		process.execPath,
		[ESLINT_BIN, '.', '--max-warnings', String(baseline), ...extraArgs],
		{ cwd: FRONTEND_DIR, stdio: 'inherit' }
	);

	if (result.error) {
		process.stderr.write(`Failed to run ESLint: ${result.error.message}\n`);
		return 1;
	}

	const exitCode = result.status ?? 1;
	if (exitCode !== 0) {
		process.stderr.write(
			`\nESLint failed (warning baseline: ${baseline} in frontend/eslint-baseline.txt — ` +
				`increases fail CI; reductions are welcome).\n`
		);
	}
	return exitCode;
}

function runUpdate() {
	const result = spawnSync(process.execPath, [ESLINT_BIN, '.', '--format', 'json'], {
		cwd: FRONTEND_DIR,
		encoding: 'utf8',
		maxBuffer: 50 * 1024 * 1024
	});

	if (result.error) {
		process.stderr.write(`Failed to run ESLint: ${result.error.message}\n`);
		return 1;
	}

	if (!result.stdout.trim()) {
		if (result.stderr) {
			process.stderr.write(result.stderr);
		}
		process.stderr.write('ESLint produced no JSON output.\n');
		return result.status ?? 1;
	}

	const { errors, warnings } = countFromEslintJson(result.stdout);
	return updateBaseline({ errors, warnings });
}

function main(argv = process.argv.slice(2)) {
	if (argv.includes('--update')) {
		return runUpdate();
	}
	return runCheck(argv);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
	process.exit(main());
}
