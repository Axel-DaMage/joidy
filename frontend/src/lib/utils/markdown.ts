/**
 * Markdown rendering utility extracted from NoteEditor for testability (#369).
 *
 * Converts markdown → HTML via `marked` (GFM + syntax highlighting via
 * highlight.js), pre-processes Obsidian wikilinks, and sanitizes the output
 * with DOMPurify.
 */
import { get } from 'svelte/store';
import { t } from 'svelte-i18n';
import { Marked, Renderer } from 'marked';
import DOMPurify from 'dompurify';
// highlight.js/lib/core + an allowlist: the default `highlight.js` entry
// bundles all ~190 language grammars (~900 kB) into the markdown chunk (#1311).
import hljs from 'highlight.js/lib/core';
import hlBash from 'highlight.js/lib/languages/bash';
import hlC from 'highlight.js/lib/languages/c';
import hlCpp from 'highlight.js/lib/languages/cpp';
import hlCsharp from 'highlight.js/lib/languages/csharp';
import hlCss from 'highlight.js/lib/languages/css';
import hlDiff from 'highlight.js/lib/languages/diff';
import hlDockerfile from 'highlight.js/lib/languages/dockerfile';
import hlGo from 'highlight.js/lib/languages/go';
import hlGraphql from 'highlight.js/lib/languages/graphql';
import hlIni from 'highlight.js/lib/languages/ini';
import hlJava from 'highlight.js/lib/languages/java';
import hlJavascript from 'highlight.js/lib/languages/javascript';
import hlJson from 'highlight.js/lib/languages/json';
import hlKotlin from 'highlight.js/lib/languages/kotlin';
import hlMarkdown from 'highlight.js/lib/languages/markdown';
import hlPhp from 'highlight.js/lib/languages/php';
import hlPlaintext from 'highlight.js/lib/languages/plaintext';
import hlPython from 'highlight.js/lib/languages/python';
import hlRuby from 'highlight.js/lib/languages/ruby';
import hlRust from 'highlight.js/lib/languages/rust';
import hlShell from 'highlight.js/lib/languages/shell';
import hlSql from 'highlight.js/lib/languages/sql';
import hlSwift from 'highlight.js/lib/languages/swift';
import hlTypescript from 'highlight.js/lib/languages/typescript';
import hlXml from 'highlight.js/lib/languages/xml';
import hlYaml from 'highlight.js/lib/languages/yaml';

hljs.registerLanguage('bash', hlBash);
hljs.registerLanguage('c', hlC);
hljs.registerLanguage('cpp', hlCpp);
hljs.registerLanguage('csharp', hlCsharp);
hljs.registerLanguage('css', hlCss);
hljs.registerLanguage('diff', hlDiff);
hljs.registerLanguage('dockerfile', hlDockerfile);
hljs.registerLanguage('go', hlGo);
hljs.registerLanguage('graphql', hlGraphql);
hljs.registerLanguage('ini', hlIni);
hljs.registerLanguage('java', hlJava);
hljs.registerLanguage('javascript', hlJavascript);
hljs.registerLanguage('json', hlJson);
hljs.registerLanguage('kotlin', hlKotlin);
hljs.registerLanguage('markdown', hlMarkdown);
hljs.registerLanguage('php', hlPhp);
hljs.registerLanguage('plaintext', hlPlaintext);
hljs.registerLanguage('python', hlPython);
hljs.registerLanguage('ruby', hlRuby);
hljs.registerLanguage('rust', hlRust);
hljs.registerLanguage('shell', hlShell);
hljs.registerLanguage('sql', hlSql);
hljs.registerLanguage('swift', hlSwift);
hljs.registerLanguage('typescript', hlTypescript);
hljs.registerLanguage('xml', hlXml);
hljs.registerLanguage('yaml', hlYaml);
import { BASE } from '$lib/api';
import { getToken } from '$lib/stores/session';

