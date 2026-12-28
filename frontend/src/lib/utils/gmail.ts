/**
 * Gmail client helpers (#42): inbound-HTML sanitization, address parsing,
 * date/size formatting and base64 attachment plumbing for the /gmail page.
 *
 * SECURITY: `GmailMessage.body_html` is RAW HTML produced by remote senders —
 * it must pass through {@link sanitizeEmailHtml} (DOMPurify) before any
 * `{@html}` render. Never interpolate it directly.
 */
import DOMPurify from 'dompurify';
import { api, type GmailAttachmentMeta, type GmailMessage } from '$lib/api';

// ── HTML sanitization ────────────────────────────────────────────────────────

/**
 * Email-safe tag allowlist. Covers the structure real HTML mail needs
 * (tables, lists, inline formatting, images) while excluding active content
 * (`script`, `iframe`, `object`, `embed`, `form`, `style`, `svg`, `math`).
 */
const EMAIL_ALLOWED_TAGS = [
  'a',
  'abbr',
  'b',
  'blockquote',
  'br',
  'caption',
  'center',
  'cite',
  'code',
  'col',
  'colgroup',
  'dd',
  'del',
  'details',
  'dfn',
  'div',
  'dl',
  'dt',
  'em',
  'figcaption',
  'figure',
  'font',
  'h1',
  'h2',
  'h3',
  'h4',
  'h5',
  'h6',
  'hr',
  'i',
  'img',
  'ins',
  'kbd',
  'li',
  'mark',
  'ol',
  'p',
  'pre',
  'q',
  's',
  'samp',
  'small',
  'span',
  'strike',
  'strong',
  'sub',
  'summary',
  'sup',
  'table',
  'tbody',
  'td',
  'tfoot',
  'th',
  'thead',
  'time',
  'tr',
  'u',
  'ul',
  'var',
  'wbr',
];

/**
 * Attribute allowlist — deliberately excludes `style`, `class` and `id`:
 * sender-controlled CSS enables UI-redress (fixed overlays covering the app)
 * and class collisions with app styles, with no sanitization safety net for
 * CSS contents. Presentational attributes (width/align/bgcolor/…) keep
 * table-based mail readable.
 */
const EMAIL_ALLOWED_ATTR = [
  'href',
  'src',
  'alt',
  'title',
  'width',
  'height',
  'align',
  'valign',
  'colspan',
  'rowspan',
  'bgcolor',
  'color',
  'face',
  'size',
  'border',
  'cellpadding',
  'cellspacing',
  'cite',
  'datetime',
  'dir',
  'lang',
  'start',
  'type',
  'reversed',
  'span',
  'scope',
  'abbr',
  'headers',
  'target',
];

let relHookRegistered = false;

/**
 * Sanitize inbound email HTML for `{@html}` rendering.
 *
 * - Per-call config keeps this independent of the global DOMPurify profile
 *   used by `renderMarkdown` (markdown.ts) — neither clobbers the other.
 * - A global `afterSanitizeAttributes` hook forces `rel="noopener noreferrer"`
 *   on `target` links (reverse-tabnabbing guard, same rule as markdown.ts).
 *   Idempotent if markdown.ts's identical hook is also registered.
 * - Returns '' without a DOM: dompurify@3's `sanitize` is an unsanitized
 *   passthrough under SSR, so emitting it would defeat the point (#1317).
 */
export function sanitizeEmailHtml(html: string | null | undefined): string {
  if (!html) return '';
  if (typeof window === 'undefined') return '';
  if (!relHookRegistered) {
    relHookRegistered = true;
    DOMPurify.addHook('afterSanitizeAttributes', (node) => {
      if (node.localName === 'a' && node.hasAttribute('target')) {
        node.setAttribute('rel', 'noopener noreferrer');
      }
    });
  }
  return DOMPurify.sanitize(html, {
    ALLOWED_TAGS: EMAIL_ALLOWED_TAGS,
    ALLOWED_ATTR: EMAIL_ALLOWED_ATTR,
  });
}

