// SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

import { describe, it, expect } from 'vitest';
import {
  COLLAB_COLORS,
  buildLocalCollabUser,
  deterministicUserColor,
  getUserInitials,
  resolveYjsWsUrl,
} from './collab';

describe('collab utilities (#771)', () => {
  it('assigns deterministic colors from user IDs', () => {
    const c1 = deterministicUserColor('user-123');
    const c2 = deterministicUserColor('user-123');
    expect(c1).toBe(c2);
    expect(COLLAB_COLORS).toContain(c1);
  });

  it('extracts 1-2 character initials', () => {
    expect(getUserInitials('Alice')).toBe('AL');
    expect(getUserInitials('Alice Smith')).toBe('AS');
    expect(getUserInitials('')).toBe('?');
  });

  it('resolves Yjs WebSocket URL with precedence PUBLIC_YJS_URL -> PUBLIC_YJS_PORT -> 8003', () => {
    expect(
      resolveYjsWsUrl('https://collab.example.com/yjs/', '9000', {
        protocol: 'http:',
        hostname: 'localhost',
      })
    ).toBe('wss://collab.example.com/yjs');

    expect(
      resolveYjsWsUrl(undefined, '8005', {
        protocol: 'http:',
        hostname: '192.168.1.5',
      })
    ).toBe('ws://192.168.1.5:8005/yjs');

    expect(
      resolveYjsWsUrl(undefined, undefined, {
        protocol: 'https:',
        hostname: 'joidy.local',
      })
    ).toBe('wss://joidy.local:8003/yjs');
  });

  it('prefers the server-provided collab_ws_url for share-link guests (#771)', () => {
    // A remote guest cannot know the owner's Yjs address — the API hands it
    // over in the shared-note response and it wins over the local envs.
    expect(
      resolveYjsWsUrl('https://env-override.example.com', '9000', {
        protocol: 'http:',
        hostname: '192.168.1.5',
      }, 'wss://notes.example.com:8003/yjs')
    ).toBe('wss://notes.example.com:8003/yjs');

    // http(s) values are normalized to ws(s) just like PUBLIC_YJS_URL.
    expect(
      resolveYjsWsUrl(undefined, undefined, {
        protocol: 'http:',
        hostname: '192.168.1.5',
      }, 'https://notes.example.com')
    ).toBe('wss://notes.example.com/yjs');

    // null/empty still fall back to the regular env/port resolution.
    expect(
      resolveYjsWsUrl(undefined, '8005', {
        protocol: 'http:',
        hostname: '192.168.1.5',
      }, null)
    ).toBe('ws://192.168.1.5:8005/yjs');

    // A malformed server URL falls back to PUBLIC_YJS_URL before ports.
    expect(
      resolveYjsWsUrl('https://env-override.example.com', '8005', {
        protocol: 'http:',
        hostname: '192.168.1.5',
      }, 'not a url')
    ).toBe('wss://env-override.example.com/yjs');
  });

  it('extracts local collaborator identity from JWT payload', () => {
    const payload = btoa(JSON.stringify({ sub: '42', username: 'axel' }));
    const fakeJwt = `eyJhbGciOiJIUzI1NiJ9.${payload}.sig`;
    const user = buildLocalCollabUser(fakeJwt);
    expect(user.id).toBe('42');
    expect(user.name).toBe('axel');
    expect(user.color).toBe(deterministicUserColor('42'));
  });
});
