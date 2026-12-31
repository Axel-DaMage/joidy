import { describe, it, expect, beforeEach, vi } from 'vitest';

// Mock $app/env so `browser` is true (jsdom): getToken() reads localStorage
// and api.ts resolves BASE to http://localhost:8000.
vi.mock('$app/env', () => ({ browser: true, dev: false }));

import {
  authorizeUploadUrls,
  renderMarkdown,
  resolveVaultFileUrls,
  stripUploadAuth,
  stripVaultFileUrls,
  toggleTaskAtIndex,
  vaultFileUrl,
} from './markdown';

describe('renderMarkdown — basic markdown', () => {
  it('returns placeholder for empty input', () => {
    const result = renderMarkdown('');
    expect(result).toContain('Escribe algo');
    expect(result).toContain('font-style:italic');
  });

  it('returns placeholder for whitespace-only input', () => {
    const result = renderMarkdown('   \n\n  ');
    expect(result).toContain('Escribe algo');
  });

  it('renders headings', () => {
    const result = renderMarkdown('# Title');
    expect(result).toContain('<h1>');
    expect(result).toContain('Title');
  });

  it('renders bold and italic', () => {
    const result = renderMarkdown('**bold** and *italic*');
    expect(result).toContain('<strong>');
    expect(result).toContain('<em>');
  });

  it('renders unordered lists', () => {
    const result = renderMarkdown('- item 1\n- item 2');
    expect(result).toContain('<ul>');
    expect(result).toContain('<li>');
    expect(result).toContain('item 1');
    expect(result).toContain('item 2');
  });

  it('renders ordered lists', () => {
    const result = renderMarkdown('1. first\n2. second');
    expect(result).toContain('<ol>');
    expect(result).toContain('first');
    expect(result).toContain('second');
  });

  it('renders blockquotes', () => {
    const result = renderMarkdown('> quoted text');
    expect(result).toContain('<blockquote>');
    expect(result).toContain('quoted text');
  });

  it('renders links', () => {
    const result = renderMarkdown('[example](https://example.com)');
    expect(result).toContain('<a');
    expect(result).toContain('href="https://example.com"');
    expect(result).toContain('example');
  });

  it('renders code blocks with highlighting', () => {
    const result = renderMarkdown('```python\nprint("hello")\n```');
    expect(result).toContain('<pre>');
    expect(result).toContain('<code');
    expect(result).toContain('hljs');
  });

  it('renders inline code', () => {
    const result = renderMarkdown('use `npm` to install');
    expect(result).toContain('<code>');
    expect(result).toContain('npm');
  });

  it('renders tables (GFM)', () => {
    const result = renderMarkdown('| A | B |\n|---|---|\n| 1 | 2 |');
    expect(result).toContain('<table>');
    expect(result).toContain('<th>');
    expect(result).toContain('<td>');
  });

  it('renders horizontal rule', () => {
    const result = renderMarkdown('---\n');
    expect(result).toContain('<hr');
  });
});