// ── Sandboxed frame rendering ────────────────────────────────────────────────
//
// Body HTML renders inside a sandboxed <iframe> (opaque-ish origin via
// blob: URL) instead of {@html}. That buys back what the strict {@html}
// profile had to strip — <style>/<link> blocks, inline style/class, real
// email layout — while scripts stay dead (no allow-scripts) and remote
// images load under the app CSP img-src policy.

const EMAIL_FRAME_ALLOWED_TAGS = [...EMAIL_ALLOWED_TAGS, 'style'];
const EMAIL_FRAME_ALLOWED_ATTR = [
  ...EMAIL_ALLOWED_ATTR,
  'style',
  'class',
  'id',
  'srcset',
];

/** Minimal reset so unstyled fragments inherit sane defaults inside the
 * frame; senders' own CSS does the heavy lifting on top. */
const FRAME_RESET_CSS =
  'html,body{margin:0;padding:0}' +
  'body{background:#fff;color:#202124;' +
  'font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;' +
  'word-wrap:break-word;overflow-wrap:break-word}' +
  'img{max-width:100%;height:auto}' +
  'table{border-collapse:collapse;max-width:100%}' +
  'a{color:#1a0dab}' +
  'pre{white-space:pre-wrap;word-wrap:break-word}';

/**
 * Sanitize inbound email HTML for the sandboxed frame. Same DOMPurify
 * pipeline as {@link sanitizeEmailHtml} but keeps the presentational
 * attributes email clients rely on (`style`, `class`, `id`, `<style>`).
 * Everything active-content related stays stripped; the frame's sandbox
 * attribute is the second line of defence.
 */
export function sanitizeEmailFrameHtml(
  html: string | null | undefined,
): string {
  if (!html) return '';
  if (typeof window === 'undefined') return '';
  if (!relHookRegistered) {
    relHookRegistered = true;
    DOMPurify.addHook('afterSanitizeAttributes', (node) => {
      if (node.localName === 'a' && node.hasAttribute('target')) {
        node.setAttribute('rel', 'noopener noreferrer');
      }
    });
  }
  return DOMPurify.sanitize(html, {
    ALLOWED_TAGS: EMAIL_FRAME_ALLOWED_TAGS,
    ALLOWED_ATTR: EMAIL_FRAME_ALLOWED_ATTR,
  });
}

/**
 * Extract sender `<style>` blocks from raw email HTML for injection into the
 * frame document's <head>. DOMPurify drops them: full-document mail carries
 * its CSS inside `<head>` (a forbidden element whose contents are removed),
 * so class-based layouts would render unstyled without this pass.
 *
 * The CSS text is sanitized just enough to keep it inside a raw-text
 * `<style>` element: `</` is escaped so it can never close the tag early,
 * and legacy active-content functions are stripped. The frame is sandboxed
 * without allow-scripts and the app CSP (`style-src 'self' 'unsafe-inline'`)
 * blocks remote `@import`, so remaining CSS is presentational only.
 */
