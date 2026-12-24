import { describe, it, expect } from 'vitest';
import { sanitizeEventHtml, looksLikeHtml, htmlToPlainText } from './sanitize';

describe('looksLikeHtml', () => {
  it('detects markup typical of Google event descriptions', () => {
    expect(looksLikeHtml('Itinerary: Axel M<br />Monday, Dec 21')).toBe(true);
    expect(looksLikeHtml('<strong>bold</strong>')).toBe(true);
    expect(looksLikeHtml('<p>text</p>')).toBe(true);
    expect(looksLikeHtml('<a href="https://x.dev">link</a>')).toBe(true);
    expect(looksLikeHtml('<br/><br/>gap')).toBe(true);
  });

  it('ignores plain text and prose with stray angle brackets', () => {
    expect(looksLikeHtml('Notes, agenda, links…')).toBe(false);
    expect(looksLikeHtml('a < b and c > d')).toBe(false);
    expect(looksLikeHtml('3 <5 is less than 5')).toBe(false);
    expect(looksLikeHtml('')).toBe(false);
    expect(looksLikeHtml(null)).toBe(false);
    expect(looksLikeHtml(undefined)).toBe(false);
  });
});

describe('sanitizeEventHtml', () => {
  it('returns empty string for empty input', () => {
    expect(sanitizeEventHtml(null)).toBe('');
    expect(sanitizeEventHtml(undefined)).toBe('');
    expect(sanitizeEventHtml('')).toBe('');
  });

  it('keeps common formatting and structure', () => {
    const out = sanitizeEventHtml(
      '<p>Itinerary: <strong>Axel M</strong><br/>Monday, Dec 21, 2026</p><ul><li>one</li></ul>',
    );
    expect(out).toContain('<strong>Axel M</strong>');
    expect(out).toContain('<br');
    expect(out).toContain('<li>one</li>');
  });

  it('strips <script> and event handlers', () => {
    const out = sanitizeEventHtml(
      '<p>Hi</p><script>alert("xss")</script><img src="x" onerror="alert(1)">',
    );
    expect(out).not.toContain('<script');
    expect(out).not.toContain('onerror');
    expect(out).not.toContain('alert(');
    expect(out).toContain('<p>Hi</p>');
  });

  it('neutralizes javascript: URLs in href', () => {
    const out = sanitizeEventHtml('<a href="javascript:alert(1)">click</a>');
    expect(out).not.toContain('javascript:');
  });

  it('forces target=_blank and rel=noopener noreferrer on links', () => {
    const out = sanitizeEventHtml(
      '<a href="https://example.com">join</a>',
    );
    expect(out).toContain('target="_blank"');
    expect(out).toContain('rel="noopener noreferrer"');
  });

  it('drops style/class attributes (UI-redress hardening)', () => {
    const out = sanitizeEventHtml(
      '<div style="position:fixed;inset:0" class="evil">x</div>',
    );
    expect(out).not.toContain('style=');
    expect(out).not.toContain('class=');
    expect(out).toContain('x');
  });

  it('unwraps disallowed tags but keeps their text', () => {
    const out = sanitizeEventHtml('<font color="red">legacy</font>');
    expect(out).not.toContain('<font');
    expect(out).toContain('legacy');
  });

  it('handles the real-world interview-invite shape from #1950', () => {
    const out = sanitizeEventHtml(
      'Itinerary: Axel M<br />Monday, Dec 21, 2026 CLST<br/><br/>10:00AM <strong>Please accept or decline</strong> &lt;&lt;&lt;&lt;&gt;&gt;&gt;&gt; .',
    );
    expect(out).toContain('Itinerary: Axel M');
    expect(out).toContain('<strong>Please accept or decline</strong>');
    expect(out).toContain('&lt;');
    expect(out).not.toContain('<script');
  });
});

describe('htmlToPlainText', () => {
  it('passes plain text through untouched', () => {
    expect(htmlToPlainText('Notes, agenda, links…')).toBe(
      'Notes, agenda, links…',
    );
    expect(htmlToPlainText(null)).toBe('');
    expect(htmlToPlainText('')).toBe('');
  });

  it('converts markup to readable text with newlines', () => {
    const out = htmlToPlainText(
      'Itinerary: Axel M<br />Monday, Dec 21, 2026<br/><br/>10:00AM <strong>Interview</strong>',
    );
    expect(out).toContain('Itinerary: Axel M');
    expect(out).toContain('Monday, Dec 21, 2026');
    expect(out).toContain('10:00AM Interview');
    expect(out).not.toContain('<');
    expect(out).not.toContain('<strong>');
  });

  it('decodes HTML entities', () => {
    expect(htmlToPlainText('<p>&lt;b&gt;not bold&lt;/b&gt;</p>')).toBe(
      '<b>not bold</b>',
    );
  });

  it('drops script and style content', () => {
    const out = htmlToPlainText(
      '<p>Hi</p><script>evil()</script><style>p{color:red}</style><p>Bye</p>',
    );
    expect(out).not.toContain('evil(');
    expect(out).not.toContain('color:red');
    expect(out).toContain('Hi');
    expect(out).toContain('Bye');
  });

  it('drops script end tags with whitespace variations', () => {
    const out = htmlToPlainText(
      '<p>Hi</p><script>evil()</script ><p>Bye</p>',
    );
    expect(out).not.toContain('evil(');
    expect(out).toContain('Hi');
    expect(out).toContain('Bye');
  });
});