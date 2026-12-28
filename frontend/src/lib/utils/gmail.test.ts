import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  sanitizeEmailHtml,
  sanitizeEmailFrameHtml,
  extractEmailFrameCss,
  buildEmailFrameDocument,
  resolveInlineImages,
  parseAddress,
  senderLabel,
  formatEmailDate,
  formatBytes,
  isGmailAuthError,
  base64ToBlob,
  fileToBase64Payload,
} from './gmail';

describe('sanitizeEmailHtml', () => {
  it('returns empty string for empty input', () => {
    expect(sanitizeEmailHtml(null)).toBe('');
    expect(sanitizeEmailHtml(undefined)).toBe('');
    expect(sanitizeEmailHtml('')).toBe('');
  });

  it('strips <script> and event handlers', () => {
    const out = sanitizeEmailHtml(
      '<p>Hola</p><script>alert("xss")</script><img src="x" onerror="alert(1)">',
    );
    expect(out).not.toContain('<script');
    expect(out).not.toContain('onerror');
    expect(out).not.toContain('alert(');
    expect(out).toContain('<p>Hola</p>');
  });

  it('neutralizes javascript: URLs in href', () => {
    const out = sanitizeEmailHtml('<a href="javascript:alert(1)">click</a>');
    expect(out).not.toContain('javascript:');
  });

  it('keeps safe formatting and table markup', () => {
    const out = sanitizeEmailHtml(
      '<table><tr><td><strong>bold</strong> <em>it</em></td></tr></table><ul><li>one</li></ul>',
    );
    expect(out).toContain('<table>');
    expect(out).toContain('<strong>bold</strong>');
    expect(out).toContain('<li>one</li>');
  });

  it('drops style/class attributes (UI-redress hardening)', () => {
    const out = sanitizeEmailHtml(
      '<div style="position:fixed;inset:0" class="evil">x</div>',
    );
    expect(out).not.toContain('style=');
    expect(out).not.toContain('class=');
    expect(out).toContain('x');
  });

  it('forces rel="noopener noreferrer" on target=_blank links', () => {
    const out = sanitizeEmailHtml(
      '<a href="https://example.com" target="_blank">x</a>',
    );
    expect(out).toContain('target="_blank"');
    expect(out).toContain('rel="noopener noreferrer"');
  });

  it('allows https images but strips iframes', () => {
    const out = sanitizeEmailHtml(
      '<img src="https://example.com/p.png" alt="p"><iframe src="https://evil.example"></iframe>',
    );
    expect(out).toContain('<img');
    expect(out).not.toContain('<iframe');
  });
});

describe('sanitizeEmailFrameHtml', () => {
  it('keeps email presentational markup that {@html} had to strip', () => {
    const out = sanitizeEmailFrameHtml(
      '<div style="color:red" class="m">x</div><style>p{color:blue}</style>',
    );
    expect(out).toContain('style=');
    expect(out).toContain('class=');
    expect(out).toContain('<style>');
  });

  it('still strips scripts, handlers and javascript: URLs', () => {
    const out = sanitizeEmailFrameHtml(
      '<p onclick="x()">a</p><script>alert(1)</script>' +
        '<a href="javascript:alert(1)">b</a><iframe src="https://e.x"></iframe>',
    );
    expect(out).not.toContain('<script');
    expect(out).not.toContain('onclick');
    expect(out).not.toContain('javascript:');
    expect(out).not.toContain('<iframe');
    expect(out).toContain('<p>a</p>');
  });
});