// Configure a dedicated Marked instance with GFM and syntax highlighting via
// highlight.js. A fresh instance (instead of `marked.use()` on the global
// singleton) keeps this renderer from leaking into other marked callers and
// vice versa (#1317).
const renderer = new Renderer();
renderer.code = ({ text, lang }) => {
  const language = lang && hljs.getLanguage(lang) ? lang : '';
  let highlighted: string;
  try {
    highlighted = language
      ? hljs.highlight(text, { language }).value
      : hljs.highlightAuto(text).value;
  } catch {
    highlighted = text;
  }
  return `<pre><code class="hljs language-${language || 'auto'}">${highlighted}</code></pre>`;
};
// Markdown-rendered images get lazy loading + async decoding so note bodies
// with many `/uploads/` images do not eager-load every one (#2296). Delegate
// to the prototype default — `this` is the parser-wired renderer marked
// invokes overrides on, so its URL/attribute escaping is preserved — and
// inject the attributes into the emitted <img>.
renderer.image = function (token) {
  return Renderer.prototype.image
    .call(this, token)
    .replace('<img ', '<img loading="lazy" decoding="async" ');
};
const mdParser = new Marked({ gfm: true, breaks: true });
mdParser.use({ renderer });

// Configure DOMPurify for safe markdown rendering — only when a DOM exists.
// Without `window` (SSR), dompurify@3 is a stub whose `sanitize` returns input
// untouched, so its configuration is meaningless there and renderMarkdown must
// never emit markup (#1317).
// NOTE: `rel` is intentionally NOT in ALLOWED_ATTR — a rendered note could
// otherwise carry `target="_blank" rel="opener"` (reverse tabnabbing). Instead
// the hook below forces a safe `rel` on every anchor that sets `target`.
if (typeof window !== 'undefined') {
  DOMPurify.setConfig({
    ALLOWED_TAGS: [
      'p',
      'br',
      'strong',
      'em',
      'a',
      'ul',
      'ol',
      'li',
      'h1',
      'h2',
      'h3',
      'h4',
      'h5',
      'h6',
      'pre',
      'code',
      'blockquote',
      'table',
      'thead',
      'tbody',
      'tr',
      'th',
      'td',
      'span',
      'div',
      'hr',
      'img',
      'del',
      'ins',
      'sup',
      'sub',
    ],
    // `loading`/`decoding` are emitted by the renderer on <img> (lazy
    // loading, #2296) and must survive sanitization.
    ALLOWED_ATTR: ['href', 'target', 'src', 'alt', 'class', 'data-title', 'loading', 'decoding'],
    // http(s)/mailto plus relative URLs only — file:, data:, javascript:
    // and other schemes must never survive into rendered app content.
    ALLOWED_URI_REGEXP: /^(?:(?:https?|mailto):|[^a-z]|[a-z+.-]+(?:[^a-z+.\-:]|$))/i,
  });

  // After attribute sanitization, force `rel="noopener noreferrer"` on any
  // anchor that opens/navigates a browsing context via `target`, so a crafted
  // `rel="opener"` can never retain `window.opener` (reverse tabnabbing).
  // `localName` matches both HTML (`<A>`) and SVG (`<a>`) anchors.
  DOMPurify.addHook('afterSanitizeAttributes', (node) => {
    if (node.localName === 'a' && node.hasAttribute('target')) {
      node.setAttribute('rel', 'noopener noreferrer');
    }
  });
}

