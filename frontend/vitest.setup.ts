// Vitest setup: jsdom 29 does not expose `localStorage` on the global scope by
// default (only `sessionStorage`). Several stores read/write localStorage at
// module load time, so we install an in-memory polyfill before any test runs.
class MemoryStorage implements Storage {
	private store = new Map<string, string>();
	get length() {
		return this.store.size;
	}
	clear() {
		this.store.clear();
	}
	getItem(key: string): string | null {
		return this.store.has(key) ? this.store.get(key)! : null;
	}
	key(index: number): string | null {
		return Array.from(this.store.keys())[index] ?? null;
	}
	removeItem(key: string) {
		this.store.delete(key);
	}
	setItem(key: string, value: string) {
		this.store.set(key, String(value));
	}
}

// Node 22+ exposes `localStorage` on globalThis as a lazy getter that prints an
// ExperimentalWarning when *read*. We must not read the global to detect it —
// `getOwnPropertyDescriptor` inspects the property without invoking the getter.
// jsdom defines storage as a data property, Node's stub as a getter.
const isMissingOrNodeStub = (name: 'localStorage' | 'sessionStorage') => {
	const desc = Object.getOwnPropertyDescriptor(globalThis, name);
	return !desc || typeof desc.get === 'function';
};

if (isMissingOrNodeStub('localStorage')) {
	Object.defineProperty(globalThis, 'localStorage', {
		value: new MemoryStorage(),
		configurable: true,
		writable: true
	});
}

if (isMissingOrNodeStub('sessionStorage')) {
	Object.defineProperty(globalThis, 'sessionStorage', {
		value: new MemoryStorage(),
		configurable: true,
		writable: true
	});
}

// jsdom does not implement the Web Animations API. Svelte 5 transitions call
// `element.animate(keyframes, { fill: 'forwards' })` and wait for `onfinish`
// before running the animation or detaching an outro'd node (internal
// transitions.js). Stub it with an Animation that finishes on the next
// microtask, so `transition:` elements really leave the DOM when closed.
if (typeof Element !== 'undefined' && !Element.prototype.animate) {
	Element.prototype.animate = function () {
		let onfinish: (() => void) | null = null;
		return {
			get onfinish() {
				return onfinish;
			},
			set onfinish(handler) {
				onfinish = handler;
				queueMicrotask(() => {
					if (onfinish === handler) handler?.();
				});
			},
			oncancel: null,
			currentTime: 0,
			cancel() {
				onfinish = null;
			},
			finish() {},
			pause() {},
			play() {},
			reverse() {},
			finished: Promise.resolve(this as unknown as Animation),
			ready: Promise.resolve(this as unknown as Animation),
			playState: 'finished'
		} as unknown as Animation;
	};
}

// jsdom has no layout, so it ships no ResizeObserver either; an inert one lets
// components that measure themselves mount.
globalThis.ResizeObserver ??= class {
	observe() {}
	unobserve() {}
	disconnect() {}
};

// Kit 3's generated dev env module reads `globalThis.__sveltekit_dev.env` — a
// global the dev server installs but vitest never does. Seed it so modules
// importing `$app/env/public` (e.g. lib/api.ts → PUBLIC_API_PORT, #1487) get
// `undefined` and fall back to the VITE_API_URL/host:8000 resolution order.
(globalThis as Record<string, unknown>).__sveltekit_dev ??= { env: {} };

// Initialize svelte-i18n for component tests. `initI18n()` is normally called
// from the root layout, but component tests render components directly without
// mounting it, so any component using `$t()` would throw "Cannot format a
// message without first setting the initial locale" (#618).
//
// This must be a dynamic import: static `import` statements are hoisted above
// the localStorage polyfill above, and `stores/locale` reads localStorage at
// module-evaluation time via `detectLocale()`.
const { initI18n } = await import('./src/lib/i18n');
initI18n();