describe('extractEmailFrameCss', () => {
  it('recovers <style> blocks that DOMPurify drops inside <head>', () => {
    const raw =
      '<html><head><style>td.header{color:#fff}</style></head>' +
      '<body><table><tr><td class="header">x</td></tr></table></body></html>';
    const css = extractEmailFrameCss(raw);
    expect(css).toContain('td.header{color:#fff}');
    // Sanity: the fragment pipeline indeed loses it — this is why the
    // extractor exists.
    expect(sanitizeEmailFrameHtml(raw)).not.toContain('<style');
  });

  it('escapes </ sequences so CSS text cannot form an end tag', () => {
    const css = extractEmailFrameCss('<style>a::after{content:"</div>"}</style>');
    expect(css).not.toContain('</');
    expect(css).toContain('<\\/div');
  });

  it('truncates at an inner </style so breakout content never reaches the frame', () => {
    const css = extractEmailFrameCss(
      '<style>a{content:"</style><script>alert(1)</script>"}</style>',
    );
    expect(css).not.toContain('script');
    expect(css).not.toContain('</style');
  });

  it('strips legacy active-content CSS functions', () => {
    const css = extractEmailFrameCss(
      '<style>a{width:expression(alert(1));background:url(javascript:x);-moz-binding:url(x);behavior:url(y)}</style>',
    );
    expect(css).not.toContain('expression(');
    expect(css).not.toContain('javascript:');
    expect(css).not.toContain('-moz-binding');
    expect(css).not.toContain('behavior:');
  });

  it('returns empty string for missing or style-less input', () => {
    expect(extractEmailFrameCss(null)).toBe('');
    expect(extractEmailFrameCss('<p>no styles</p>')).toBe('');
  });
});

describe('buildEmailFrameDocument', () => {
  it('wraps body HTML and forces safe link targets', () => {
    const doc = buildEmailFrameDocument(
      '<p>hi</p><a href="https://x.test">l</a><a href="https://y.test" target="_self">m</a>',
    );
    expect(doc).toContain('<!doctype html>');
    expect(doc).toContain('<base target="_blank">');
    expect(doc).toContain('<p>hi</p>');
    const anchors = doc.match(/<a [^>]*>/g) ?? [];
    expect(anchors).toHaveLength(2);
    for (const a of anchors) {
      expect(a).toContain('target="_blank"');
      expect(a).toContain('rel="noopener noreferrer"');
    }
  });

  it('injects sender CSS after the reset so sender rules win', () => {
    const doc = buildEmailFrameDocument('<p class="x">hi</p>', '.x{color:red}');
    const resetIdx = doc.indexOf('word-wrap:break-word');
    const senderIdx = doc.indexOf('.x{color:red}');
    expect(senderIdx).toBeGreaterThan(resetIdx);
    expect(doc.indexOf('<style>', doc.indexOf('</style>'))).toBeGreaterThan(-1);
  });

  it('omits the extra style tag when no sender CSS exists', () => {
    const doc = buildEmailFrameDocument('<p>hi</p>');
    expect(doc.match(/<style>/g)).toHaveLength(1);
  });
});

describe('resolveInlineImages', () => {
  const att = {
    attachment_id: 'ATT1',
    filename: null,
    mime_type: 'image/png',
    size: 10,
    part_id: '1',
    content_id: 'logo@cid',
  };

  const originalCreate = URL.createObjectURL;
  const originalRevoke = URL.revokeObjectURL;
  let urlCounter = 0;

  beforeEach(() => {
    urlCounter = 0;
    // jsdom does not implement object URLs — stub both directions.
    URL.createObjectURL = vi.fn(() => `blob:inline-${++urlCounter}`);
    URL.revokeObjectURL = vi.fn();
  });

  afterEach(() => {
    URL.createObjectURL = originalCreate;
    URL.revokeObjectURL = originalRevoke;
  });

  it('rewrites cid: srcs to blob URLs fetched via the attachment endpoint', async () => {
    const fetcher = vi.fn().mockResolvedValue({ data_base64: btoa('png') });
    const html = '<p>x</p><img src="cid:logo@cid" alt="logo">';
    const out = await resolveInlineImages(html, [att], fetcher);
    expect(out.html).toContain('src="blob:inline-1"');
    expect(out.objectUrls).toEqual(['blob:inline-1']);
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(fetcher).toHaveBeenCalledWith(att);
  });

  it('fetches each unique cid once and leaves unknown cids untouched', async () => {
    const fetcher = vi.fn().mockResolvedValue({ data_base64: btoa('png') });
    const html =
      '<img src="cid:logo@cid"><img src="cid:logo@cid"><img src="cid:missing">';
    const out = await resolveInlineImages(html, [att], fetcher);
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(out.html.match(/blob:inline-1/g)).toHaveLength(2);
    expect(out.html).toContain('src="cid:missing"');
  });

  it('matches content ids case-insensitively', async () => {
    const fetcher = vi.fn().mockResolvedValue({ data_base64: btoa('png') });
    const html = '<img src="cid:LOGO@CID">';
    const out = await resolveInlineImages(html, [att], fetcher);
    expect(out.html).toContain('src="blob:inline-1"');
  });

  it('returns input untouched when there are no cid references', async () => {
    const fetcher = vi.fn();
    const html = '<img src="https://x.test/a.png">';
    const out = await resolveInlineImages(html, [att], fetcher);
    expect(out.html).toBe(html);
    expect(out.objectUrls).toEqual([]);
    expect(fetcher).not.toHaveBeenCalled();
  });
});