describe('renderMarkdown — wikilinks (Obsidian)', () => {
  it('converts [[title]] to wikilink span', () => {
    const result = renderMarkdown('See [[my note]] for details');
    expect(result).toContain('class="wikilink"');
    expect(result).toContain('data-title="my note"');
    expect(result).toContain('my note');
  });

  it('converts [[title|alias]] using alias as display text', () => {
    const result = renderMarkdown('See [[my note|display text]]');
    expect(result).toContain('data-title="my note"');
    expect(result).toContain('display text');
    expect(result).not.toContain('>my note<');
  });

  it('handles multiple wikilinks in one line', () => {
    const result = renderMarkdown('[[a]] and [[b]]');
    expect(result).toContain('data-title="a"');
    expect(result).toContain('data-title="b"');
  });

  it('escapes HTML injected via the alias (#1317)', () => {
    const result = renderMarkdown('See [[x|<img src="https://evil/t">]]');
    // The alias must become an escaped literal — `<img>` is on the DOMPurify
    // allowlist, so unescaped interpolation would survive sanitization.
    expect(result).toContain('&lt;img');
    expect(result).toContain('class="wikilink"');
    const doc = new DOMParser().parseFromString(result, 'text/html');
    expect(doc.querySelector('img')).toBeNull();
    // The alias must stay literal text — marked must not autolink the escaped
    // URL into an injected anchor either.
    expect(doc.querySelector('a')).toBeNull();
    expect(doc.querySelector('.wikilink')?.textContent).toBe('<img src="https://evil/t">');
  });

  it('escapes quotes that would break out of data-title (#1317)', () => {
    const result = renderMarkdown('[[a"><img src=x>]]');
    const doc = new DOMParser().parseFromString(result, 'text/html');
    expect(doc.querySelector('img')).toBeNull();
    expect(doc.querySelector('.wikilink')?.getAttribute('data-title')).toBe('a"><img src=x>');
  });

  it('does not render wikilink spans as markup before sanitization', () => {
    const result = renderMarkdown('[[x|<script>alert(1)</script>]]');
    expect(result).not.toContain('<script>');
    expect(result).toContain('&lt;script&gt;');
  });

  it('marks [[Contact:Name]] as a contact wikilink with the bare name (#43)', () => {
    const result = renderMarkdown('Call [[Contact:Ada Lovelace]] tomorrow');
    expect(result).toContain('wikilink-contact');
    // data-title carries the stripped contact name for /contactos?q= routing.
    expect(result).toContain('data-title="Ada Lovelace"');
    // Visible text stays exactly what the author wrote.
    expect(result).toContain('Contact:Ada Lovelace');
  });

  it('supports alias and case-insensitive prefix on contact links', () => {
    const result = renderMarkdown('See [[contact:grace|Grace H.]]');
    expect(result).toContain('wikilink-contact');
    expect(result).toContain('data-title="grace"');
    expect(result).toContain('Grace H.');
  });

  it('keeps [[Contact]] (no colon) as a regular note wikilink', () => {
    const result = renderMarkdown('See [[Contact]]');
    expect(result).toContain('class="wikilink"');
    expect(result).not.toContain('wikilink-contact');
    expect(result).toContain('data-title="Contact"');
  });

  it('keeps [[Contact:]] (empty name) as a regular note wikilink', () => {
    const result = renderMarkdown('See [[Contact:]]');
    expect(result).not.toContain('wikilink-contact');
  });
});

