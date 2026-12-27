// @vitest-environment node
// SPDX-FileCopyrightText: 2026 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later
import { RuleTester } from 'eslint';
import svelte from 'eslint-plugin-svelte';
import { afterAll, describe, it } from 'vitest';
import rule from './no-hardcoded-design-values.js';

RuleTester.describe = describe;
RuleTester.it = it;
RuleTester.afterAll = afterAll;

const css = (declarations, selector = '.a') => `<div class="a"></div>\n<style>\n${selector} { ${declarations} }\n</style>`;
const filename = 'Panel.svelte';
const BORDER = 'border: 1px solid var(--border);';

const valid = [
	// radius on unbordered elements: tokens, pills, hairlines, %, em allowed
	css('border-radius: var(--r);'),
	css('border-radius: var(--r, 8px);'),
	css('border-radius: 999px;'),
	css('border-radius: 50%;'),
	css('border-radius: 3px;'),
	css('border-radius: 0.2em;'),
	// bordered elements are owned by joidy/no-hardcoded-border-radius
	css(`${BORDER} border-radius: 8px;`),
	// hex colors: tokens, custom-property definitions, var() fallbacks, url()
	css('color: var(--fg);'),
	css('--accent: #c8a96e; color: var(--accent);'),
	css('background: var(--surface, #222);'),
	css('fill: url(#g);'),
	css('color: inherit;'),
	// tap floor: 40px+ fine, non-interactive targets skipped, tokens skipped
	css('height: 24px;', '.card'),
	css('width: var(--icon);', 'button'),
	css('height: 100%;', 'button'),
	css('width: 20px;', '.wrapper button svg'),
	'<div style="color: var(--fg); border-radius: var(--r);"></div>',
	'<button style="height: 48px;"></button>',
	'<div style="height: 24px;"></div>',
	'<div></div>'
];

const invalid = [
	// radius without a border
	{ code: css('border-radius: 8px; overflow: hidden;'), errors: [{ messageId: 'hardcodedRadius' }] },
	{ code: css('border-top-left-radius: 0.5rem;'), errors: [{ messageId: 'hardcodedRadius' }] },
	{ code: '<div style="overflow: hidden; border-radius: 4px;"></div>', errors: [{ messageId: 'hardcodedRadius' }] },
	// hex colors
	{ code: css('color: #c8a96e;'), errors: [{ messageId: 'hardcodedHex' }] },
	{ code: css('background: #fff;'), errors: [{ messageId: 'hardcodedHex' }] },
	{ code: css('box-shadow: 0 1px 3px #00000080;'), errors: [{ messageId: 'hardcodedHex' }] },
	{ code: css(`${BORDER.replace('var(--border)', '#333')} border-radius: var(--r);`), errors: [{ messageId: 'hardcodedHex' }] },
	{ code: '<div style="color: #ff0000;"></div>', errors: [{ messageId: 'hardcodedHex' }] },
	// tap target floor on interactive targets
	{ code: css('width: 24px; height: 24px;', 'button.primary'), errors: [{ messageId: 'tapTarget' }, { messageId: 'tapTarget' }] },
	{ code: css('height: 2rem;', 'a.nav-link'), errors: [{ messageId: 'tapTarget' }] },
	{ code: css('min-height: 30px;', '.x [role="button"]'), errors: [{ messageId: 'tapTarget' }] },
	{ code: css('height: 36px;', '.row > input[type="checkbox"]'), errors: [{ messageId: 'tapTarget' }] },
	{ code: '<button style="width: 20px; height: 20px;"></button>', errors: [{ messageId: 'tapTarget' }, { messageId: 'tapTarget' }] },
	{ code: '<div role="button" style="height: 16px;"></div>', errors: [{ messageId: 'tapTarget' }] }
];

new RuleTester({ languageOptions: { parser: svelte.configs['flat/base'].find((c) => c.languageOptions?.parser).languageOptions.parser } }).run(
	'no-hardcoded-design-values',
	rule,
	{
		valid: valid.map((code) => ({ code, filename })),
		invalid
	}
);
