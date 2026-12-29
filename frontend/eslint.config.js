import js from '@eslint/js';
import tseslint from 'typescript-eslint';
import svelte from 'eslint-plugin-svelte';
import globals from 'globals';
import noHardcodedBorderRadius from './eslint-rules/no-hardcoded-border-radius.js';
import noHardcodedDesignValues from './eslint-rules/no-hardcoded-design-values.js';

export default tseslint.config(
	// Global ignores
	{
		ignores: ['.svelte-kit/', 'build/', 'node_modules/', 'vite.config.ts']
	},

	// Base JS recommended rules
	js.configs.recommended,

	// TypeScript recommended (type-aware rules disabled for speed/simplicity)
	...tseslint.configs.recommended,

	// Svelte plugin
	...svelte.configs['flat/recommended'],

	// eslint-plugin-svelte's base config claims *.svelte.ts/*.svelte.js rune
	// files with svelte-eslint-parser, which cannot parse TS — restore the
	// TypeScript parser for them.
	{
		files: ['**/*.svelte.ts', '**/*.svelte.js'],
		languageOptions: {
			parser: tseslint.parser,
			globals: {
				// Svelte 5 runes are ambient in .svelte.ts/.svelte.js modules
				$state: 'readonly',
				$derived: 'readonly',
				$effect: 'readonly',
				$props: 'readonly',
				$bindable: 'readonly',
				$inspect: 'readonly',
				$host: 'readonly'
			}
		}
	},

	// Configure Svelte parser to use TypeScript parser for <script lang="ts">
	// Also disable/relax TS rules that crash or error on Svelte's AST
	{
		files: ['**/*.svelte'],
		languageOptions: {
			parserOptions: {
				parser: tseslint.parser
			}
		},
		rules: {
			'@typescript-eslint/no-unused-vars': 'off',
			'@typescript-eslint/no-undef': 'off',
			'@typescript-eslint/no-explicit-any': 'warn',
			'@typescript-eslint/no-unused-expressions': 'warn'
		}
	},

	// Global settings for all files
	{
		languageOptions: {
			globals: {
				...globals.browser,
				...globals.node,
				...globals.es2022,
				// vite `define` build-time constants (declared in src/app.d.ts)
				__APP_VERSION__: 'readonly',
				__GIT_SHA__: 'readonly',
				// Type-only DOM names referenced in type positions in plain
				// .ts files (no runtime import exists for them)
				OscillatorType: 'readonly',
				NotificationPermission: 'readonly'
			}
		},
		rules: {
			// Pre-existing debt is downgraded to `'warn'` and ratcheted by
			// `eslint-baseline.txt` (`npm run lint` runs `--max-warnings=<baseline>`,
			// #2042): increases fail CI; reductions pass and can be locked in with
			// `npm run lint:update-baseline`.
			// `_`-prefixed/pure `_` names are the conventional throwaway marker
			// (e.g. `{#each items as _, i}` or `.map((_, i) => ...)`)
			'no-unused-vars': [
				'warn',
				{
					varsIgnorePattern: '^_',
					argsIgnorePattern: '^_',
					caughtErrorsIgnorePattern: '^_',
					destructuredArrayIgnorePattern: '^_'
				}
			],
			'no-undef': 'warn',
			'no-empty': 'warn',
			'no-console': 'warn',
			'no-useless-escape': 'warn',
			'no-prototype-builtins': 'warn',
			'prefer-const': 'warn',
			'no-var': 'warn',
			'object-shorthand': 'warn',
			'no-cond-assign': 'warn',
			'no-constant-condition': 'warn',
			'no-debugger': 'warn',
			'no-redeclare': 'warn',
			'no-self-assign': 'warn',
			'no-unused-labels': 'warn',
			'no-useless-catch': 'warn',
			'no-useless-assignment': 'warn',
			'no-case-declarations': 'warn'
		}
	},

	// Service worker scope globals (clients, caches, WindowClient, ...)
	{
		files: ['src/service-worker/**/*.ts'],
		languageOptions: {
			globals: {
				...globals.serviceworker
			}
		}
	},

	// TypeScript-specific relaxations
	{
		files: ['**/*.ts', '**/*.js'],
		rules: {
			'@typescript-eslint/no-unused-vars': [
				'warn',
				{
					varsIgnorePattern: '^_',
					argsIgnorePattern: '^_',
					caughtErrorsIgnorePattern: '^_',
					destructuredArrayIgnorePattern: '^_'
				}
			],
			'@typescript-eslint/no-explicit-any': 'warn',
			'@typescript-eslint/no-empty-object-type': 'warn',
			'@typescript-eslint/no-unused-expressions': 'warn',
			'@typescript-eslint/no-require-imports': 'warn',
			'@typescript-eslint/no-empty-interface': 'off',
			'@typescript-eslint/ban-ts-comment': 'warn',
			'@typescript-eslint/no-wrapper-object-types': 'warn',
			// Baselined for the CI eslint gate (#1257): fires on goto() calls
			// in plain .ts helpers (e.g. lib/utils/notesPage.ts), not only
			// inside .svelte files. Pre-existing debt stays a warning so CI
			// fails only on NEW error-severity findings — fix and tighten.
			'svelte/no-navigation-without-resolve': 'warn'
		}
	},

	// Panel Border Standard gate (#2046)
	{
		files: ['**/*.svelte'],
		plugins: {
			joidy: {
				rules: {
					'no-hardcoded-border-radius': noHardcodedBorderRadius,
					'no-hardcoded-design-values': noHardcodedDesignValues
				}
			}
		},
		rules: {
			'joidy/no-hardcoded-border-radius': 'error',
			// Design token gate (#2118): px radii on unbordered elements, hex
			// colors outside token definitions, sub-40px tap targets. 'warn' +
			// the eslint-baseline.txt ratchet pins existing debt — any NEW
			// violation pushes the warning count over the ceiling and fails CI.
			'joidy/no-hardcoded-design-values': 'warn'
		}
	},

	// UTC day-key guard (#1306, #2150): `toISOString()` is UTC, so
	// `.slice(0, 10)` / `.split('T')[0]` drift a day off the local date near
	// midnight — day bucketing must go through localDayKey(). Test fixtures
	// are exempt: they build fake UTC payloads on purpose.
	{
		files: ['src/**/*.{ts,js,svelte}'],
		ignores: ['**/*.test.*', '**/*.spec.*'],
		rules: {
			'no-restricted-syntax': [
				'error',
				{
					selector:
						"CallExpression[callee.object.callee.property.name='toISOString'][callee.property.name='slice'][arguments.0.value=0][arguments.1.value=10]",
					message:
						'toISOString().slice(0, 10) yields the UTC day — use localDayKey() from $lib/utils/date (#1306, #2150).'
				},
				{
					selector:
						"CallExpression[callee.object.callee.property.name='toISOString'][callee.property.name='split'][arguments.0.value='T']",
					message:
						"toISOString().split('T')[0] yields the UTC day — use localDayKey() from $lib/utils/date (#1306, #2150)."
				}
			]
		}
	},

	// UTC day-key guard (#1306, #2150): `toISOString()` is UTC, so
	// `.slice(0, 10)` / `.split('T')[0]` drift a day off the local date near
	// midnight — day bucketing must go through localDayKey(). Test fixtures
	// are exempt: they build fake UTC payloads on purpose.
	{
		files: ['src/**/*.{ts,js,svelte}'],
		ignores: ['**/*.test.*', '**/*.spec.*'],
		rules: {
			'no-restricted-syntax': [
				'error',
				{
					selector:
						"CallExpression[callee.object.callee.property.name='toISOString'][callee.property.name='slice'][arguments.0.value=0][arguments.1.value=10]",
					message:
						'toISOString().slice(0, 10) yields the UTC day — use localDayKey() from $lib/utils/date (#1306, #2150).'
				},
				{
					selector:
						"CallExpression[callee.object.callee.property.name='toISOString'][callee.property.name='split'][arguments.0.value='T']",
					message:
						"toISOString().split('T')[0] yields the UTC day — use localDayKey() from $lib/utils/date (#1306, #2150)."
				}
			]
		}
	},

	// Svelte-specific relaxations
	{
		files: ['**/*.svelte'],
		rules: {
			'svelte/no-at-html-tags': 'warn',
			'svelte/no-inner-declarations': 'warn',
			'svelte/no-unused-svelte-ignore': 'warn',
			'svelte/no-target-blank': 'warn',
			'svelte/valid-compile': 'warn',
			'svelte/require-each-key': 'warn',
			'svelte/no-navigation-without-resolve': 'warn',
			'svelte/prefer-svelte-reactivity': 'warn',
			'svelte/infinite-reactive-loop': 'warn',
			'svelte/no-reactive-reassign': 'warn',
			'svelte/no-immutable-reactive-statements': 'warn',
			// Baselined for the CI eslint gate (#1257): existing violations in
			// GoalEditor.svelte and ShareAchievementModal.svelte stay warnings
			// so the gate fails only on NEW error-severity findings.
			'svelte/prefer-writable-derived': 'warn',
			'svelte/no-useless-children-snippet': 'warn'
		}
	}
);