describe('renderMarkdown — callouts (> [!type], #2528)', () => {
  const CALLOUT_TYPES = [
    'note',
    'abstract',
    'info',
    'todo',
    'tip',
    'success',
    'question',
    'warning',
    'failure',
    'danger',
    'bug',
    'example',
    'quote',
  ];

  it('renders a callout div with the canonical type class', () => {
    const result = renderMarkdown('> [!note]\n> body');
    const doc = new DOMParser().parseFromString(result, 'text/html');
    const callout = doc.querySelector('.callout');
    expect(callout).not.toBeNull();
    expect(callout?.classList.contains('callout-note')).toBe(true);
    expect(callout?.querySelector('.callout-title')?.textContent).toBe('Note');
    expect(callout?.querySelector('.callout-body')?.textContent).toContain('body');
  });

  it('renders every Obsidian callout type', () => {
    for (const type of CALLOUT_TYPES) {
      const result = renderMarkdown(`> [!${type}]\n> x`);
      const doc = new DOMParser().parseFromString(result, 'text/html');
      expect(doc.querySelector(`.callout-${type}`), `type ${type}`).not.toBeNull();
    }
  });

  it('maps aliases to canonical classes', () => {
    const aliases: Record<string, string> = {
      summary: 'abstract',
      tldr: 'abstract',
      hint: 'tip',
      important: 'tip',
      check: 'success',
      done: 'success',
      help: 'question',
      faq: 'question',
      caution: 'warning',
      attention: 'warning',
      fail: 'failure',
      missing: 'failure',
      error: 'danger',
      cite: 'quote',
    };
    for (const [alias, canonical] of Object.entries(aliases)) {
      const result = renderMarkdown(`> [!${alias}]\n> x`);
      const doc = new DOMParser().parseFromString(result, 'text/html');
      expect(doc.querySelector(`.callout-${canonical}`), `alias ${alias}`).not.toBeNull();
    }
  });

  it('is case-insensitive on the type marker', () => {
    const result = renderMarkdown('> [!WARNING]\n> x');
    const doc = new DOMParser().parseFromString(result, 'text/html');
    expect(doc.querySelector('.callout-warning')).not.toBeNull();
  });

  it('uses the text after the marker as the title', () => {
    const result = renderMarkdown('> [!note] Custom heading\n> body');
    const doc = new DOMParser().parseFromString(result, 'text/html');
    expect(doc.querySelector('.callout-title')?.textContent).toBe('Custom heading');
  });

  it('renders inline markdown inside the title', () => {
    const result = renderMarkdown('> [!note] A **bold** title\n> body');
    const doc = new DOMParser().parseFromString(result, 'text/html');
    expect(doc.querySelector('.callout-title strong')?.textContent).toBe('bold');
  });

  it('marks foldable callouts: `-` collapses, `+` expands', () => {
    const folded = renderMarkdown('> [!note]- Hidden\n> folded body');
    const expanded = renderMarkdown('> [!tip]+ Shown\n> expanded body');
    expect(folded).toContain('callout-folded');
    expect(folded).toContain('Hidden');
    expect(expanded).toContain('callout-expanded');
    expect(expanded).not.toContain('callout-folded');
  });

  it('renders nested markdown inside the callout body', () => {
    const md = '> [!example]\n> **bold** and [link](https://example.com)\n> - item';
    const doc = new DOMParser().parseFromString(renderMarkdown(md), 'text/html');
    const body = doc.querySelector('.callout-body');
    expect(body?.querySelector('strong')).not.toBeNull();
    expect(body?.querySelector('a')?.getAttribute('href')).toBe('https://example.com');
    expect(body?.querySelector('li')?.textContent).toContain('item');
  });

  it('renders wikilinks inside callout bodies', () => {
    const doc = new DOMParser().parseFromString(
      renderMarkdown('> [!note]\n> See [[target note]]'),
      'text/html'
    );
    expect(doc.querySelector('.callout-body .wikilink')?.getAttribute('data-title')).toBe(
      'target note'
    );
  });

  it('does not wrap the callout div in a paragraph', () => {
    const doc = new DOMParser().parseFromString(
      renderMarkdown('intro\n> [!note]\n> body\n\nafter'),
      'text/html'
    );
    expect(doc.querySelector('.callout')).not.toBeNull();
    expect(doc.querySelector('p .callout')).toBeNull();
    expect(doc.body.textContent).toContain('intro');
    expect(doc.body.textContent).toContain('after');
  });

  it('handles unknown types as callouts with their own class', () => {
    const doc = new DOMParser().parseFromString(
      renderMarkdown('> [!custom-type]\n> x'),
      'text/html'
    );
    expect(doc.querySelector('.callout-custom-type')).not.toBeNull();
    expect(doc.querySelector('.callout-title')?.textContent).toBe('Custom-type');
  });

  it('keeps plain blockquotes unchanged (regression)', () => {
    const result = renderMarkdown('> just a quote\n> more');
    expect(result).toContain('<blockquote>');
    expect(result).not.toContain('callout');
    expect(result).toContain('just a quote');
  });

  it('keeps list-item quotes unchanged', () => {
    const doc = new DOMParser().parseFromString(
      renderMarkdown('- > [!note] nested in list'),
      'text/html'
    );
    expect(doc.querySelector('.callout')).toBeNull();
  });

  it('leaves callout markers inside code fences as literal code', () => {
    const result = renderMarkdown('```md\n> [!note] stays literal\n```');
    const doc = new DOMParser().parseFromString(result, 'text/html');
    expect(doc.querySelector('.callout')).toBeNull();
    expect(doc.querySelector('code')?.textContent).toContain('[!note]');
  });

  it('does not treat [!note<img …>] as a callout (XSS-safe)', () => {
    const result = renderMarkdown('> [!note<img src=x onerror=alert(1)>]\n> body');
    const doc = new DOMParser().parseFromString(result, 'text/html');
    // The marker charset is strict alnum+hyphen — this stays a blockquote.
    expect(doc.querySelector('.callout')).toBeNull();
    expect(doc.querySelector('blockquote')).not.toBeNull();
    expect(result).not.toContain('onerror');
  });

  it('sanitizes markup injected through the callout title', () => {
    const result = renderMarkdown('> [!note] <img src=x onerror=alert(1)>\n> body');
    const doc = new DOMParser().parseFromString(result, 'text/html');
    expect(result).not.toContain('onerror');
    expect(doc.querySelector('.callout')).not.toBeNull();
  });

  it('sanitizes markup injected through the callout body', () => {
    const result = renderMarkdown('> [!note]\n> <script>alert(1)</script> safe');
    expect(result).not.toContain('<script>');
    expect(result).toContain('safe');
  });
});

