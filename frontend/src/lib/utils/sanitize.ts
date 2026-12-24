/**
 * HTML sanitization shared outside Gmail (#1950): Google Calendar event
 * descriptions arrive as raw HTML and must pass through DOMPurify before
 * any `{@html}` render. Never interpolate `CalendarEvent.description`
 * directly.
 */
import DOMPurify from 'dompurify';

// ── Detection ────────────────────────────────────────────────────────────────

/**
 * True when a description contains HTML markup worth rendering as formatted
 * (Google event descriptions) instead of as plain text. Deliberately narrow:
 * it only fires on known tag names, so prose like "a < b" or "x > y" is
 * never mistaken for HTML.
 */
const HTML_TAG_RE =
  /<(?:a|abbr|b|blockquote|br|caption|center|code|col|colgroup|dd|del|div|dl|dt|em|font|h[1-6]|hr|i|img|ins|li|ol|p|pre|s|small|span|strike|strong|sub|sup|table|tbody|td|tfoot|th|thead|tr|u|ul)\b(?:\s[^<>]*)?\/?>/i;

export function looksLikeHtml(text: string | null | undefined): boolean {
  if (!text) return false;
  return HTML_TAG_RE.test(text);
}

// ── Sanitization ─────────────────────────────────────────────────────────────

/**
 * Formatting-only allowlist for event descriptions: structure and inline
 * emphasis survive, active content (`script`, `iframe`, `object`, `style`,
 * `svg`, event handlers, `javascript:` URLs) and presentational attributes
 * (`style`, `class`) do not. Tags outside the allowlist are unwrapped,
 * keeping their text.
 */
const EVENT_ALLOWED_TAGS = [
  'a',
  'b',
  'blockquote',
  'br',
  'code',
  'del',
  'div',
  'em',
  'h1',
  'h2',
  'h3',
  'h4',
  'h5',
  'h6',
  'hr',
  'i',
  'ins',
  'li',
  'ol',
  'p',
  'pre',
  's',
  'small',
  'span',
  'strike',
  'strong',
  'sub',
  'sup',
  'u',
  'ul',
];

const EVENT_ALLOWED_ATTR = ['href', 'title', 'dir', 'lang'];

// DOMPurify hooks are global per instance, so the event-specific "force
// target=_blank" rule is gated behind a flag that is only true inside
// sanitizeEventHtml (sanitize is synchronous). Without the gate the hook
// would also rewrite Gmail links, which keep their sender's target.
let eventLinksForceTarget = false;
let hooksRegistered = false;

function ensureHooks(): void {
  if (hooksRegistered) return;
  hooksRegistered = true;
  DOMPurify.addHook('afterSanitizeAttributes', (node) => {
    if (node.localName !== 'a') return;
    if (eventLinksForceTarget && node.hasAttribute('href')) {
      node.setAttribute('target', '_blank');
      node.setAttribute('rel', 'noopener noreferrer');
    } else if (node.hasAttribute('target')) {
      node.setAttribute('rel', 'noopener noreferrer');
    }
  });
}

/**
 * Sanitize a Google Calendar event description for `{@html}` rendering.
 * Links open in a new tab with `rel="noopener noreferrer"` — the app is an
 * SPA, so same-tab navigation would discard its state. Returns '' without a
 * DOM: dompurify@3's `sanitize` is an unsanitized passthrough under SSR, so
 * emitting it would defeat the point (same guard as sanitizeEmailHtml).
 */
export function sanitizeEventHtml(html: string | null | undefined): string {
  if (!html) return '';
  if (typeof window === 'undefined') return '';
  ensureHooks();
  eventLinksForceTarget = true;
  try {
    return DOMPurify.sanitize(html, {
      ALLOWED_TAGS: EVENT_ALLOWED_TAGS,
      ALLOWED_ATTR: EVENT_ALLOWED_ATTR,
    });
  } finally {
    eventLinksForceTarget = false;
  }
}

/**
 * Plain-text projection of an HTML description, for flows that store or show
 * plain text (e.g. the goal-from-event seed). `<br>` and block elements
 * become newlines, scripts/styles are dropped, entities are decoded. Plain
 * text passes through untouched.
 */
export function htmlToPlainText(html: string | null | undefined): string {
  if (!html) return '';
  if (!looksLikeHtml(html)) return html;
  if (typeof window === 'undefined') return html;
  const doc = new DOMParser().parseFromString(html, 'text/html');
  const body = doc.body;
  if (!body) return '';
  // Remove non-rendered elements before reading textContent — DOMParser does
  // not execute scripts, but their source must not leak into plain text.
  body
    .querySelectorAll('script, style, noscript, template')
    .forEach((el) => el.remove());
  body
    .querySelectorAll('br')
    .forEach((br) => br.replaceWith(doc.createTextNode('\n')));
  body
    .querySelectorAll(
      'p, div, li, ul, ol, h1, h2, h3, h4, h5, h6, blockquote, pre, tr, table',
    )
    .forEach((el) => el.append(doc.createTextNode('\n')));
  return (body.textContent ?? '')
    .replace(/[ \t]+\n/g, '\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}