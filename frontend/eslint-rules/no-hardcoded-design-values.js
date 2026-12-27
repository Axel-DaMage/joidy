// SPDX-FileCopyrightText: 2026 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

// Design token gate (#2118): the hardcoded-value classes that keep coming back
// as manual sweep issues (#2046 px radii, #2051 hex colors, #2055 sub-40px tap
// targets) are lint-gated so reintroduction fails `npm run lint`.
//
// What it flags, in `.svelte` `<style>` blocks and literal `style=""`:
//   - `border-radius: <N>px` without a token — must use var(--r). Only fires
//     on elements WITHOUT a border: bordered elements are already covered
//     (at error severity) by joidy/no-hardcoded-border-radius, so reporting
//     here would double-report. Same allowances: hairlines (<= 3px), pills
//     (>= 99px), %, em and var() values.
//   - Hex color literals (`#rgb`/`#rgba`/`#rrggbb`/`#rrggbbaa`) anywhere in a
//     declaration value — must use var(--*). Custom-property declarations
//     (`--x: #fff`) are token definitions and allowed, as are var()
//     fallbacks (`var(--c, #fff)`) and `url(#id)` fragment references.
//   - width/height/min-width/min-height below the 40px tap-target floor on
//     interactive elements (button/a/input/select/textarea/summary/label,
//     [role=button|tab|switch|checkbox|radio|link|menuitem], [type=...],
//     [tabindex], [contenteditable]).
//
// Severity is 'warn' in eslint.config.js and pre-existing debt is pinned by
// the eslint-baseline.txt ratchet: new violations push the warning count
// over the ceiling and fail CI.

/** @typedef {{ prop: string, value: string }} Declaration */

const RADIUS_PROP = /^border-(?:(?:top|bottom)-(?:left|right)-|(?:start|end)-(?:start|end)-)?radius$/;
const BORDER_PROP = /^border(?:-(?:top|right|bottom|left|block|inline)(?:-(?:start|end))?)?$/;
const CUSTOM_PROP = /^--/;
const SIZE_PROP = /^(?:min-)?(?:width|height)$/;
const HEX_RE = /#(?:[0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3,4})\b/i;
const HAIRLINE_MAX_PX = 3;
const PILL_MIN_PX = 99;
const TAP_FLOOR_PX = 40;
const REM_PX = 16;