describe('renderMarkdown — sanitization (DOMPurify)', () => {
  it('strips script tags', () => {
    const result = renderMarkdown('<script>alert("xss")</script>');
    expect(result).not.toContain('<script>');
    expect(result).not.toContain('alert');
  });

  it('strips iframe tags', () => {
    const result = renderMarkdown('<iframe src="evil.com"></iframe>');
    expect(result).not.toContain('<iframe');
  });

  it('strips onclick handlers', () => {
    const result = renderMarkdown('<a href="#" onclick="alert(1)">click</a>');
    expect(result).not.toContain('onclick');
  });

  it('strips style attributes', () => {
    const result = renderMarkdown('<p style="color:red">text</p>');
    expect(result).not.toContain('style=');
  });

  it('preserves safe links', () => {
    const result = renderMarkdown('[safe](https://example.com)');
    expect(result).toContain('href="https://example.com"');
  });

  it('preserves img tags with src and alt', () => {
    const result = renderMarkdown('![alt text](https://example.com/img.png)');
    expect(result).toContain('<img');
    expect(result).toContain('src="https://example.com/img.png"');
    expect(result).toContain('alt="alt text"');
  });

  it('emits loading="lazy" decoding="async" on rendered images (#2296)', () => {
    const result = renderMarkdown('![alt text](https://example.com/img.png)');
    expect(result).toContain('loading="lazy"');
    expect(result).toContain('decoding="async"');
  });



  it('strips file: links from rendered markdown and raw HTML', () => {
    const mdResult = renderMarkdown('[local](file:///etc/passwd)');
    expect(mdResult).toContain('local');
    expect(mdResult).not.toContain('file:');

    const htmlResult = renderMarkdown('<a href="file:///etc/passwd">local</a>');
    expect(htmlResult).toContain('local');
    expect(htmlResult).not.toContain('file:');
  });

  it('forces rel="noopener noreferrer" on target="_blank" links (#1331)', () => {
    const result = renderMarkdown('<a href="https://example.com" target="_blank">click</a>');
    expect(result).toContain('target="_blank"');
    expect(result).toContain('rel="noopener noreferrer"');
  });

  it('overwrites a malicious rel="opener" on target="_blank" links (#1331)', () => {
    const result = renderMarkdown(
      '<a href="https://example.com" target="_blank" rel="opener">click</a>'
    );
    expect(result).toContain('rel="noopener noreferrer"');
    expect(result).not.toContain('rel="opener"');
  });

  it('strips rel from links without target (#1331)', () => {
    const result = renderMarkdown('<a href="https://example.com" rel="opener">click</a>');
    expect(result).not.toContain('rel=');
    expect(result).not.toContain('opener');
  });
});

describe('renderMarkdown — hideTagsLine option', () => {
  it('removes # Tags: line when hideTagsLine and hasTags', () => {
    const md = '# Tags: [[tag1]] [[tag2]]\n\nSome content here';
    const result = renderMarkdown(md, { hideTagsLine: true, hasTags: true });
    expect(result).not.toContain('Tags:');
    expect(result).toContain('Some content here');
  });

  it('removes # tags: line (case insensitive)', () => {
    const md = '# tags: [[tag1]]\n\nContent';
    const result = renderMarkdown(md, { hideTagsLine: true, hasTags: true });
    expect(result).not.toContain('tags:');
    expect(result).toContain('Content');
  });

  it('keeps # Tags: line when hideTagsLine is false', () => {
    const md = '# Tags: [[tag1]]\n\nContent';
    const result = renderMarkdown(md, { hideTagsLine: false, hasTags: true });
    expect(result).toContain('Tags:');
  });

  it('keeps # Tags: line when hasTags is false', () => {
    const md = '# Tags: [[tag1]]\n\nContent';
    const result = renderMarkdown(md, { hideTagsLine: true, hasTags: false });
    expect(result).toContain('Tags:');
  });
});

