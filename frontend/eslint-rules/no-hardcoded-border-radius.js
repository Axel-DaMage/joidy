// SPDX-FileCopyrightText: 2026 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

// Panel Border Standard (AGENTS.md, #2046): bordered elements take their radius
// from a design token, `var(--r)` for panels and cards.
// Allowed on purpose: hairlines (<= 3px), pills (>= 99px), percentages and `em`
// radii that scale with the font (clock faces).

/** @typedef {{ prop: string, value: string }} Declaration */

const RADIUS_PROP = /^border-(?:(?:top|bottom)-(?:left|right)-|(?:start|end)-(?:start|end)-)?radius$/;
const BORDER_PROP = /^border(?:-(?:top|right|bottom|left|block|inline)(?:-(?:start|end))?)?$/;
const HAIRLINE_MAX_PX = 3;
const PILL_MIN_PX = 99;
const REM_PX = 16;

/** @param {string} value */
function stripVars(value) {
	let previous;
	do {
		previous = value;
		value = value.replace(/var\([^()]*\)/g, '');
	} while (value !== previous);
	return value;
}

/** @param {string} value */
function isHardcodedRadius(value) {
	return [...stripVars(value).matchAll(/(\d*\.?\d+)(px|rem)\b/gi)].some(([, size, unit]) => {
		const px = Number(size) * (unit.toLowerCase() === 'rem' ? REM_PX : 1);
		return px > HAIRLINE_MAX_PX && px < PILL_MIN_PX;
	});
}

/**
 * @template {Declaration} T
 * @param {T[]} declarations
 */
function findViolations(declarations) {
	const bordered = declarations.some(
		({ prop, value }) => BORDER_PROP.test(prop) && !/^(?:none|0(?:px)?)(?![\w.])/.test(value.trim())
	);
	if (!bordered) return [];
	return declarations.filter(({ prop, value }) => RADIUS_PROP.test(prop) && isHardcodedRadius(value));
}

/** @param {string} text */
function parseInlineStyle(text) {
	return text.split(';').flatMap((declaration) => {
		const colon = declaration.indexOf(':');
		if (colon === -1) return [];
		return [{ prop: declaration.slice(0, colon).trim(), value: declaration.slice(colon + 1).trim() }];
	});
}

/** @type {import('eslint').Rule.RuleModule} */
export default {
	meta: {
		type: 'problem',
		docs: { description: 'disallow hardcoded border-radius values on bordered elements' },
		schema: [],
		messages: {
			hardcoded:
				'Hardcoded border-radius "{{value}}" on a bordered element: use var(--r) (Panel Border Standard, AGENTS.md).'
		}
	},
	create(context) {
		const { sourceCode } = context;
		const services = sourceCode.parserServices;
		if (!services.isSvelte) return {};

		return {
			'Program:exit'() {
				const style = services.getStyleContext();
				if (style.status !== 'success') return;
				style.sourceAst.walkRules((/** @type {import('postcss').Rule} */ rule) => {
					const declarations = rule.nodes.filter((node) => node.type === 'decl');
					for (const declaration of findViolations(declarations)) {
						context.report({
							loc: services.styleNodeLoc(declaration),
							messageId: 'hardcoded',
							data: { value: declaration.value }
						});
					}
				});
			},
			/** @param {any} node */
			SvelteAttribute(node) {
				/** @type {import('svelte-eslint-parser').AST.SvelteAttribute} */
				const attribute = node;
				if (attribute.key.name !== 'style') return;
				const text = attribute.value.map((part) => sourceCode.text.slice(...part.range)).join('');
				for (const { value } of findViolations(parseInlineStyle(text))) {
					context.report({ node, messageId: 'hardcoded', data: { value } });
				}
			}
		};
	}
};
