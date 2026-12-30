import { describe, it, expect, vi } from 'vitest';
import type { UploadResult } from '$lib/api';

const { apiMock } = vi.hoisted(() => ({
	apiMock: {
		upload: {
			image: vi.fn(),
			file: vi.fn()
		}
	}
}));
// Keep BASE and the other exports — utils/markdown.ts builds regexes from BASE
// at module scope, so a bare `{ api }` mock breaks the import.
vi.mock('$lib/api', async (importOriginal) => ({
	...(await importOriginal<typeof import('$lib/api')>()),
	api: apiMock
}));

import { uploadAttachment, attachmentMarkdown, attachmentHtml } from './attachments';

const result = (overrides: Partial<UploadResult> = {}): UploadResult => ({
	url: '/uploads/x.png',
	filename: 'x.png',
	mime: 'image/png',
	size: 10,
	...overrides
});

describe('uploadAttachment', () => {
	it('prefers the vault target for images', async () => {
		apiMock.upload.image.mockResolvedValue(result());
		const file = new File(['x'], 'x.png', { type: 'image/png' });
		await uploadAttachment(file);
		expect(apiMock.upload.image).toHaveBeenCalledWith(file, 'vault');
	});

	it('prefers the vault target for generic files', async () => {
		apiMock.upload.file.mockResolvedValue(result({ mime: 'text/plain' }));
		const file = new File(['x'], 'x.txt', { type: 'text/plain' });
		await uploadAttachment(file);
		expect(apiMock.upload.file).toHaveBeenCalledWith(file, 'vault');
	});

	it('falls back to the legacy target when the vault rejects', async () => {
		apiMock.upload.image
			.mockRejectedValueOnce(new Error('no vault'))
			.mockResolvedValueOnce(result());
		const file = new File(['x'], 'x.png', { type: 'image/png' });
		await uploadAttachment(file);
		expect(apiMock.upload.image).toHaveBeenLastCalledWith(file);
	});
});

describe('attachmentMarkdown', () => {
	it('uses the server-built portable snippet when present', () => {
		expect(
			attachmentMarkdown(result({ markdown: '![](attachments/x.png)' }))
		).toBe('![](attachments/x.png)');
	});

	it('builds image vs link syntax from the mime type', () => {
		expect(attachmentMarkdown(result())).toBe('![x.png](/uploads/x.png)');
		expect(attachmentMarkdown(result({ mime: 'text/plain', filename: 'a.txt' }))).toBe(
			'[a.txt](/uploads/x.png)'
		);
	});
});

describe('attachmentHtml', () => {
	it('renders img for images and anchor for files', () => {
		expect(attachmentHtml(result())).toContain('<img src="/uploads/x.png"');
		expect(attachmentHtml(result({ mime: 'text/plain', filename: 'a.txt' }))).toContain(
			'<a href="/uploads/x.png">a.txt</a>'
		);
	});

	it('escapes markup-significant characters in name and URL', () => {
		const out = attachmentHtml(
			result({ filename: 'a<b>.png', url: '/uploads/"x".png' })
		);
		expect(out).toContain('a&lt;b&gt;.png');
		expect(out).toContain('&quot;x&quot;.png');
	});
});