describe('authorizeUploadUrls — /uploads JWT injection (#1279)', () => {
  const API = 'http://localhost:8000';

  beforeEach(() => {
    localStorage.clear();
  });

  it('appends the session token to API-origin upload img src', () => {
    localStorage.setItem('joidy_session', JSON.stringify({ token: 'jwt-abc' }));
    const html = `<img src="${API}/uploads/pic.png" alt="pic">`;
    expect(authorizeUploadUrls(html)).toBe(
      `<img src="${API}/uploads/pic.png?token=jwt-abc" alt="pic">`
    );
  });

  it('appends the token to root-relative upload href', () => {
    localStorage.setItem('joidy_session', JSON.stringify({ token: 'jwt-abc' }));
    const html = '<a href="/uploads/doc.pdf">doc</a>';
    expect(authorizeUploadUrls(html)).toBe('<a href="/uploads/doc.pdf?token=jwt-abc">doc</a>');
  });

  it('does not leak the token to foreign /uploads/ hosts', () => {
    localStorage.setItem('joidy_session', JSON.stringify({ token: 'jwt-abc' }));
    const html = '<img src="https://evil.example/uploads/x.png">';
    expect(authorizeUploadUrls(html)).toBe(html);
  });

  it('does not double-append when a token is already present', () => {
    localStorage.setItem('joidy_session', JSON.stringify({ token: 'jwt-new' }));
    const html = '<img src="/uploads/x.png?token=jwt-old">';
    expect(authorizeUploadUrls(html)).toBe(html);
  });

  it('no-ops without a session token', () => {
    const html = '<img src="/uploads/x.png">';
    expect(authorizeUploadUrls(html)).toBe(html);
  });

  it('renderMarkdown injects the token into stored upload embeds', () => {
    localStorage.setItem('joidy_session', JSON.stringify({ token: 'jwt-abc' }));
    const out = renderMarkdown(`![pic](${API}/uploads/pic.png)`);
    expect(out).toContain('?token=jwt-abc');
  });
});

describe('stripUploadAuth — keeps JWT out of saved markdown (#1279)', () => {
  it('removes ?token= from upload URLs', () => {
    expect(stripUploadAuth('<img src="http://h:8000/uploads/x.png?token=T">')).toBe(
      '<img src="http://h:8000/uploads/x.png">'
    );
  });

  it('removes &token= and &amp;token= mid-query', () => {
    expect(stripUploadAuth('<a href="/uploads/x?a=1&token=T">f</a>')).toBe(
      '<a href="/uploads/x?a=1">f</a>'
    );
    expect(stripUploadAuth('<img src="/uploads/x?a=1&amp;token=T">')).toBe(
      '<img src="/uploads/x?a=1">'
    );
  });

  it('leaves non-upload token params untouched', () => {
    const html = '<a href="https://x.test/page?token=keep">l</a>';
    expect(stripUploadAuth(html)).toBe(html);
  });
});

describe('vaultFileUrl — vault-relative → /vault/files API URLs (#2495)', () => {
  it('builds an API-origin URL for a vault-relative path', () => {
    expect(vaultFileUrl('attachments/pic.png')).toBe(
      'http://localhost:8000/vault/files/attachments/pic.png'
    );
  });

  it('percent-encodes each path segment', () => {
    expect(vaultFileUrl('My Folder/a file.png')).toBe(
      'http://localhost:8000/vault/files/My%20Folder/a%20file.png'
    );
  });

  it('does not double-encode already-encoded input', () => {
    expect(vaultFileUrl('attachments/a%20file.png')).toBe(
      'http://localhost:8000/vault/files/attachments/a%20file.png'
    );
  });
});

describe('renderMarkdown — Obsidian file embeds ![[file]] (#2495)', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('renders ![[image.png]] as an <img> against /vault/files/', () => {
    const out = renderMarkdown('![[attachments/pic.png]]');
    expect(out).toContain('<img');
    expect(out).toContain('/vault/files/attachments/pic.png');
  });

  it('renders a bare ![[pic.png]] against /vault/files/ (attachments dir resolution is server-side)', () => {
    const out = renderMarkdown('![[pic.png]]');
    expect(out).toContain('/vault/files/pic.png');
  });

  it('renders ![[doc.pdf]] as a download link, not an image', () => {
    const out = renderMarkdown('![[attachments/doc.pdf]]');
    expect(out).toContain('<a');
    expect(out).toContain('/vault/files/attachments/doc.pdf');
    expect(out).not.toContain('<img');
  });

  it('uses the alias as label for non-image embeds', () => {
    const out = renderMarkdown('![[attachments/doc.pdf|the report]]');
    expect(out).toContain('the report');
  });

  it('keeps ![[Note Title]] as a wikilink (note embeds are not file embeds)', () => {
    const out = renderMarkdown('![[Some Note]]');
    expect(out).toContain('class="wikilink"');
    expect(out).not.toContain('/vault/files/');
  });

  it('keeps ![[note.md]] as a wikilink (.md targets are notes)', () => {
    const out = renderMarkdown('![[some-note.md]]');
    expect(out).toContain('class="wikilink"');
    expect(out).not.toContain('/vault/files/');
  });

  it('escapes HTML injected via the embed alias', () => {
    const out = renderMarkdown('![[pic.png|<img src=x onerror=alert(1)>]]');
    // The alias lands fully escaped inside alt="…" — no second element or
    // live onerror attribute materializes.
    expect(out).not.toContain('onerror="');
    expect(out.match(/<img/g)).toHaveLength(1);
  });

  it('appends the session token to vault-file embeds', () => {
    localStorage.setItem('joidy_session', JSON.stringify({ token: 'jwt-v' }));
    const out = renderMarkdown('![[attachments/pic.png]]');
    expect(out).toContain('token=jwt-v');
  });
});

