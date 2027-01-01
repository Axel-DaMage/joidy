import { describe, it, expect } from 'vitest';
import { buildPairingUri, resolvePairingBase, PAIRING_URI_SCHEME, PAIRING_URI_VERSION } from './pairing';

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
