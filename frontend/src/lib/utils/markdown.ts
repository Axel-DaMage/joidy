/**
 * Markdown rendering utility extracted from NoteEditor for testability (#369).
 *
 * Converts markdown → HTML via `marked` (GFM + syntax highlighting via
 * highlight.js), pre-processes Obsidian wikilinks, and sanitizes the output
 * with DOMPurify.
 */
import { get } from 'svelte/store';
import { t } from 'svelte-i18n';
import { Marked, Renderer, type Token, type Tokens } from 'marked';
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
// Task lists (#2619): mark GFM checkboxes so the DOMPurify hook below can
// let ONLY these `<input>` elements through — raw `<input>` markup in note
// text stays stripped. The checkbox is enabled (not `disabled`) so the
// preview can toggle it; `task-list-item` on the <li> feeds the preview
// styles already in place.
renderer.checkbox = ({ checked }) =>
  `<input class="task-checkbox" type="checkbox"${checked ? ' checked=""' : ''}> `;
renderer.listitem = function (token) {
  const inner = this.parser.parse(token.tokens);
  return token.task ? `<li class="task-list-item">${inner}</li>\n` : `<li>${inner}</li>\n`;
};
const mdParser = new Marked({ gfm: true, breaks: true });
mdParser.use({ renderer });
// Obsidian `==highlight==` → <mark> (#2619). An inline extension keeps the
// syntax out of code spans automatically, leaves unclosed `==` literal, and
// lets the inner content parse as regular inline markdown (sanitized by the
// same DOMPurify pass as everything else).
mdParser.use({
  extensions: [
    {
      name: 'markHighlight',
      level: 'inline',
      start(src: string) {
        const i = src.indexOf('==');
        return i < 0 ? undefined : i;
      },
      tokenizer(src: string) {
        const match = /^==([^=\s](?:[^=]*[^\s=])?)==/.exec(src);
        if (!match) return undefined;
        return {
          type: 'markHighlight',
          raw: match[0],
          tokens: this.lexer.inline(match[1]),
        };
      },
      renderer(token) {
        const t = token as { tokens: Token[] };
        return `<mark>${this.parser.parseInline(t.tokens)}</mark>`;
      },
    },
  ],
});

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
      'mark',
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

  // `input` stays banned globally — raw <input> markup in note text must be
  // stripped (#2619). The single exception is marked's task-list checkbox,
  // identified structurally: tagged `task-checkbox` by the checkbox renderer
  // override, `type="checkbox"`, nested inside a list item. Anything else
  // keeps being removed.
  DOMPurify.addHook('uponSanitizeElement', (node, hookEvent) => {
    if (hookEvent.tagName !== 'input' || !(node instanceof Element)) return;
    if (
      node.classList.contains('task-checkbox') &&
      node.getAttribute('type') === 'checkbox' &&
      node.closest('li')
    ) {
      hookEvent.allowedTags.input = true;
    }
  });

  // `type`/`checked` are not in the global ALLOWED_ATTR — force-keep them
  // only on task checkboxes so checkbox state survives without loosening
  // the attribute policy for any other element.
  DOMPurify.addHook('uponSanitizeAttribute', (node, hookEvent) => {
    if (
      node.localName === 'input' &&
      node.classList.contains('task-checkbox') &&
      (hookEvent.attrName === 'type' || hookEvent.attrName === 'checked')
    ) {
      hookEvent.forceKeepAttr = true;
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
const EMBED_TOKEN = '@@JOIDY_EMBED_';

/**
 * `[[Contact:Name]]` (case-insensitive prefix) links to a Google contact
 * instead of a note (#43). The rendered span keeps class `wikilink` plus
 * `wikilink-contact` so click handlers can route to /contactos; `data-title`
 * carries the bare contact name (prefix stripped), while the visible text
 * stays exactly what the author wrote (alias or full title).
 */
const CONTACT_LINK_PREFIX = /^contact\s*:\s*/i;

/**
 * Authenticated API route that streams vault files (#2495). Vault-relative
 * markdown references (`![](attachments/x.png)`, `![[x.png]]`) resolve here
 * at render time — the stored markdown stays portable plain vault paths.
 */
const VAULT_FILES_ROUTE = '/vault/files/';

/** Raster image extensions rendered inline as `<img>`; every other vault
 *  embed becomes a download link. Mirrors `_INLINE_EXTENSIONS` in
 *  api/routers/upload.py — the endpoint forces the rest to
 *  `Content-Disposition: attachment` anyway (#1279). */
const VAULT_IMAGE_EXTENSIONS = new Set(['.jpg', '.jpeg', '.png', '.gif', '.webp', '.avif']);

/**
 * Build the authenticated render URL for a vault-relative path. Each segment
 * is URI-encoded (already-encoded input is decoded first so `%20` never
 * double-encodes); the API route re-decodes and confines it server-side.
 */
export function vaultFileUrl(vaultPath: string): string {
  const encoded = vaultPath
    .split('/')
    .map((segment) => {
      try {
        return encodeURIComponent(decodeURIComponent(segment));
      } catch {
        return encodeURIComponent(segment);
      }
    })
    .join('/');
  return `${BASE}${VAULT_FILES_ROUTE}${encoded}`;
}

/** True when an `![[target]]` embed names a file (has an extension that is
 *  not `.md`) rather than a note. Note embeds keep the wikilink rendering. */
function isVaultFileEmbedTarget(target: string): boolean {
  const leaf = target.split('/').pop() ?? '';
  const dot = leaf.lastIndexOf('.');
  if (dot <= 0) return false;
  return leaf.slice(dot).toLowerCase() !== '.md';
}

function buildVaultEmbed(target: string, alias: string | undefined): string {
  const url = vaultFileUrl(target);
  const label = alias || target.split('/').pop() || target;
  const leaf = target.split('/').pop() ?? '';
  const ext = leaf.slice(leaf.lastIndexOf('.')).toLowerCase();
  if (VAULT_IMAGE_EXTENSIONS.has(ext)) {
    return `<img src="${escapeHtml(url)}" alt="${escapeHtml(label)}" loading="lazy" decoding="async">`;
  }
  return `<a href="${escapeHtml(url)}">${escapeHtml(label)}</a>`;
}

function extractWikilinks(md: string): { md: string; spans: string[]; embeds: string[] } {
  const spans: string[] = [];
  const embeds: string[] = [];
  const out = md.replace(
    /(!?)\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g,
    (_match, bang: string, title, alias) => {
      const rawTitle = String(title).trim();
      // Obsidian embed syntax `![[file]]` (#2495): file targets become
      // <img>/<a> against /vault/files/*; `![[note]]` stays a wikilink and
      // the '!' prefix is preserved as literal text.
      if (bang === '!' && isVaultFileEmbedTarget(rawTitle)) {
        embeds.push(buildVaultEmbed(rawTitle, alias));
        return `${EMBED_TOKEN}${embeds.length - 1}@@`;
      }
      const display = escapeHtml(alias || title);
      const contactName = rawTitle.replace(CONTACT_LINK_PREFIX, '').trim();
      if (contactName !== rawTitle && contactName !== '') {
        spans.push(
          `<span class="wikilink wikilink-contact" data-title="${escapeHtml(contactName)}">${display}</span>`
        );
      } else {
        spans.push(`<span class="wikilink" data-title="${escapeHtml(rawTitle)}">${display}</span>`);
      }
      return `${bang}${WIKILINK_TOKEN}${spans.length - 1}@@`;
    }
  );
  return { md: out, spans, embeds };
}

/** Swap wikilink/embed placeholders for their escaped markup after sanitization. */
function injectWikilinks(html: string, spans: string[], embeds: string[] = []): string {
  let out = html;
  for (let i = 0; i < spans.length; i++) {
    out = out.replace(`${WIKILINK_TOKEN}${i}@@`, spans[i]);
  }
  for (let i = 0; i < embeds.length; i++) {
    out = out.replace(`${EMBED_TOKEN}${i}@@`, embeds[i]);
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
 * Inverse of turndown's `\[`/`\]` escaping for wikilinks and embeds: literal
 * `[[target]]` / `![[file]]` text in the editor document serializes as
 * `\[\[target\]\]`, which {@link extractWikilinks} can no longer match — a
 * WYSIWYG save would corrupt the Obsidian syntax, turning every link/embed
 * into dead text and dropping its graph edge (#2687).
 *
 * The escaped shape is restored only when the bracket content is a plausible
 * wikilink target — non-empty after unescaping, no `]`/`|` inside the target
 * (same charset {@link extractWikilinks} accepts), bounded in length — and
 * `\X` escapes turndown added inside it (`\*`, `\_`, `\`` …) are undone so
 * titles round-trip verbatim. Fenced code blocks are skipped so code that
 * documents the literal `\[\[…\]\]` escape syntax is never rewritten.
 *
 * Known blind spot: a source containing literal `\[\[x\]\]` escapes renders
 * identically to a real `[[x]]` once marked consumes the backslashes, so the
 * two are indistinguishable inside the editor document and both serialize
 * back to `[[x]]`. Same trade-off {@link restoreCalloutMarkers} already
 * makes for `\[!type\]`.
 */
const WIKILINK_ESCAPED_RE = /(!?)\\\[\\\[([^\]|]{1,300})(?:\|([^\]]{1,300}))?\\\]\\\]/g;
const WIKILINK_FENCE_RE = /^[ \t]{0,3}(?:>[ \t]*)*(`{3,}|~{3,})/;

export function restoreWikilinks(md: string): string {
  let fenceChar = '';
  return md
    .split('\n')
    .map((line) => {
      const fence = WIKILINK_FENCE_RE.exec(line);
      if (fence) {
        if (!fenceChar) fenceChar = fence[1][0];
        else if (fence[1][0] === fenceChar) fenceChar = '';
        return line;
      }
      if (fenceChar) return line;
      return line.replace(
        WIKILINK_ESCAPED_RE,
        (match, bang: string, target: string, alias: string | undefined) => {
          const cleanTarget = target.replace(/\\(.)/g, '$1');
          if (!cleanTarget.trim()) return match;
          const cleanAlias = alias?.replace(/\\(.)/g, '$1');
          return cleanAlias !== undefined
            ? `${bang}[[${cleanTarget}|${cleanAlias}]]`
            : `${bang}[[${cleanTarget}]]`;
        }
      );
    })
    .join('\n');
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
const ESCAPED_BASE = BASE.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

const AUTH_GATED_URL_PATTERN = new RegExp(
  `(src|href)="((?:${ESCAPED_BASE})?/(?:uploads|vault/files)/[^"]*)"`,
  'g'
);

/**
 * Rewrite vault-relative `src`/`href` values — `![](attachments/x.png)`,
 * `[doc](files/doc.pdf)` — to the authenticated `/vault/files/` route on the
 * API origin (#2495). Anything carrying a scheme (`https:`, `mailto:`, …), a
 * root-absolute or protocol-relative path, or a `#fragment` is left alone.
 *
 * Stored markdown keeps portable vault-relative references; resolution to a
 * fetchable URL happens only at render time (same strategy as the `?token=`
 * injection below).
 */
const RELATIVE_VAULT_URL_PATTERN =
  /(src|href)="((?![a-zA-Z][a-zA-Z0-9+.-]*:|\/\/|\/|#)[^"\s][^"]*)"/g;

export function resolveVaultFileUrls(html: string): string {
  return html.replace(RELATIVE_VAULT_URL_PATTERN, (match, attr: string, url: string) => {
    if (!url.trim()) return match;
    return `${attr}="${vaultFileUrl(url)}"`;
  });
}

/**
 * Append the session JWT as `?token=` to auth-gated file URLs (`/uploads/`,
 * `/vault/files/`) in a rendered-HTML string. No-op when there is no session
 * token (e.g. SSR or logged out — auth is also bypassed in dev without
 * AUTH_PASSWORD).
 */
export function authorizeUploadUrls(html: string): string {
  const token = getToken();
  if (!token) return html;
  return html.replace(AUTH_GATED_URL_PATTERN, (match, attr: string, url: string) => {
    if (/[?&]token=/.test(url)) return match;
    const sep = url.includes('?') ? '&' : '?';
    return `${attr}="${url}${sep}token=${encodeURIComponent(token)}"`;
  });
}

/**
 * Inverse of {@link authorizeUploadUrls}: strip injected `?token=` params
 * from `/uploads/` and `/vault/files/` URLs in rendered HTML. WysiwygEditor
 * runs this before serializing back to markdown so the JWT is never
 * persisted into note content or synced to the vault.
 */
export function stripUploadAuth(html: string): string {
  return html
    .replace(/(\/(?:uploads|vault\/files)\/[^"'\s?]+)\?token=[^"'\s&]*/g, '$1')
    .replace(/(\/(?:uploads|vault\/files)\/[^"'\s]*?)(?:&|&amp;)token=[^"'\s&]*/g, '$1');
}

/**
 * Inverse of {@link resolveVaultFileUrls}: turn `/vault/files/<path>` URLs
 * back into the vault-relative path so the WYSIWYG editor serializes
 * portable markdown (`![](attachments/x.png)`) instead of API-origin URLs
 * (#2495). Runs after {@link stripUploadAuth} — any remaining query on the
 * URL is auth material and is dropped.
 */
const VAULT_FILES_URL_PATTERN = new RegExp(
  `(src|href)="(?:${ESCAPED_BASE})?/vault/files/([^"]*)"`,
  'g'
);

export function stripVaultFileUrls(html: string): string {
  return html.replace(VAULT_FILES_URL_PATTERN, (_match, attr: string, url: string) => {
    // Keep the percent-encoded form: decoding would emit literal spaces
    // into the markdown destination, which marked truncates at the space —
    // the embed would die on the next render. vaultFileUrl() is idempotent
    // on already-encoded input, so the round-trip stays stable.
    const path = url.split('?')[0];
    return `${attr}="${path}"`;
  });
}

/**
 * Task-list write-back for the rendered preview checkboxes (#2619).
 *
 * `toggleTaskAtIndex` maps the Nth rendered checkbox (DOM order, 0-based)
 * back to the Nth `- [ ]` / `- [x]` marker in the markdown SOURCE and flips
 * it. The line scan mirrors marked's own task detection — bullet/ordered
 * markers followed by `[ ]`/`[x]`/`[X]` plus whitespace and content on the
 * same line, nested by indentation, quoted (`> - [ ]`) items included — and
 * skips constructs marked would not turn into checkboxes: fenced code,
 * indented code (≥4 columns without an open list, or ≥4 past the current
 * item's content indent), HTML comments and raw HTML blocks. List context
 * is tracked per blockquote level.
 *
 * As a safety net the scan count is cross-checked against marked's own
 * lexer: on any mismatch the toggle bails (returns null) rather than
 * flipping a line that isn't the clicked task.
 */
// Blockquote prefix: first `>` may be indented ≤3 columns; each further `>`
// may follow ≤4 spaces (marked consumes one space after every `>`), so
// `>    >` still opens a nested quote.
const QUOTE_PREFIX = '(?:(?:[ ]{0,3}>)(?:[ ]{0,4}>)*)*';
const TASK_LINE_RE = new RegExp(`^(${QUOTE_PREFIX})([ \\t]*)([-*+]|\\d{1,9}(?!\\d)[.)])([ \\t]+)`);
const TASK_CHECKBOX_RE = /^\[([ xX])\][ \t]+\S/;
const LINE_PREFIX_RE = new RegExp(`^(${QUOTE_PREFIX})([ \\t]*)`);
const TASK_FENCE_RE = /^(`{3,}|~{3,})/;
// Block-level raw HTML openers: comment/PI/declaration/CDATA run to their
// terminator; a lone open/close tag on a line runs to the next blank line;
// script/pre/style/textarea run to their closing tag (marked block rules).
const HTML_TAG_LINE_RE = /^<(\/?)([A-Za-z][A-Za-z0-9-]*)(?:\s[^<>]*)?>[ \t]*$/;
const RAW_BLOCK_OPENERS = [/^<!--/, /^<\?/, /^<![A-Z]/, /^<!\[CDATA\[/];
// HTML comments terminate on `-->` *or* `--!>` (HTML spec; CodeQL
// js/bad-tag-filter). Without `--!>` a `<!-- … --!>` block would keep
// `rawClose` armed past its real end and desync the task scan.
const RAW_BLOCK_CLOSERS = [/--!?>/, /\?>/, />/, /\]\]>/];
const RAW_BLOCK_TAGS = new Set(['script', 'pre', 'style', 'textarea']);

/** Indentation width in columns — a tab advances to the next multiple of 4. */
function indentColumns(s: string): number {
  let col = 0;
  for (const ch of s) col = ch === '\t' ? col + (4 - (col % 4)) : col + 1;
  return col;
}

interface ListLevel {
  markerIndent: number;
  contentIndent: number;
}

/** Count the checkboxes marked emits for `src` — DFS over the token tree. */
function countTaskTokens(src: string): number {
  let count = 0;
  const walk = (tokens: Token[] | undefined) => {
    if (!tokens) return;
    for (const tok of tokens) {
      if (tok.type === 'list') {
        for (const item of (tok as Tokens.List).items) {
          if (item.task) count++;
          walk(item.tokens);
        }
      } else {
        walk((tok as { tokens?: Token[] }).tokens);
      }
    }
  };
  walk(mdParser.lexer(src));
  return count;
}

/**
 * Absolute offsets of the marker state character (the `x`/` ` inside `[]`)
 * of every task line in `src`, in document order.
 *
 * List context is tracked per blockquote depth (`contexts` maps the `>`
 * level to its open list levels) so quoted tasks count. `quoteOpen`
 * mirrors marked's lazy blockquote continuation: after a `>` line, `>`-less
 * lines still belong to the quote until a blank line or a shallow marker
 * line ends it — which is how `> - a\n    - [ ] x` nests inside the quote.
 */
function scanTaskMarkers(src: string): number[] {
  const positions: number[] = [];
  // Keyed by quote depth: `>`, `> >` and `>   >` are levels 1, 2, 2.
  const contexts = new Map<number, ListLevel[]>();
  let fence = '';
  let rawClose: RegExp | null = null;
  let inHtmlBlock = false;
  let quoteOpen = false;
  let quoteDepth = 0;
  let offset = 0;

  const depthOf = (g: string) => (g.match(/>/g) || []).length;

  const stackFor = (ctx: number): ListLevel[] => {
    let stack = contexts.get(ctx);
    if (!stack) {
      stack = [];
      contexts.set(ctx, stack);
    }
    return stack;
  };

  const popDeeper = (stack: ListLevel[], indent: number) => {
    while (stack.length && stack[stack.length - 1].markerIndent > indent) stack.pop();
  };

  /**
   * Evaluate a list-marker match against a context's open list levels.
   * `bracketPos` is the absolute offset of the `[` — the state character
   * sits one char later. `rest` is the text following the marker.
   */
  const processMarker = (
    m: RegExpExecArray,
    ctx: number,
    indent: number,
    rest: string,
    bracketPos: number
  ) => {
    const stack = stackFor(ctx);
    const contentIndent = indent + indentColumns(m[3] + m[4]);
    const top = stack[stack.length - 1];
    // Indented code: ≥4 columns with no open list, or ≥4 past the innermost
    // item's content indent — marked emits <code>, not a task.
    if (indent >= 4 && (!top || indent >= top.contentIndent + 4)) return;
    popDeeper(stack, indent);
    if (stack.length && stack[stack.length - 1].markerIndent === indent) {
      stack[stack.length - 1].contentIndent = contentIndent;
    } else {
      stack.push({ markerIndent: indent, contentIndent });
    }
    if (TASK_CHECKBOX_RE.test(rest)) positions.push(bracketPos + 1);
  };

  for (const line of src.split('\n')) {
    const advance = offset + line.length + 1;
    const prefix = LINE_PREFIX_RE.exec(line)!;
    const content = line.slice(prefix[0].length);
    const postIndent = indentColumns(prefix[2]);
    const fenceMatch = postIndent <= 3 ? TASK_FENCE_RE.exec(content) : null;
    if (fence) {
      if (fenceMatch && fenceMatch[1][0] === fence) fence = '';
    } else if (fenceMatch) {
      fence = fenceMatch[1][0];
    } else if (rawClose) {
      if (rawClose.test(line)) rawClose = null;
    } else if (inHtmlBlock) {
      if (!line.trim()) inHtmlBlock = false;
    } else if (!line.trim()) {
      quoteOpen = false;
    } else {
      let handled = false;
      for (let i = 0; i < RAW_BLOCK_OPENERS.length; i++) {
        if (RAW_BLOCK_OPENERS[i].test(content)) {
          if (!RAW_BLOCK_CLOSERS[i].test(content.slice(2))) rawClose = RAW_BLOCK_CLOSERS[i];
          handled = true;
          break;
        }
      }
      if (!handled) {
        const tag = HTML_TAG_LINE_RE.exec(content);
        if (tag) {
          const name = tag[2].toLowerCase();
          if (!tag[1] && RAW_BLOCK_TAGS.has(name) && !new RegExp(`</${name}`, 'i').test(content)) {
            rawClose = new RegExp(`</${name}`, 'i');
          } else {
            inHtmlBlock = true;
          }
          handled = true;
        }
      }
      if (!handled) {
        if (prefix[1]) {
          // Canonical `>`-prefixed line — processed in its own quote depth.
          quoteOpen = true;
          quoteDepth = depthOf(prefix[1]);
          const m = TASK_LINE_RE.exec(line);
          if (m) {
            processMarker(m, quoteDepth, indentColumns(m[2]), line.slice(m[0].length), offset + m[0].length);
          } else {
            popDeeper(stackFor(quoteDepth), postIndent);
          }
        } else if (quoteOpen && content.startsWith('>')) {
          // A `>` indented ≥4 columns lazily continues a quoted list item as a
          // nested quote — but only while a list is open in that context
          // (otherwise marked folds it into paragraph text).
          const relaxed = TASK_LINE_RE.exec(content);
          if (relaxed && stackFor(quoteDepth).length) {
            processMarker(
              relaxed,
              quoteDepth,
              indentColumns(relaxed[2]),
              content.slice(relaxed[0].length),
              offset + prefix[0].length + relaxed[0].length
            );
          }
        } else if (quoteOpen) {
          // `>`-less line inside an open quote — lazy continuation. Markers
          // may still nest inside a quoted item; non-markers just continue
          // the item's paragraph (marked keeps the quote's levels open).
          const m = TASK_LINE_RE.exec(line);
          const stack = stackFor(quoteDepth);
          const top = stack[stack.length - 1];
          if (m) {
            const indent = indentColumns(m[2]);
            if (indent < 4 && (!top || indent <= top.markerIndent)) {
              // Outdents the quote's content — the quote ends here.
              quoteOpen = false;
              processMarker(m, 0, indent, line.slice(m[0].length), offset + m[0].length);
            } else {
              processMarker(m, quoteDepth, indent, line.slice(m[0].length), offset + m[0].length);
            }
          }
        } else {
          const m = TASK_LINE_RE.exec(line);
          if (m) {
            processMarker(m, 0, indentColumns(m[2]), line.slice(m[0].length), offset + m[0].length);
          } else {
            popDeeper(stackFor(0), postIndent);
          }
        }
      }
    }
    offset = advance;
  }
  return positions;
}

/**
 * Flip the `index`-th task checkbox (0-based, in rendered/document order) in
 * the markdown source: `[ ]`/`[X]`/`[x]` → `[ ]` or `[x]`. Returns the
 * updated markdown, or null when the index is out of range or the source
 * scan disagrees with marked on how many task items exist.
 */
export function toggleTaskAtIndex(md: string, index: number): string | null {
  if (index < 0) return null;
  const positions = scanTaskMarkers(md);
  if (positions.length !== countTaskTokens(md) || index >= positions.length) {
    return null;
  }
  const pos = positions[index];
  const flipped = md[pos] === ' ' ? 'x' : ' ';
  return md.slice(0, pos) + flipped + md.slice(pos + 1);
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
  const { md: wikilinkTokenized, spans, embeds } = extractWikilinks(preprocessed);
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
  return authorizeUploadUrls(
    resolveVaultFileUrls(injectWikilinks(withCallouts, spans, embeds))
  );
}