describe('resolveVaultFileUrls — portable vault-relative references (#2495)', () => {
  it('rewrites a relative img src to /vault/files/', () => {
    expect(resolveVaultFileUrls('<img src="attachments/x.png">')).toBe(
      '<img src="http://localhost:8000/vault/files/attachments/x.png">'
    );
  });

  it('rewrites a relative href', () => {
    expect(resolveVaultFileUrls('<a href="files/doc.pdf">d</a>')).toBe(
      '<a href="http://localhost:8000/vault/files/files/doc.pdf">d</a>'
    );
  });

  it('leaves absolute/scheme/protocol-relative/fragment URLs alone', () => {
    for (const url of [
      'https://example.com/x.png',
      'http://example.com/x.png',
      'mailto:a@b.c',
      '/already/absolute.png',
      '//cdn.example.com/x.png',
      '#fragment',
    ]) {
      const html = `<img src="${url}">`;
      expect(resolveVaultFileUrls(html)).toBe(html);
    }
  });

  it('renderMarkdown resolves portable ![](attachments/x.png) embeds', () => {
    const out = renderMarkdown('![pic](attachments/x.png)');
    expect(out).toContain('/vault/files/attachments/x.png');
  });

  it('renderMarkdown gives vault embeds the auth token too', () => {
    localStorage.setItem('joidy_session', JSON.stringify({ token: 'jwt-r' }));
    const out = renderMarkdown('![pic](attachments/x.png)');
    expect(out).toContain('/vault/files/attachments/x.png?token=jwt-r');
  });
});

describe('stripVaultFileUrls — serializes portable markdown back (#2495)', () => {
  it('turns /vault/files/ URLs back into vault-relative paths', () => {
    expect(
      stripVaultFileUrls('<img src="http://localhost:8000/vault/files/attachments/x.png">')
    ).toBe('<img src="attachments/x.png">');
  });

  it('keeps percent-encoded segments', () => {
    expect(stripVaultFileUrls('<img src="/vault/files/My%20Folder/a%20b.png">')).toBe(
      '<img src="My%20Folder/a%20b.png">'
    );
  });

  it('drops any residual query (auth material) with the URL', () => {
    expect(
      stripVaultFileUrls('<img src="/vault/files/attachments/x.png?token=secret">')
    ).toBe('<img src="attachments/x.png">');
  });

  it('round-trips with vaultFileUrl', () => {
    const rel = 'attachments/some pic.png';
    const html = `<img src="${vaultFileUrl(rel)}">`;
    expect(stripVaultFileUrls(html)).toBe('<img src="attachments/some%20pic.png">');
  });

  it('leaves foreign /vault/files/ hosts untouched', () => {
    const html = '<img src="https://evil.example/vault/files/x.png">';
    expect(stripVaultFileUrls(html)).toBe(html);
  });
});

describe('authorizeUploadUrls/stripUploadAuth — /vault/files parity (#2495)', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('appends the token to /vault/files/ URLs', () => {
    localStorage.setItem('joidy_session', JSON.stringify({ token: 'jwt-vf' }));
    const html = '<img src="/vault/files/attachments/x.png">';
    expect(authorizeUploadUrls(html)).toBe(
      '<img src="/vault/files/attachments/x.png?token=jwt-vf">'
    );
  });

  it('does not leak the token to foreign /vault/files/ hosts', () => {
    localStorage.setItem('joidy_session', JSON.stringify({ token: 'jwt-vf' }));
    const html = '<img src="https://evil.example/vault/files/x.png">';
    expect(authorizeUploadUrls(html)).toBe(html);
  });

  it('strips ?token= from /vault/files/ URLs', () => {
    expect(stripUploadAuth('<img src="/vault/files/x.png?token=T">')).toBe(
      '<img src="/vault/files/x.png">'
    );
  });
});

