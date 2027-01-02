/**
 * Device-pairing QR payload helpers (#2741, epic #2733).
 *
 * The QR shown in Settings encodes a versioned deep link the Android app
 * claims (#2734) and parses without an HTTP round-trip:
 *
 *   joidy-pair://v1?base=<reachable_api_base_url>&code=<8-char code>
 *
 * `v1` lives in the URI authority segment so future payload fields can be
 * added as query params without breaking older apps (unknown params must be
 * ignored by the client; an unrecognized version segment means the payload
 * should be rejected).
 *
 * `base` precedence: the server's `public_url` setting when configured
 * (reverse-proxied deployments), else `window.location.origin` (LAN case —
 * the same origin the browser just used to reach the UI).
 */

export const PAIRING_URI_SCHEME = 'joidy-pair';
export const PAIRING_URI_VERSION = 'v1';

export function buildPairingUri(base: string, code: string): string {
  const params = new URLSearchParams({ base, code });
  return `${PAIRING_URI_SCHEME}://${PAIRING_URI_VERSION}?${params.toString()}`;
}

export function resolvePairingBase(
  publicUrl: string | null | undefined,
  fallbackOrigin: string
): string {
  const configured = (publicUrl ?? '').trim().replace(/\/+$/, '');
  return configured || fallbackOrigin;
}

/**
 * Pairing data recovered from an agent tool result / action payload (#2742).
 *
 * `mobile_create_pairing_code` returns `{code, expires_at, base, pair_url}`
 * on confirm; `pair_url` is only present when the server could resolve a
 * base (public_url or the forwarded request origin). Executed actions loaded
 * later from the audit trail carry the same fields flattened inside
 * `result_summary` (a JSON string), so a `joidy-pair://` URI can also be
 * recovered from free text.
 */
export interface PairingPayload {
  pairUrl: string | null;
  code: string | null;
  expiresAt: string | null;
  base: string | null;
}

const PAIR_URI_RE = /joidy-pair:\/\/[^\s"'`)\]}]+/;

function str(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value.trim() : null;
}

function fromRecord(o: Record<string, unknown>): Partial<PairingPayload> {
  return {
    pairUrl: str(o.pair_url) ?? str(o.pairUrl),
    code: str(o.code),
    expiresAt: str(o.expires_at) ?? str(o.expiresAt),
    base: str(o.base),
  };
}

/**
 * Extract pairing data from a tool result payload — a confirmed
 * `mobile_create_pairing_code` result, the enclosing AgentAction view, or an
 * audit `result_summary` string. Returns `null` when nothing pairing-shaped
 * is present so callers can simply `{#if}` the QR card.
 */
export function extractPairingPayload(payload: unknown): PairingPayload | null {
  let found: Partial<PairingPayload> = {};
  if (payload && typeof payload === 'object') {
    const o = payload as Record<string, unknown>;
    found = { ...fromRecord(o) };
    // Nested containers first-class fields may live under (`result`, `preview`).
    for (const key of ['result', 'preview']) {
      const nested = o[key];
      if (nested && typeof nested === 'object') {
        const n = fromRecord(nested as Record<string, unknown>);
        found = { pairUrl: n.pairUrl ?? found.pairUrl, code: n.code ?? found.code, expiresAt: n.expiresAt ?? found.expiresAt, base: n.base ?? found.base };
      }
    }
    // The audit trail serializes results into a JSON string — recover the
    // URI (and code/base from its query params) when nothing else matched.
    const summary = str(o.result_summary);
    if (summary) {
      const m = summary.match(PAIR_URI_RE);
      if (m && !found.pairUrl) {
        found.pairUrl = m[0];
        try {
          const params = new URLSearchParams(m[0].split('?')[1] ?? '');
          found.code = found.code ?? params.get('code');
          found.base = found.base ?? params.get('base');
        } catch {
          /* malformed URI — keep the raw pairUrl only */
        }
      }
    }
  } else if (typeof payload === 'string') {
    const m = payload.match(PAIR_URI_RE);
    if (m) found = { pairUrl: m[0] };
  }
  if (!found.pairUrl && !found.code) return null;
  return {
    pairUrl: found.pairUrl ?? null,
    code: found.code ?? null,
    expiresAt: found.expiresAt ?? null,
    base: found.base ?? null,
  };
}

/** Resolve the final QR payload URI: the server-computed pair_url wins, else
 * rebuild from code + base with the standard precedence (#2741 contract). */
export function resolvePairingUri(
  payload: PairingPayload,
  fallbackOrigin: string
): string | null {
  if (payload.pairUrl) return payload.pairUrl;
  if (!payload.code) return null;
  return buildPairingUri(resolvePairingBase(payload.base, fallbackOrigin), payload.code);
}