/** Escape `& < > " '` so untrusted text can be interpolated into HTML. */
export function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * Extract Obsidian wikilinks (`[[title]]` or `[[title|alias]]`) into escaped
 * HTML spans, leaving inert placeholders behind for the marked/DOMPurify
 * pipeline (#1317).
 *
 * Title/alias are note-author-controlled. Building the span *after*
 * sanitization (see `injectWikilinks`) guarantees the fields stay escaped
 * literals: before, they were interpolated into markup upstream of marked,
 * so `[[x|<img …>]]` injected allowlisted tags that survived DOMPurify.
 */
const WIKILINK_TOKEN = '@@JOIDY_WIKILINK_';

/**
 * `[[Contact:Name]]` (case-insensitive prefix) links to a Google contact
 * instead of a note (#43). The rendered span keeps class `wikilink` plus
 * `wikilink-contact` so click handlers can route to /contactos; `data-title`
 * carries the bare contact name (prefix stripped), while the visible text
 * stays exactly what the author wrote (alias or full title).
 */
const CONTACT_LINK_PREFIX = /^contact\s*:\s*/i;

function extractWikilinks(md: string): { md: string; spans: string[] } {
  const spans: string[] = [];
  const out = md.replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_match, title, alias) => {
    const rawTitle = String(title).trim();
    const display = escapeHtml(alias || title);
    const contactName = rawTitle.replace(CONTACT_LINK_PREFIX, '').trim();
    if (contactName !== rawTitle && contactName !== '') {
      spans.push(
        `<span class="wikilink wikilink-contact" data-title="${escapeHtml(contactName)}">${display}</span>`
      );
    } else {
      spans.push(`<span class="wikilink" data-title="${escapeHtml(rawTitle)}">${display}</span>`);
    }
    return `${WIKILINK_TOKEN}${spans.length - 1}@@`;
  });
  return { md: out, spans };
}

/** Swap wikilink placeholders for their escaped spans after sanitization. */
function injectWikilinks(html: string, spans: string[]): string {
  let out = html;
  for (let i = 0; i < spans.length; i++) {
    out = out.replace(`${WIKILINK_TOKEN}${i}@@`, spans[i]);
  }
  return out;
}

/**
 * Obsidian callouts (`> [!type]` blocks, #2528) — same two-phase
 * token-placeholder pattern as wikilinks: {@link extractCallouts} runs before
 * marked and leaves inert `@@JOIDY_CALLOUT_n@@` tokens, {@link injectCallouts}
 * swaps in the finished markup after DOMPurify. The callout body is itself
 * parsed through `mdParser` + `DOMPurify.sanitize`, so nested markdown works
 * and note-author content never reaches the output unescaped.
 */

/** Obsidian callout aliases → canonical type (drives `callout-<type>` class). */
const CALLOUT_ALIASES: Record<string, string> = {
  note: 'note',
  abstract: 'abstract',
  summary: 'abstract',
  tldr: 'abstract',
  info: 'info',
  todo: 'todo',
  tip: 'tip',
  hint: 'tip',
  important: 'tip',
  success: 'success',
  check: 'success',
  done: 'success',
  question: 'question',
  help: 'question',
  faq: 'question',
  warning: 'warning',
  caution: 'warning',
  attention: 'warning',
  failure: 'failure',
  fail: 'failure',
  missing: 'failure',
  danger: 'danger',
  error: 'danger',
  bug: 'bug',
  example: 'example',
  quote: 'quote',
  cite: 'quote',
};

const CALLOUT_TOKEN = '@@JOIDY_CALLOUT_';