describe('renderMarkdown — task lists (#2619)', () => {
  it('renders unchecked and checked items as real checkboxes', () => {
    const result = renderMarkdown('- [ ] todo\n- [x] done');
    expect(result).toContain('<input class="task-checkbox" type="checkbox">');
    expect(result).toContain('<input class="task-checkbox" type="checkbox" checked="">');
    expect(result).toContain('task-list-item');
  });

  it('renders nested task lists', () => {
    const doc = new DOMParser().parseFromString(
      renderMarkdown('- [ ] parent\n  - [x] child\n- [ ] sibling'),
      'text/html'
    );
    const boxes = doc.querySelectorAll('input.task-checkbox');
    expect(boxes).toHaveLength(3);
    expect(boxes[0].hasAttribute('checked')).toBe(false);
    expect(boxes[1].hasAttribute('checked')).toBe(true);
    expect(boxes[2].hasAttribute('checked')).toBe(false);
    // The nested <ul> stays inside the parent <li class="task-list-item">.
    const items = doc.querySelectorAll('li.task-list-item');
    expect(items).toHaveLength(3);
    expect(items[0].contains(boxes[1])).toBe(true);
  });

  it('renders tasks inside blockquotes and ordered/star markers', () => {
    const doc = new DOMParser().parseFromString(
      renderMarkdown('> - [ ] quoted\n1. [x] ordered\n* [ ] star'),
      'text/html'
    );
    expect(doc.querySelectorAll('input.task-checkbox')).toHaveLength(3);
  });

  it('does not emit checkboxes inside fenced code blocks', () => {
    const result = renderMarkdown('```\n- [ ] in code\n```\n- [ ] real');
    const doc = new DOMParser().parseFromString(result, 'text/html');
    expect(doc.querySelectorAll('input.task-checkbox')).toHaveLength(1);
    expect(doc.querySelector('pre code')?.textContent).toContain('- [ ] in code');
  });

  it('strips raw <input> markup — only marked checkboxes survive (#2619 security)', () => {
    const result = renderMarkdown('safe\n\n<input type="checkbox" checked>\n\n<input type="text" value="x">');
    const doc = new DOMParser().parseFromString(result, 'text/html');
    expect(doc.querySelectorAll('input')).toHaveLength(0);
  });

  it('strips an <input> that merely claims the task-checkbox class without type', () => {
    const result = renderMarkdown('<input class="task-checkbox" type="text">');
    const doc = new DOMParser().parseFromString(result, 'text/html');
    expect(doc.querySelectorAll('input')).toHaveLength(0);
  });

  it('strips an <input class="task-checkbox" type="checkbox"> outside a list item', () => {
    const result = renderMarkdown('<input class="task-checkbox" type="checkbox">');
    const doc = new DOMParser().parseFromString(result, 'text/html');
    expect(doc.querySelectorAll('input')).toHaveLength(0);
  });

  it('strips event handlers off a crafted task-checkbox input', () => {
    const result = renderMarkdown(
      '<ul><li><input class="task-checkbox" type="checkbox" onclick="alert(1)" name="x"></li></ul>'
    );
    const input = new DOMParser()
      .parseFromString(result, 'text/html')
      .querySelector('input.task-checkbox');
    // The forged element survives (indistinguishable from marked output) but
    // every attribute outside the checkbox allowlist must be gone.
    expect(input).not.toBeNull();
    expect(input!.hasAttribute('onclick')).toBe(false);
    expect(input!.hasAttribute('name')).toBe(false);
    expect(input!.hasAttribute('checked')).toBe(false);
  });

  it('does not treat `- [ ]` without content as a task', () => {
    const doc = new DOMParser().parseFromString(renderMarkdown('- [ ]\n- [ ] real'), 'text/html');
    expect(doc.querySelectorAll('input.task-checkbox')).toHaveLength(1);
  });
});

describe('renderMarkdown — ==highlight== (#2619)', () => {
  it('renders ==text== as <mark>', () => {
    expect(renderMarkdown('this is ==important== text')).toContain('<mark>important</mark>');
  });

  it('parses inline markdown inside the highlight', () => {
    expect(renderMarkdown('==**bold** text==')).toContain('<mark><strong>bold</strong> text</mark>');
  });

  it('leaves unclosed == literal', () => {
    const result = renderMarkdown('this is ==unclosed');
    expect(result).not.toContain('<mark>');
    expect(result).toContain('==unclosed');
  });

  it('leaves ==== and space-padded == x == literal', () => {
    expect(renderMarkdown('a ==== b')).not.toContain('<mark>');
    const padded = renderMarkdown('== not highlighted ==');
    expect(padded).not.toContain('<mark>');
  });

  it('does not highlight inside code spans or fenced blocks', () => {
    expect(renderMarkdown('`==code==`')).not.toContain('<mark>');
    expect(renderMarkdown('```\n==fenced==\n```')).not.toContain('<mark>');
  });

  it('sanitizes markup inside highlights', () => {
    const result = renderMarkdown('==<img src=x onerror=alert(1)>==');
    expect(result).not.toContain('onerror');
  });
});