// Rightmost-compound test for interactive selectors. Only real interactive
// element names and explicit affordance attributes count — class-name
// heuristics (.btn, .button) false-positive on wrappers like .button-group.
const INTERACTIVE_TAG = /^(?:button|a|input|select|textarea|summary|label)(?:[.:#[:]|$)/;
const INTERACTIVE_ATTR =
	/\[(?:role\s*=\s*['"](?:button|tab|switch|checkbox|radio|link|menuitem|option|slider|spinbutton)['"]|type\s*=\s*['"](?:button|submit|reset|checkbox|radio|range)['"]|tabindex|contenteditable)/;

/** @param {string} value */
function stripVars(value) {
	let previous;
	do {
		previous = value;
		value = value.replace(/var\([^()]*\)/g, '');
	} while (value !== previous);
	return value;
}

/** @param {string} value — px/rem lengths present after var()/url() removal */
function pxLengths(value) {
	const stripped = stripVars(value).replace(/url\([^)]*\)/gi, '');
	return [...stripped.matchAll(/(\d*\.?\d+)(px|rem)\b/gi)].map(
		([, size, unit]) => Number(size) * (unit.toLowerCase() === 'rem' ? REM_PX : 1)
	);
}

/** @param {string} value */
function isHardcodedRadius(value) {
	return pxLengths(value).some((px) => px > HAIRLINE_MAX_PX && px < PILL_MIN_PX);
}

/** @param {string} value */
function hasHexColor(value) {
	return HEX_RE.test(stripVars(value).replace(/url\([^)]*\)/gi, ''));
}

/** @param {string} value */
function belowTapFloor(value) {
	return pxLengths(value).some((px) => px > 0 && px < TAP_FLOOR_PX);
}

/**
 * Does a CSS selector chain end on an interactive element? Only the
 * rightmost compound of each selector is inspected — `.modal button svg`
 * targets the icon, not the button.
 * @param {string} selector
 */
function targetsInteractiveElement(selector) {
	const rightmost = selector.trim().split(/\s*[>+~]\s*|\s+/).pop() ?? '';
	return INTERACTIVE_TAG.test(rightmost) || INTERACTIVE_ATTR.test(rightmost);
}

/**
 * @template {Declaration} T
 * @param {T[]} declarations
 * @param {boolean} interactive — whether the target is an interactive element
 */
function findViolations(declarations, interactive) {
	const violations = [];
	// Bordered elements belong to joidy/no-hardcoded-border-radius — skip
	// radius reporting here so one decl never gets two findings.
	const bordered = declarations.some(
		({ prop, value }) => BORDER_PROP.test(prop) && !/^(?:none|0(?:px)?)(?![\w.])/.test(value.trim())
	);
	for (const { prop, value } of declarations) {
		if (CUSTOM_PROP.test(prop)) continue; // token definition, not a usage
		if (RADIUS_PROP.test(prop) && !bordered && isHardcodedRadius(value)) {
			violations.push({ prop, value, messageId: 'hardcodedRadius' });
		}
		if (hasHexColor(value)) {
			violations.push({ prop, value, messageId: 'hardcodedHex' });
		}
		if (interactive && SIZE_PROP.test(prop) && belowTapFloor(value)) {
			violations.push({ prop, value, messageId: 'tapTarget' });
		}
	}
	return violations;
}

/** @param {string} text */
function parseInlineStyle(text) {
	return text.split(';').flatMap((declaration) => {
		const colon = declaration.indexOf(':');
		if (colon === -1) return [];
		return [{ prop: declaration.slice(0, colon).trim(), value: declaration.slice(colon + 1).trim() }];
	});
}

const INTERACTIVE_TAGS = new Set(['button', 'a', 'input', 'select', 'textarea', 'summary', 'label']);

/**
 * Is the element carrying this attribute interactive? Considers the tag
 * name plus sibling affordance attributes so `<div role="button">` and
 * `<span tabindex="0">` count the same as the CSS-selector check.
 * @param {any} attribute
 */
function isInteractiveAttributeTarget(attribute) {
	const tag = attribute.parent;
	const element = tag?.parent;
	// element.name is a SvelteName node ({ type: 'SvelteName', name: 'button' })
	const tagName =
		typeof element?.name === 'string' ? element.name : element?.name?.name;
	if (element?.type !== 'SvelteElement' || typeof tagName !== 'string') return false;
	if (INTERACTIVE_TAGS.has(tagName)) return true;
	const attributes = Array.isArray(tag.attributes) ? tag.attributes : [];
	return attributes.some((/** @type {any} */ attr) => {
		if (attr?.type !== 'SvelteAttribute') return false;
		const name = attr.key?.name;
		if (name === 'tabindex' || name === 'contenteditable') return true;
		if (name !== 'role' && name !== 'type') return false;
		const literal = attr.value?.find?.((/** @type {any} */ part) => part?.type === 'SvelteLiteral');
		const value = typeof literal?.value === 'string' ? literal.value : '';
		return (
			(name === 'role' &&
				/^(?:button|tab|switch|checkbox|radio|link|menuitem|option|slider|spinbutton)$/.test(value)) ||
			(name === 'type' && /^(?:button|submit|reset|checkbox|radio|range)$/.test(value))
		);
	});
}

/** @type {import('eslint').Rule.RuleModule} */
export default {
	meta: {
		type: 'problem',
		docs: { description: 'disallow hardcoded design values bypassing the token system' },
		schema: [],
		messages: {
			hardcodedRadius:
				'Hardcoded border-radius "{{value}}": use var(--r) (design token gate, #2118).',
			hardcodedHex:
				'Hardcoded hex color "{{value}}": use a var(--*) design token instead of bypassing the theme system (#2118).',
			tapTarget:
				'Interactive element sized "{{value}}" below the 40px tap-target floor (#2055, #2118).'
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
					const interactive = rule.selectors.some(targetsInteractiveElement);
					const declarations = rule.nodes.filter((node) => node.type === 'decl');
					for (const violation of findViolations(declarations, interactive)) {
						context.report({
							loc: services.styleNodeLoc(violation),
							messageId: violation.messageId,
							data: { value: violation.value }
						});
					}
				});
			},
			/** @param {any} node */
			SvelteAttribute(node) {
				/** @type {import('svelte-eslint-parser').AST.SvelteAttribute} */
				const attribute = node;
				if (attribute.key.name !== 'style') return;
				const interactive = isInteractiveAttributeTarget(attribute);
				const text = attribute.value.map((part) => sourceCode.text.slice(...part.range)).join('');
				for (const violation of findViolations(parseInlineStyle(text), interactive)) {
					context.report({ node, messageId: violation.messageId, data: { value: violation.value } });
				}
			}
		};
	}
};
