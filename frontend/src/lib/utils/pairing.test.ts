import { describe, it, expect } from 'vitest';
import {
  buildPairingUri,
  resolvePairingBase,
  extractPairingPayload,
  resolvePairingUri,
  PAIRING_URI_SCHEME,
  PAIRING_URI_VERSION,
} from './pairing';

// QR payload contract (#2741): joidy-pair://v1?base=<url>&code=<CODE> —
// the Android app (#2734) parses the v1 authority segment plus query params.
describe('buildPairingUri', () => {
  it('encodes scheme, version, base and code', () => {
    const uri = buildPairingUri('https://joidy.example.com', 'ABCD2345');
    expect(uri.startsWith(`${PAIRING_URI_SCHEME}://${PAIRING_URI_VERSION}?`)).toBe(true);

    // Parseable as a URI with query params — the consumer contract.
    const [authority, query] = uri.split('?');
    expect(authority).toBe('joidy-pair://v1');
    const params = new URLSearchParams(query);
    expect(params.get('base')).toBe('https://joidy.example.com');
    expect(params.get('code')).toBe('ABCD2345');
  });

  it('URL-encodes the base so ports/paths survive', () => {
    const uri = buildPairingUri('http://192.168.1.10:8000/api', 'ABCDEFGH');
    const params = new URLSearchParams(uri.split('?')[1]);
    expect(params.get('base')).toBe('http://192.168.1.10:8000/api');
  });
});

describe('resolvePairingBase', () => {
  it('prefers the configured public_url', () => {
    expect(resolvePairingBase('https://public.example.com', 'http://localhost:3000')).toBe(
      'https://public.example.com'
    );
  });

  it('strips a trailing slash from public_url', () => {
    expect(resolvePairingBase('https://public.example.com/', 'http://localhost:3000')).toBe(
      'https://public.example.com'
    );
  });

  it('falls back to the page origin when public_url is unset', () => {
    expect(resolvePairingBase(null, 'http://192.168.1.10:3000')).toBe('http://192.168.1.10:3000');
    expect(resolvePairingBase(undefined, 'http://192.168.1.10:3000')).toBe('http://192.168.1.10:3000');
    expect(resolvePairingBase('   ', 'http://192.168.1.10:3000')).toBe('http://192.168.1.10:3000');
  });
});

// #2742: an executed mobile_create_pairing_code result (or its audit
// result_summary) is what drives the in-chat QR card.
describe('extractPairingPayload', () => {
  it('reads the confirmed tool result shape', () => {
    const payload = extractPairingPayload({
      code: 'ABCD2345',
      expires_in: 600,
      expires_at: '2026-02-01T10:00:00+00:00',
      base: 'https://notes.example.com',
      pair_url: 'joidy-pair://v1?base=https%3A%2F%2Fnotes.example.com&code=ABCD2345',
      ttl_minutes: 10,
    });
    expect(payload).toEqual({
      pairUrl: 'joidy-pair://v1?base=https%3A%2F%2Fnotes.example.com&code=ABCD2345',
      code: 'ABCD2345',
      expiresAt: '2026-02-01T10:00:00+00:00',
      base: 'https://notes.example.com',
    });
  });

  it('unwraps the result nested on an AgentAction view', () => {
    const payload = extractPairingPayload({
      id: 7,
      tool: 'mobile_create_pairing_code',
      result: { code: 'WXYZ6789', base: null, pair_url: null },
    });
    expect(payload?.code).toBe('WXYZ6789');
    expect(payload?.pairUrl).toBeNull();
  });

  it('recovers the URI from an audit result_summary string', () => {
    const payload = extractPairingPayload({
      result_summary:
        '{"code": "KLMN4567", "base": "http://lan.local", "pair_url": "joidy-pair://v1?base=http%3A%2F%2Flan.local&code=KLMN4567"}',
    });
    expect(payload?.pairUrl).toBe(
      'joidy-pair://v1?base=http%3A%2F%2Flan.local&code=KLMN4567'
    );
    expect(payload?.code).toBe('KLMN4567');
    expect(payload?.base).toBe('http://lan.local');
  });

  it('returns null when nothing pairing-shaped is present', () => {
    expect(extractPairingPayload({ status: 'executed', result_summary: 'note created' })).toBeNull();
    expect(extractPairingPayload(null)).toBeNull();
    expect(extractPairingPayload('plain text')).toBeNull();
  });
});

describe('resolvePairingUri', () => {
  it('prefers the server-computed pair_url', () => {
    const uri = resolvePairingUri(
      { pairUrl: 'joidy-pair://v1?base=x&code=Y', code: 'Y', expiresAt: null, base: 'x' },
      'http://fallback'
    );
    expect(uri).toBe('joidy-pair://v1?base=x&code=Y');
  });

  it('rebuilds from code + the page origin when the server had no base', () => {
    const uri = resolvePairingUri(
      { pairUrl: null, code: 'ABCD2345', expiresAt: null, base: null },
      'http://192.168.1.10:3000'
    );
    const params = new URLSearchParams(uri!.split('?')[1]);
    expect(params.get('base')).toBe('http://192.168.1.10:3000');
    expect(params.get('code')).toBe('ABCD2345');
  });

  it('returns null without a code or pair_url', () => {
    expect(
      resolvePairingUri({ pairUrl: null, code: null, expiresAt: null, base: null }, 'http://x')
    ).toBeNull();
  });
});
