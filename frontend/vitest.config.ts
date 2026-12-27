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
			include: ['src/lib/stores/**', 'src/lib/utils/**'],
			exclude: ['**/*.d.ts', '**/*.test.ts', 'src/lib/stores/index.ts'],
			thresholds: {
				lines: 25,
				functions: 25,
				statements: 24,
				branches: 20
			},
			reporter: ['text', 'html']
		}
	}
});
