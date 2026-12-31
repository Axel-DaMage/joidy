// SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * Real-time collaboration utilities (#771):
 * - Deterministic user color assignment (mirrors api/services/collab_service.py)
 * - Runtime Yjs WebSocket URL resolution (PUBLIC_YJS_URL → PUBLIC_YJS_PORT → <host>:8003)
 * - Local collaborator identity extraction from JWT or session
 */

export type CollabRole = 'owner' | 'editor' | 'viewer';
export type CollabStatus = 'disabled' | 'connecting' | 'live' | 'offline';

export interface CollabUser {
  id: string;
  name: string;
  color: string;
  role?: CollabRole;
  clientId?: number;
}

export const DEFAULT_YJS_PORT = 8003;

export const COLLAB_COLORS: readonly string[] = [
  '#e05d44',
  '#2f81f7',
  '#2da44e',
  '#9a6700',
  '#8250df',
  '#bf3989',
  '#0969da',
  '#1f883d',
  '#d29922',
  '#cf222e',
];

/**
 * Deterministic color assignment from a user ID using FNV-1a 32-bit hash.
 * Always yields a valid high-contrast hex color from COLLAB_COLORS.
 */
export function deterministicUserColor(userId: string): string {
  let hash = 0x811c9dc5;
  for (let i = 0; i < userId.length; i += 1) {
    hash ^= userId.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193) >>> 0;
  }
  return COLLAB_COLORS[hash % COLLAB_COLORS.length];
}