describe('parseAddress', () => {
  it('parses "Name" <email> form', () => {
    expect(parseAddress('"Doe, John" <john@example.com>')).toEqual({
      name: 'Doe, John',
      email: 'john@example.com',
    });
  });

  it('parses bare email', () => {
    expect(parseAddress('jane@example.com')).toEqual({
      name: '',
      email: 'jane@example.com',
    });
  });

  it('parses display name without address', () => {
    expect(parseAddress('Jane Doe')).toEqual({ name: 'Jane Doe', email: '' });
  });

  it('handles empty input', () => {
    expect(parseAddress(null)).toEqual({ name: '', email: '' });
    expect(parseAddress('  ')).toEqual({ name: '', email: '' });
  });
});

describe('senderLabel', () => {
  it('prefers display name over address', () => {
    expect(senderLabel({ from: '"Ana" <ana@example.com>' })).toBe('Ana');
  });

  it('falls back to email when no display name', () => {
    expect(senderLabel({ from: 'ana@example.com' })).toBe('ana@example.com');
  });

  it('returns empty for missing headers', () => {
    expect(senderLabel({})).toBe('');
    expect(senderLabel(null)).toBe('');
  });
});

describe('formatEmailDate', () => {
  it('returns empty for missing/invalid input', () => {
    expect(formatEmailDate(null)).toBe('');
    expect(formatEmailDate('not-a-date')).toBe('');
  });

  it('formats a valid ISO date', () => {
    const out = formatEmailDate('2024-01-15T10:30:00Z');
    expect(out).toBeTruthy();
    expect(out).toContain('15');
  });
});

describe('formatBytes', () => {
  it('handles null/invalid', () => {
    expect(formatBytes(null)).toBe('');
    expect(formatBytes(undefined)).toBe('');
    expect(formatBytes(-1)).toBe('');
  });

  it('formats B/KB/MB', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(2048)).toBe('2.0 KB');
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB');
  });
});

describe('isGmailAuthError', () => {
  it('detects 401/403 api errors', () => {
    expect(
      isGmailAuthError(
        new Error('API GET /integrations/gmail/messages → 403: {}'),
      ),
    ).toBe(true);
    expect(isGmailAuthError(new Error('API POST /x → 401: {}'))).toBe(true);
  });

  it('rejects other statuses and non-errors', () => {
    expect(isGmailAuthError(new Error('API GET /x → 500: {}'))).toBe(false);
    expect(isGmailAuthError(new Error('API GET /x → 429: {}'))).toBe(false);
    expect(isGmailAuthError('random string')).toBe(false);
    expect(isGmailAuthError(null)).toBe(false);
  });
});

describe('base64ToBlob', () => {
  it('decodes base64 into a typed blob', () => {
    const blob = base64ToBlob(btoa('hello'), 'text/plain');
    expect(blob.type).toBe('text/plain');
    expect(blob.size).toBe(5);
  });
});

describe('fileToBase64Payload', () => {
  it('encodes a File as base64 payload', async () => {
    const file = new File(['hola'], 'nota.txt', { type: 'text/plain' });
    const payload = await fileToBase64Payload(file);
    expect(payload.filename).toBe('nota.txt');
    expect(payload.content_type).toBe('text/plain');
    expect(atob(payload.data_base64)).toBe('hola');
  });
});
