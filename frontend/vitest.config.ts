import { defineConfig } from 'vitest/config';
import { sveltekit } from '@sveltejs/kit/vite';
import pkg from './package.json' with { type: 'json' };
import { kitOptions } from './kit.options';

export default defineConfig({
	plugins: [sveltekit(kitOptions)],
	// Mirror the build-time constants from vite.config.ts so components that
	// read them (e.g. SettingsDesktop's __APP_VERSION__ fallback, #1911) work
	// under vitest too.
	define: {
		__APP_VERSION__: JSON.stringify(pkg.version),
		__GIT_SHA__: JSON.stringify('')
	},
	// Ensure Svelte resolves to the browser (client) build so that
	// `svelte.mount` is available when rendering components with
	// @testing-library/svelte in the jsdom environment.
	resolve: {
		conditions: ['browser']
	},
	test: {
		include: ['src/**/*.{test,spec}.{js,ts}', 'eslint-rules/**/*.test.js', 'scripts/**/*.test.js'],
		environment: 'jsdom',
		environmentOptions: {
			jsdom: {
				url: 'http://localhost'
			}
		},
		setupFiles: ['./vitest.setup.ts'],
		coverage: {
			provider: 'v8',
			// #2295: the floor used to measure stores+utils only — every component
			// and route test contributed zero measured coverage. The include now
			// spans components/routes too; the global floor below is the ratcheted
			// aggregate over the widened surface (measured locally 2026-12-28:
			// lines 68.6 / statements 65.4 / functions 63.6 / branches 53.8 —
			// stores+utils alone sit at ~77-82 after the new tests; per-glob
			// thresholds are per-file in vitest, so a per-directory floor isn't
			// expressible). Ratchet up only — same convention as the API floor.
			include: [
				'src/lib/stores/**',
				'src/lib/utils/**',
				'src/lib/components/**',
				'src/routes/**'
			],
			exclude: ['**/*.d.ts', '**/*.test.ts', 'src/lib/stores/index.ts'],
			thresholds: {
				lines: 60,
				functions: 55,
				statements: 58,
				branches: 48
			},
			reporter: ['text', 'html']
		}
	}
});
