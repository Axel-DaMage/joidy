// @vitest-environment node
// SPDX-FileCopyrightText: 2026 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later
import { RuleTester } from 'eslint';
import svelte from 'eslint-plugin-svelte';
import { afterAll, describe, it } from 'vitest';
import rule from './no-hardcoded-border-radius.js';

RuleTester.describe = describe;
RuleTester.it = it;
RuleTester.afterAll = afterAll;

const css = (declarations) => `<div class="a"></div>\n<style>\n.a { ${declarations} }\n</style>`;
const filename = 'Panel.svelte';
const BORDER = 'border: 1px solid var(--border);';

const valid = [
	css(`${BORDER} border-radius: var(--r);`),
	css(`${BORDER} border-radius: var(--r, 8px);`),
	css(`${BORDER} border-radius: calc(var(--r) * 0.6);`),
	css(`${BORDER} border-radius: 999px;`),
	css(`${BORDER} border-radius: 50%;`),
	css(`${BORDER} border-radius: 3px;`),
	css(`${BORDER} border-radius: 0.2em;`),
	css('border: none; border-radius: 8px;'),
	css('border: 0; border-radius: 8px;'),
	css('border-radius: 8px;'),
	'<div style="border: 1px solid red; border-radius: var(--r);"></div>',
	'<div></div>'
];

const invalid = [
	css(`${BORDER} border-radius: 8px;`),
	css(`border-radius: 0.5rem; ${BORDER}`),
	css(`${BORDER} border-radius: var(--r) 12px 0 0;`),
	css(`${BORDER} border-top-left-radius: 4px;`),
	css('border: 0.5px solid red; border-radius: 8px;'),
	css('border-left: 3px solid red; border-radius: 6px;'),
	`<div class="a"></div>\n<style>\n@media (max-width: 1px) { .a { ${BORDER} border-radius: 8px; } }\n</style>`,
	'<div style="color: {c}; border: 1px solid red; border-radius: 4px;"></div>'
];

new RuleTester({ languageOptions: { parser: svelte.configs['flat/base'].find((c) => c.languageOptions?.parser).languageOptions.parser } }).run(
	'no-hardcoded-border-radius',
	rule,
	{
		valid: valid.map((code) => ({ code, filename })),
		invalid: invalid.map((code) => ({ code, filename, errors: [{ messageId: 'hardcoded' }] }))
	}
);
