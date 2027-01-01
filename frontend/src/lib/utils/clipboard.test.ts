import { describe, it, expect, afterEach, vi } from 'vitest';
import { copyToClipboard } from './clipboard';

describe('copyToClipboard', () => {
	afterEach(() => {
		vi.unstubAllGlobals();
		vi.restoreAllMocks();
	});

	it('uses navigator.clipboard.writeText when available', async () => {
		const writeText = vi.fn(async () => {});
		vi.stubGlobal('navigator', { clipboard: { writeText } });
		await expect(copyToClipboard('hello')).resolves.toBe(true);
		expect(writeText).toHaveBeenCalledWith('hello');
	});

	it('returns false when writeText rejects', async () => {
		vi.stubGlobal('navigator', {
			clipboard: { writeText: vi.fn(async () => Promise.reject(new Error('denied'))) }
		});
		await expect(copyToClipboard('x')).resolves.toBe(false);
	});

	it('falls back to execCommand on a hidden textarea', async () => {
		vi.stubGlobal('navigator', {}); // no clipboard API
		// jsdom does not implement execCommand — install the legacy hook.
		const execCommand = vi.fn(() => true);
		const doc = document as Document & { execCommand?: unknown };
		doc.execCommand = execCommand;
		await expect(copyToClipboard('legacy')).resolves.toBe(true);
		expect(execCommand).toHaveBeenCalledWith('copy');
		Reflect.deleteProperty(doc, 'execCommand');
	});
});