// `> [!type]` / `> [!type]-` (folded) / `> [!type]+` (expanded) + optional
// title. The type charset is strict (alnum + hyphen) so `[!x<img …>]` can
// never match and stays an ordinary blockquote (#2528 XSS criterion).
const CALLOUT_MARKER_RE = /^[ \t]{0,3}>[ \t]*\[!([A-Za-z0-9-]+)\]([+-])?[ \t]*(.*)$/;
const CALLOUT_BODY_LINE_RE = /^[ \t]{0,3}>/;
const CALLOUT_FENCE_RE = /^[ \t]{0,3}(`{3,}|~{3,})/;

/** Build the `<div class="callout …">` markup injected after sanitization. */
function buildCalloutHtml(
  type: string,
  fold: string | undefined,
  titleRaw: string,
  bodyLines: string[]
): string {
  const lower = type.toLowerCase();
  const canonical = CALLOUT_ALIASES[lower] ?? lower;
  const classes = ['callout', `callout-${canonical}`];
  if (fold === '-') classes.push('callout-folded');
  else if (fold === '+') classes.push('callout-expanded');

  const title = titleRaw.trim();
  // Titles default to the (canonical) type name, as in Obsidian. Author
  // titles render as inline markdown — sanitized, so markup cannot inject.
  const titleHtml = title
    ? DOMPurify.sanitize(String(mdParser.parseInline(title)))
    : escapeHtml(canonical.charAt(0).toUpperCase() + canonical.slice(1));

  const bodyMd = bodyLines.join('\n').trim();
  const bodyHtml = bodyMd ? DOMPurify.sanitize(String(mdParser.parse(bodyMd))) : '';
  return (
    `<div class="${classes.join(' ')}">` +
    `<div class="callout-title">${titleHtml}</div>` +
    `<div class="callout-body">${bodyHtml}</div></div>`
  );
}

/**
 * Extract `> [!type]` callout blocks, replacing each with a standalone
 * placeholder line. Marker lines inside fenced code blocks are left alone so
 * documentation of the syntax itself is not consumed.
 */
function extractCallouts(md: string): { md: string; callouts: string[] } {
  const callouts: string[] = [];
  const lines = md.split('\n');
  const out: string[] = [];
  let fenceChar = '';
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const fence = CALLOUT_FENCE_RE.exec(line);
    if (fence) {
      if (!fenceChar) fenceChar = fence[1][0];
      else if (fence[1][0] === fenceChar) fenceChar = '';
      out.push(line);
      continue;
    }
    if (fenceChar) {
      out.push(line);
      continue;
    }
    const m = CALLOUT_MARKER_RE.exec(line);
    if (!m) {
      out.push(line);
      continue;
    }
    const bodyLines: string[] = [];
    while (i + 1 < lines.length && CALLOUT_BODY_LINE_RE.test(lines[i + 1])) {
      i++;
      bodyLines.push(lines[i].replace(/^[ \t]{0,3}>[ \t]?/, ''));
    }
    callouts.push(buildCalloutHtml(m[1], m[2], m[3], bodyLines));
    // Blank lines around the token keep it a standalone <p> even when the
    // callout directly abutted other text.
    out.push('', `${CALLOUT_TOKEN}${callouts.length - 1}@@`, '');
  }
  return { md: out.join('\n'), callouts };
}

/** Swap callout placeholders for their markup after sanitization. */
function injectCallouts(html: string, callouts: string[]): string {
  let out = html;
  for (let i = 0; i < callouts.length; i++) {
    const token = `${CALLOUT_TOKEN}${i}@@`;
    // Unwrap the <p> marked put around the standalone token so the callout
    // <div> does not nest inside a paragraph (invalid HTML).
    out = out.replace(`<p>${token}</p>`, callouts[i]);
    out = out.replace(token, callouts[i]);
  }
  return out;
}

/**
 * Tag `<blockquote>` elements in marked output whose first line is a callout
 * marker (`[!type]`, optional `-`/`+` fold) with `data-callout` attributes so
 * the WYSIWYG editor can style them (#2528). The marker text is kept in the
 * document: TipTap models callouts as ordinary blockquotes and the turndown
 * mirror round-trips `> [!type]` verbatim.
 */
export function tagCalloutBlockquotes(html: string): string {
  return html.replace(
    /<blockquote>(\s*<p>)\[!([A-Za-z0-9-]+)\]([+-])?/g,
    (_match, pTag: string, type: string, fold: string | undefined) => {
      const foldAttr = fold ? ` data-callout-fold="${fold === '-' ? 'collapsed' : 'expanded'}"` : '';
      return `<blockquote data-callout="${type.toLowerCase()}"${foldAttr}>${pTag}[!${type}]${fold ?? ''}`;
    }
  );
}

/**
 * Inverse of turndown's `\[`/`\]` escaping for callout markers: `> \[!note\]`
 * corrupts the Obsidian syntax on WYSIWYG save (#2528). Only markers at the
 * start of a blockquote line are restored — all other escaped brackets stay
 * as the user (and turndown) wrote them.
 */
export function restoreCalloutMarkers(md: string): string {
  return md.replace(
    /^((?:>[ ]*)+)\\\[!(?<type>[A-Za-z0-9-]+)\\\]/gm,
    (_match, prefix: string, type: string) => `${prefix}[!${type}]`
  );
}

/**
 * `/uploads/` is auth-gated (#1279): the API requires a valid JWT as an
 * `Authorization: Bearer` header or a `?token=` query param (see
 * SafeStaticFiles in api/main.py — same pattern as the `/ws` endpoint).
 * `<img>`/`<a>` elements rendered from markdown cannot send headers, so the
 * session token is appended to upload URLs at render time; stored markdown
 * keeps clean, token-free URLs.
 *
 * Only URLs on our own API origin (or root-relative `/uploads/...`) are
 * rewritten — appending the JWT to a foreign `/uploads/` path would leak it
 * to that host.
 */
const UPLOADS_URL_PATTERN = new RegExp(
  `(src|href)="((?:${BASE.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')})?/uploads/[^"]*)"`,
  'g'
);