export function extractEmailFrameCss(html: string | null | undefined): string {
  if (!html) return '';
  const blocks: string[] = [];
  for (const m of html.matchAll(/<style\b[^>]*>([\s\S]*?)<\/style\s*>/gi)) {
    const css = m[1]
      .replace(/<\//g, '<\\/')
      .replace(/expression\s*\(/gi, '')
      .replace(/(?:java|vb)script\s*:/gi, '')
      .replace(/-moz-binding/gi, '')
      .replace(/behavior\s*:/gi, '');
    if (css.trim()) blocks.push(css);
  }
  return blocks.join('\n');
}

/**
 * Wrap sanitized body HTML into a full document for the frame. All anchors
 * are forced to `target="_blank" rel="noopener noreferrer"` — the frame is
 * sandboxed without allow-top-navigation, so links must open a new tab.
 * `extraCss` carries the sender's own stylesheet blocks (see
 * {@link extractEmailFrameCss}); it is appended after the reset so sender
 * rules win on equal specificity.
 */
export function buildEmailFrameDocument(
  bodyHtml: string,
  extraCss = '',
): string {
  const doc = new DOMParser().parseFromString(
    `<body>${bodyHtml}</body>`,
    'text/html',
  );
  doc.querySelectorAll('a').forEach((a) => {
    a.setAttribute('target', '_blank');
    a.setAttribute('rel', 'noopener noreferrer');
  });
  const body = doc.body.innerHTML;
  return (
    '<!doctype html><html><head><meta charset="utf-8">' +
    '<meta name="viewport" content="width=device-width,initial-scale=1">' +
    '<base target="_blank">' +
    `<style>${FRAME_RESET_CSS}</style>` +
    (extraCss ? `<style>${extraCss}</style>` : '') +
    '</head><body>' +
    body +
    '</body></html>'
  );
}

/** Fetcher for one attachment payload (api.gmail.attachment in practice). */
export type InlineImageFetcher = (
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  attachment: GmailAttachmentMeta,
) => Promise<{ data_base64: string }>;

const MAX_INLINE_IMAGES = 8;

function normalizeCid(ref: string): string {
  return ref
    .trim()
    .replace(/^cid:/i, '')
    .replace(/^<+|>+$/g, '')
    .trim();
}

/**
 * Rewrite `cid:` image references in sanitized email HTML to blob: object
 * URLs fetched through the attachments endpoint. Returns the rewritten HTML
 * plus every object URL created — the caller MUST revoke them on teardown.
 * Unmatched cids are left untouched (they render as broken images, same as
 * before); fetch failures degrade the same way instead of failing the body.
 */
export async function resolveInlineImages(
  html: string,
  attachments: GmailAttachmentMeta[],
  fetcher: InlineImageFetcher,
): Promise<{ html: string; objectUrls: string[] }> {
  if (typeof window === 'undefined' || !html || !attachments.length) {
    return { html, objectUrls: [] };
  }
  // Content-ID matching is technically case-sensitive but real-world senders
  // vary — index case-insensitively, first attachment wins.
  const byCid = new Map<string, GmailAttachmentMeta>();
  for (const att of attachments) {
    if (att.content_id && att.attachment_id && !byCid.has(att.content_id.toLowerCase())) {
      byCid.set(att.content_id.toLowerCase(), att);
    }
  }
  if (!byCid.size) return { html, objectUrls: [] };

  const doc = new DOMParser().parseFromString(
    `<body>${html}</body>`,
    'text/html',
  );
  const targets: { el: Element; attr: string; cid: string }[] = [];
  doc.querySelectorAll('[src],[background]').forEach((el) => {
    for (const attr of ['src', 'background'] as const) {
      const value = el.getAttribute(attr);
      if (value && /^cid:/i.test(value.trim())) {
        targets.push({ el, attr, cid: normalizeCid(value) });
      }
    }
  });
  if (!targets.length) return { html, objectUrls: [] };

  // One fetch per unique cid — a logo repeated 10× costs a single download.
  const uniqueCids = [...new Set(targets.map((t) => t.cid))].slice(
    0,
    MAX_INLINE_IMAGES,
  );
  const urlByCid = new Map<string, string>();
  const objectUrls: string[] = [];
  await Promise.all(
    uniqueCids.map(async (cid) => {
      const att = byCid.get(cid.toLowerCase());
      if (!att) return;
      try {
        const data = await fetcher(att);
        const blob = base64ToBlob(
          data.data_base64,
          att.mime_type || 'application/octet-stream',
        );
        const url = URL.createObjectURL(blob);
        urlByCid.set(cid, url);
        objectUrls.push(url);
      } catch {
        // Missing/forbidden attachment → leave the cid: ref as-is.
      }
    }),
  );

  let rewritten = 0;
  for (const { el, attr, cid } of targets) {
    const url = urlByCid.get(cid);
    if (url) {
      el.setAttribute(attr, url);
      rewritten++;
    }
  }
  if (!rewritten) return { html, objectUrls };
  return { html: doc.body.innerHTML, objectUrls };
}

// ── Addresses ────────────────────────────────────────────────────────────────

export interface ParsedAddress {
  name: string;
  email: string;
}

/**
 * Parse a mailbox header value (`"Name" <a@b.c>`, `a@b.c`, or a bare display
 * name). For address lists only the first mailbox is returned — callers
 * needing all recipients should display the raw header instead.
 *
 * NOTE: the display name may itself contain commas inside quotes
 * (`"Doe, John" <john@x.com>`), so the first `<addr-spec>` group is located
 * directly instead of splitting on ','.
 */
export function parseAddress(header: string | null | undefined): ParsedAddress {
  const raw = (header || '').trim();
  if (!raw) return { name: '', email: '' };

  const angled = raw.match(/<([^<>\s]+@[^<>\s]+)>/);
  if (angled) {
    const name = raw
      .slice(0, angled.index ?? 0)
      .trim()
      .replace(/^,+|,+$/g, '')
      .replace(/^"+|"+$/g, '')
      .trim();
    return { name, email: angled[1].trim() };
  }
  const bare = raw.match(/[^\s@,]+@[^\s@,]+/);
  if (bare) return { name: '', email: bare[0] };
  return { name: raw, email: '' };
}

/** Human label for a message sender: display name, else the address. */
export function senderLabel(
  headers: Record<string, string> | null | undefined,
): string {
  const from = headers?.from;
  if (!from) return '';
  const { name, email } = parseAddress(from);
  return name || email || from;
}

// ── Formatting ───────────────────────────────────────────────────────────────

const timeFormatter = new Intl.DateTimeFormat(undefined, {
  hour: '2-digit',
  minute: '2-digit',
});
const dateTimeFormatter = new Intl.DateTimeFormat(undefined, {
  day: '2-digit',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
});

/**
 * Inbox-style timestamp: time-only for today's mail, day+month+time for
 * older items. Returns '' for missing/unparseable input.
 */
export function formatEmailDate(iso: string | null | undefined): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toDateString() === new Date().toDateString()
    ? timeFormatter.format(date)
    : dateTimeFormatter.format(date);
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null || !Number.isFinite(bytes) || bytes < 0) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

// ── Errors ───────────────────────────────────────────────────────────────────

/**
 * True when an api.gmail call failed with 401/403 — the Google grant is
 * missing, expired or under-scoped and the user must reconnect in Settings.
 * The `req()` error format is `API <METHOD> <path> → <status>: <body>`.
 */
export function isGmailAuthError(error: unknown): boolean {
  const message = error instanceof Error ? error.message : String(error ?? '');
  return /→\s*40[13]\b/.test(message);
}

// ── Attachments ──────────────────────────────────────────────────────────────

/** Standard base64 → Blob (attachment payloads arrive as base64 JSON). */
export function base64ToBlob(dataBase64: string, mimeType: string): Blob {
  const binary = atob(dataBase64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new Blob([bytes], { type: mimeType || 'application/octet-stream' });
}

function triggerBrowserDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename || 'attachment';
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  // Revoke after the click had a chance to start the download.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/**
 * Download one message attachment: fetch the base64 payload from the API and
 * save it via a synthetic anchor click. Throws on API failure — callers
 * surface the error themselves.
 */
export async function downloadGmailAttachment(
  message: GmailMessage,
  attachment: GmailAttachmentMeta,
  accountId?: number | null,
): Promise<void> {
  if (!message.id || !attachment.attachment_id) {
    throw new Error('Attachment reference missing');
  }
  const data = await api.gmail.attachment(
    message.id,
    attachment.attachment_id,
    accountId ?? undefined,
  );
  const blob = base64ToBlob(
    data.data_base64,
    attachment.mime_type || 'application/octet-stream',
  );
  triggerBrowserDownload(
    blob,
    attachment.filename || `attachment-${attachment.attachment_id}`,
  );
}

export interface OutgoingAttachmentPayload {
  filename: string;
  content_type: string;
  data_base64: string;
}

/** File → {filename, content_type, data_base64} for POST /messages/send. */
export function fileToBase64Payload(
  file: File,
): Promise<OutgoingAttachmentPayload> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || '');
      const comma = result.indexOf(',');
      resolve({
        filename: file.name || 'attachment',
        content_type: file.type || 'application/octet-stream',
        data_base64: comma >= 0 ? result.slice(comma + 1) : result,
      });
    };
    reader.onerror = () =>
      reject(reader.error ?? new Error('Could not read file'));
    reader.readAsDataURL(file);
  });
}