/** Extract 1–2 uppercase initials from a collaborator display name. */
export function getUserInitials(name: string): string {
  const cleaned = (name || '').trim();
  if (!cleaned) return '?';
  const parts = cleaned.split(/\s+/).filter(Boolean);
  if (parts.length === 1) {
    return parts[0].slice(0, 2).toUpperCase();
  }
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

function isValidPort(port: string): boolean {
  const n = Number(port);
  return Number.isInteger(n) && n >= 1 && n <= 65535;
}

/**
 * Resolve the base WebSocket URL for the Yjs collaboration server.
 * Precedence:
 *  1. ``serverWsUrl`` — the ``collab_ws_url`` the API hands share-link
 *     guests (already accounts for PUBLIC_YJS_URL / public_url server-side),
 *     normalized the same way as PUBLIC_YJS_URL (#771 remote collaborators)
 *  2. PUBLIC_YJS_URL (ws(s):// or http(s)://, normalized to ws(s)://…/yjs)
 *  3. PUBLIC_YJS_PORT → <ws-proto>//<hostname>:<port>/yjs
 *  4. Fallback → <ws-proto>//<hostname>:8003/yjs
 */
export function resolveYjsWsUrl(
  publicYjsUrl: string | undefined,
  publicYjsPort: string | undefined,
  location: { protocol: string; hostname: string },
  serverWsUrl?: string | null
): string {
  for (const candidate of [serverWsUrl?.trim(), publicYjsUrl]) {
    if (!candidate) continue;
    try {
      const parsed = new URL(candidate);
      const wsProto =
        parsed.protocol === 'https:' || parsed.protocol === 'wss:' ? 'wss:' : 'ws:';
      const path = parsed.pathname.replace(/\/+$/, '');
      return `${wsProto}//${parsed.host}${path || '/yjs'}`;
    } catch {
      // try the next candidate, then fall through to port resolution
    }
  }
  const wsProto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const port = publicYjsPort && isValidPort(publicYjsPort) ? Number(publicYjsPort) : DEFAULT_YJS_PORT;
  return `${wsProto}//${location.hostname}:${port}/yjs`;
}

/**
 * Decode JWT payload (without verification — purely for display name/id).
 */
function decodeJwtPayload(token: string | null): Record<string, unknown> | null {
  if (!token) return null;
  const parts = token.split('.');
  if (parts.length < 2) return null;
  try {
    const b64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
    const json = atob(b64);
    return JSON.parse(json) as Record<string, unknown>;
  } catch {
    return null;
  }
}

/** Max length for self-chosen share-link collaborator names (#2575). */
export const COLLAB_NAME_MAX_LENGTH = 10;

const SHARE_NAME_KEY_PREFIX = 'joidy-share-name:';
const SHARE_ID_KEY_PREFIX = 'joidy-share-id:';

/**
 * Normalize a self-chosen collaborator display name (#2575): strip control
 * characters, collapse whitespace runs and cap at COLLAB_NAME_MAX_LENGTH.
 * Returns '' when nothing usable remains.
 */
export function sanitizeCollabName(name: string): string {
  const stripped = Array.from(name)
    .filter((ch) => {
      const cp = ch.codePointAt(0) ?? 0;
      return cp >= 0x20 && !(cp >= 0x7f && cp <= 0x9f);
    })
    .join('');
  return stripped.replace(/\s+/g, ' ').trim().slice(0, COLLAB_NAME_MAX_LENGTH);
}

/** sessionStorage guarded for SSR and privacy-mode environments. */
function safeSessionStorage(): Storage | null {
  try {
    return typeof sessionStorage !== 'undefined' ? sessionStorage : null;
  } catch {
    return null;
  }
}

/**
 * Read the display name a visitor stored for a share link (#2575).
 * Returns '' when none was chosen.
 */
export function getStoredShareName(shareToken: string): string {
  const store = safeSessionStorage();
  if (!store || !shareToken) return '';
  return sanitizeCollabName(store.getItem(`${SHARE_NAME_KEY_PREFIX}${shareToken}`) ?? '');
}

/**
 * Persist the self-chosen display name for a share link in sessionStorage —
 * scoped per tab session so it survives reloads without leaking across
 * links or tabs (#2575). An empty/blank name clears the stored value.
 * Returns the sanitized name that was stored ('' when cleared).
 */
export function storeShareName(shareToken: string, name: string): string {
  const clean = sanitizeCollabName(name);
  const store = safeSessionStorage();
  if (!store || !shareToken) return clean;
  if (clean) {
    store.setItem(`${SHARE_NAME_KEY_PREFIX}${shareToken}`, clean);
  } else {
    store.removeItem(`${SHARE_NAME_KEY_PREFIX}${shareToken}`);
  }
  return clean;
}

let shareIdFallbackCounter = 0;

/**
 * Random per-session collaborator id (#2575). Prefers crypto.randomUUID;
 * falls back to crypto.getRandomValues (available in insecure contexts
 * where randomUUID is not) and, as a last resort when WebCrypto is absent
 * entirely, a timestamp + monotonic counter — the id only needs to
 * distinguish collaborators within a session, never secrecy.
 */
function newShareClientId(): string {
  if (typeof crypto !== 'undefined') {
    if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
    if (typeof crypto.getRandomValues === 'function') {
      const bytes = crypto.getRandomValues(new Uint8Array(16));
      return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
    }
  }
  shareIdFallbackCounter += 1;
  return `${Date.now().toString(36)}-${shareIdFallbackCounter.toString(36)}`;
}

/**
 * Per-browser collaborator id for a share link, lazily created and kept in
 * sessionStorage (#2575). Two visitors on the same link get distinct ids —
 * and thus distinct colors/awareness entries — even if they pick the same
 * name.
 */
function getOrCreateShareClientId(shareToken: string): string {
  const store = safeSessionStorage();
  const key = `${SHARE_ID_KEY_PREFIX}${shareToken}`;
  const existing = store?.getItem(key);
  if (existing) return existing;
  const id = newShareClientId();
  try {
    store?.setItem(key, id);
  } catch {
    // Storage blocked — an ephemeral id still works for this session.
  }
  return id;
}

/** Build the local collaborator identity for TipTap CollaborationCaret. */
export function buildLocalCollabUser(
  jwtToken: string | null,
  shareToken?: string | null,
  fallbackName?: string,
  displayName?: string
): CollabUser {
  const payload = decodeJwtPayload(jwtToken);
  if (payload) {
    const id = String(payload.sub ?? '1');
    const name = String(payload.username ?? fallbackName ?? 'User');
    return { id, name, color: deterministicUserColor(id), role: 'owner' };
  }
  if (shareToken) {
    // Self-chosen identity (#2575): an explicit displayName wins, then the
    // name the visitor picked on this share link (sessionStorage, per tab).
    // Named collaborators get a per-browser id so two people on the same
    // link show up as distinct collaborators even with identical names.
    const chosenName = sanitizeCollabName(displayName ?? '') || getStoredShareName(shareToken);
    if (chosenName) {
      const id = `share-${getOrCreateShareClientId(shareToken)}`;
      return { id, name: chosenName, color: deterministicUserColor(id), role: 'editor' };
    }
    const id = `share-${shareToken.slice(0, 8)}`;
    const name = fallbackName || 'Guest';
    return { id, name, color: deterministicUserColor(id), role: 'editor' };
  }
  const id = fallbackName ? `local-${fallbackName}` : 'local-user';
  const name = fallbackName || 'User';
  return { id, name, color: deterministicUserColor(id), role: 'owner' };
}