/**
 * Append the session JWT as `?token=` to `/uploads/` src/href URLs in a
 * rendered-HTML string. No-op when there is no session token (e.g. SSR or
 * logged out — auth is also bypassed in dev without AUTH_PASSWORD).
 */
export function authorizeUploadUrls(html: string): string {
  const token = getToken();
  if (!token) return html;
  return html.replace(UPLOADS_URL_PATTERN, (match, attr: string, url: string) => {
    if (/[?&]token=/.test(url)) return match;
    const sep = url.includes('?') ? '&' : '?';
    return `${attr}="${url}${sep}token=${encodeURIComponent(token)}"`;
  });
}

/**
 * Inverse of {@link authorizeUploadUrls}: strip injected `?token=` params
 * from `/uploads/` URLs in rendered HTML. WysiwygEditor runs this before
 * serializing back to markdown so the JWT is never persisted into note
 * content or synced to the vault.
 */
export function stripUploadAuth(html: string): string {
  return html
    .replace(/(\/uploads\/[^"'\s?]+)\?token=[^"'\s&]*/g, '$1')
    .replace(/(\/uploads\/[^"'\s]*?)(?:&|&amp;)token=[^"'\s&]*/g, '$1');
}

/**
 * Render markdown to sanitized HTML.
 *
 * @param md        - Raw markdown string
 * @param options   - Optional flags
 * @param options.hideTagsLine - Remove `# Tags: ...` lines before rendering
 * @param options.hasTags      - Whether tags exist (only strips tags line if true)
 */
export function renderMarkdown(
  md: string,
  options: { hideTagsLine?: boolean; hasTags?: boolean } = {}
): string {
  if (!md.trim()) {
    return `<p style="color:var(--text-muted);font-style:italic;">${get(t)('noteEditor.previewEmpty')}</p>`;
  }

  let preprocessed = md;
  if (options.hideTagsLine && options.hasTags) {
    preprocessed = preprocessed.replace(/^#\s*Tags?:\s*.*$/gim, '');
  }

  // Wikilinks first so `[[…]]` inside callout bodies also becomes a token and
  // survives the callout body's own marked pass below (#2528).
  const { md: wikilinkTokenized, spans } = extractWikilinks(preprocessed);
  const { md: tokenized, callouts } = extractCallouts(wikilinkTokenized);

  const html = String(mdParser.parse(tokenized));
  // Without a DOM, dompurify@3 returns the input unsanitized — never emit that
  // markup. Rendering is client-side only, so an empty string is the safe
  // SSR fallback (#1317).
  if (typeof window === 'undefined') return '';
  // Callouts inject before wikilinks: callout markup can itself carry
  // wikilink tokens (a `[[…]]` in the body or title) that the wikilink pass
  // must still find.
  const withCallouts = injectCallouts(DOMPurify.sanitize(html), callouts);
  return authorizeUploadUrls(injectWikilinks(withCallouts, spans));
}