describe('toggleTaskAtIndex — checkbox → source write-back (#2619)', () => {
  it('flips the first unchecked task to [x]', () => {
    expect(toggleTaskAtIndex('- [ ] a\n- [ ] b', 0)).toBe('- [x] a\n- [ ] b');
  });

  it('flips a checked task back to [ ]', () => {
    expect(toggleTaskAtIndex('- [ ] a\n- [x] b', 1)).toBe('- [ ] a\n- [ ] b');
  });

  it('normalizes [X] to [ ]', () => {
    expect(toggleTaskAtIndex('- [X] a', 0)).toBe('- [ ] a');
  });

  it('maps indices in document order across nested items', () => {
    const md = '- [ ] a\n  - [x] nested\n  - [ ] nested2\n- [ ] b';
    expect(toggleTaskAtIndex(md, 1)).toBe('- [ ] a\n  - [ ] nested\n  - [ ] nested2\n- [ ] b');
    expect(toggleTaskAtIndex(md, 3)).toBe('- [ ] a\n  - [x] nested\n  - [ ] nested2\n- [x] b');
  });

  it('counts tasks inside blockquotes (callout bodies included)', () => {
    const md = '- [ ] a\n> - [ ] quoted\n- [ ] b';
    expect(toggleTaskAtIndex(md, 1)).toBe('- [ ] a\n> - [x] quoted\n- [ ] b');
  });

  it('handles ordered and +/* markers', () => {
    expect(toggleTaskAtIndex('1. [ ] o\n* [x] s\n+ [ ] p', 2)).toBe(
      '1. [ ] o\n* [x] s\n+ [x] p'
    );
  });

  it('skips fenced code, indented code and html blocks', () => {
    const md =
      '```\n- [ ] fenced\n```\n\n    - [ ] indented\n\n<div>\n- [ ] html\n</div>\n\n- [ ] real';
    expect(toggleTaskAtIndex(md, 0)).toBe(md.replace('- [ ] real', '- [x] real'));
  });

  it('skips html comments', () => {
    const md = '<!--\n- [ ] hidden\n-->\n- [ ] real';
    expect(toggleTaskAtIndex(md, 0)).toBe(md.replace('- [ ] real', '- [x] real'));
  });

  it('bails on --!> comment ends marked does not close', () => {
    // `--!>` terminates a comment per the HTML spec (and CodeQL
    // js/bad-tag-filter), but not per CommonMark — marked keeps the block
    // open, so the scans disagree and the toggle bails rather than flip a
    // line marked never rendered as a task.
    const md = '<!--\n- [ ] hidden\n--!>\n- [ ] real';
    expect(toggleTaskAtIndex(md, 0)).toBeNull();
  });

  it('does not count `- [ ]` without following content', () => {
    const md = '- [ ]\n- [ ] real';
    expect(toggleTaskAtIndex(md, 0)).toBe('- [ ]\n- [x] real');
  });

  it('returns null for out-of-range indices', () => {
    expect(toggleTaskAtIndex('- [ ] a', 1)).toBeNull();
    expect(toggleTaskAtIndex('- [ ] a', -1)).toBeNull();
    expect(toggleTaskAtIndex('no tasks', 0)).toBeNull();
  });

  it('returns null when the scan and marked disagree', () => {
    // `- - [ ] x` is a nested list to marked (2 checkboxes) while the line
    // scan sees only the outer marker (1) — the lexer cross-check bails
    // instead of flipping the wrong line.
    const md = '- - [ ] x\n- [ ] real';
    expect(toggleTaskAtIndex(md, 0)).toBeNull();
  });

  it('keeps surrounding content untouched', () => {
    const md = 'intro\n\n- [ ] a ==important==\n\noutro';
    expect(toggleTaskAtIndex(md, 0)).toBe('intro\n\n- [x] a ==important==\n\noutro');
  });
});
