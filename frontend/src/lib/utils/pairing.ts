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
