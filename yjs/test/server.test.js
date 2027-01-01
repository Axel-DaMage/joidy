// SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

import test from 'node:test';
import assert from 'node:assert/strict';
import WebSocket from 'ws';
import * as Y from 'yjs';
import * as syncProtocol from 'y-protocols/sync';
import * as encoding from 'lib0/encoding';
import * as decoding from 'lib0/decoding';
import { createYjsServer } from '../server.js';
import { applyMarkdownToXmlFragment, xmlFragmentToMarkdown } from '../markdown.js';

const MESSAGE_SYNC = 0;

function connectYjsClient(port, path, doc, protocols = []) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(`ws://127.0.0.1:${port}${path}`, protocols);
    ws.binaryType = 'arraybuffer';
    let synced = false;

    const onDocUpdate = (update, origin) => {
      if (origin === 'remote') return;
      if (ws.readyState !== WebSocket.OPEN) return;
      const encoder = encoding.createEncoder();
      encoding.writeVarUint(encoder, MESSAGE_SYNC);
      syncProtocol.writeUpdate(encoder, update);
      ws.send(encoding.toUint8Array(encoder));
    };
    doc.on('update', onDocUpdate);

    ws.on('message', (raw) => {
      const data = new Uint8Array(raw);
      const decoder = decoding.createDecoder(data);
      const msgType = decoding.readVarUint(decoder);
      if (msgType === MESSAGE_SYNC) {
        const encoder = encoding.createEncoder();
        encoding.writeVarUint(encoder, MESSAGE_SYNC);
        const syncType = syncProtocol.readSyncMessage(decoder, encoder, doc, 'remote');
        if (encoding.length(encoder) > 1) {
          ws.send(encoding.toUint8Array(encoder));
        }
        if (syncType === syncProtocol.messageYjsSyncStep2 && !synced) {
          synced = true;
          resolve({
            ws,
            close: () => {
              doc.off('update', onDocUpdate);
              return new Promise((r) => {
                ws.once('close', r);
                ws.close();
              });
            },
          });
        }
      }
    });

    ws.on('open', () => {
      const encoder = encoding.createEncoder();
      encoding.writeVarUint(encoder, MESSAGE_SYNC);
      syncProtocol.writeSyncStep1(encoder, doc);
      ws.send(encoding.toUint8Array(encoder));
    });

    ws.on('error', reject);
  });
}

function waitFor(fn, timeoutMs = 2000) {
  const start = Date.now();
  return new Promise((resolve, reject) => {
    const tick = () => {
      if (fn()) return resolve();
      if (Date.now() - start > timeoutMs) return reject(new Error('Timed out waiting for condition'));
      setTimeout(tick, 20);
    };
    tick();
  });
}

test('markdown <-> Yjs XmlFragment roundtrip', () => {
  const doc = new Y.Doc();
  applyMarkdownToXmlFragment(doc, '# Title\n\nHello world\n\n- Item one\n- Item two');
  const md = xmlFragmentToMarkdown(doc.getXmlFragment('default'));
  assert.equal(md, '# Title\n\nHello world\n\n- Item one\n- Item two');
});

test('two editors sync concurrently without conflicts and persist state', async () => {
  let savedPayload = null;
  const server = createYjsServer({
    internalSecret: 'test-secret',
    persistDebounceMs: 50,
    authorize: async ({ jwtToken }) => {
      if (jwtToken === 'token-alice') {
        return { allowed: true, role: 'owner', user: { id: '1', name: 'Alice', color: '#e05d44' } };
      }
      if (jwtToken === 'token-bob') {
        return { allowed: true, role: 'editor', user: { id: '2', name: 'Bob', color: '#2f81f7' } };
      }
      return { allowed: false, reason: 'Unauthorized' };
    },
    loadState: async () => ({ note_id: 42, content: 'Start', crdt_state_b64: null }),
    saveState: async (_noteId, payload) => {
      savedPayload = payload;
      return { status: 'persisted' };
    },
  });

  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();

  try {
    const docA = new Y.Doc();
    const docB = new Y.Doc();
    const clientA = await connectYjsClient(port, '/yjs/42?token=token-alice', docA);
    const clientB = await connectYjsClient(port, '/yjs/42?token=token-bob', docB);

    // Verify collaborators endpoint lists both users
    const collabRes = await fetch(`http://127.0.0.1:${port}/internal/notes/42/collaborators`, {
      headers: { 'X-Internal-Secret': 'test-secret' },
    });
    assert.equal(collabRes.status, 200);
    const collabData = await collabRes.json();
    assert.equal(collabData.collaborators.length, 2);

    // Concurrent edits on separate paragraphs
    const fragA = docA.getXmlFragment('default');
    const fragB = docB.getXmlFragment('default');
    docA.transact(() => {
      const p = new Y.XmlElement('paragraph');
      const t = new Y.XmlText();
      t.insert(0, 'From Alice');
      p.insert(0, [t]);
      fragA.insert(fragA.length, [p]);
    });
    docB.transact(() => {
      const p = new Y.XmlElement('paragraph');
      const t = new Y.XmlText();
      t.insert(0, 'From Bob');
      p.insert(0, [t]);
      fragB.insert(fragB.length, [p]);
    });

    await waitFor(() => {
      const mdA = xmlFragmentToMarkdown(fragA);
      const mdB = xmlFragmentToMarkdown(fragB);
      return mdA.includes('From Alice') && mdA.includes('From Bob') && mdA === mdB;
    });

    // Wait for debounced persistence
    await waitFor(() => savedPayload !== null && savedPayload.content.includes('From Alice'));
    assert.ok(savedPayload.crdtStateB64.length > 0);
    assert.ok(savedPayload.content.includes('From Bob'));

    await clientA.close();
    await clientB.close();
  } finally {
    await server.close();
  }
});

test('authenticates via Sec-WebSocket-Protocol subprotocol (bearer + JWT)', async () => {
  let seenJwt = null;
  let seenShare = null;
  let seenName = null;
  const server = createYjsServer({
    internalSecret: 'test-secret',
    authorize: async ({ jwtToken, shareToken, displayName }) => {
      seenJwt = jwtToken;
      seenShare = shareToken;
      seenName = displayName;
      if (jwtToken === 'token-carol') {
        return {
          allowed: true,
          role: 'editor',
          user: { id: '3', name: 'Carol', color: '#bf3989' },
        };
      }
      return { allowed: false, reason: 'Unauthorized' };
    },
    loadState: async () => ({ note_id: 7, content: 'Sub', crdt_state_b64: null }),
    saveState: async () => ({ status: 'persisted' }),
  });

  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();

  try {
    const doc = new Y.Doc();
    // The JWT travels in the subprotocol offer so it never lands in the URL;
    // only non-credential metadata (share_token, name) stays in the query
    // string — matching what the frontend sends since #2488.
    const client = await connectYjsClient(
      port,
      '/yjs/7?share_token=shr-1&name=Carol',
      doc,
      ['bearer', 'token-carol']
    );

    // The server negotiates 'bearer' back so browser clients accept the
    // handshake, and authorize() received the JWT from the header.
    assert.equal(client.ws.protocol, 'bearer');
    assert.equal(seenJwt, 'token-carol');
    assert.equal(seenShare, 'shr-1');
    assert.equal(seenName, 'Carol');

    await client.close();
  } finally {
    await server.close();
  }
});

test('subprotocol auth takes effect when no ?token= query param is present', async () => {
  const server = createYjsServer({
    internalSecret: 'test-secret',
    authorize: async ({ jwtToken }) => ({
      allowed: jwtToken === 'token-dave',
      ...(jwtToken === 'token-dave'
        ? { role: 'editor', user: { id: '4', name: 'Dave', color: '#1f6feb' } }
        : { reason: 'Unauthorized' }),
    }),
    loadState: async () => ({ note_id: 8, content: '', crdt_state_b64: null }),
    saveState: async () => ({ status: 'persisted' }),
  });

  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();

  try {
    const doc = new Y.Doc();
    const client = await connectYjsClient(port, '/yjs/8', doc, ['bearer', 'token-dave']);
    assert.equal(client.ws.protocol, 'bearer');
    await client.close();
  } finally {
    await server.close();
  }
});

test('viewer role cannot mutate document and external updates propagate to clients', async () => {
  const server = createYjsServer({
    internalSecret: 'test-secret',
    persistDebounceMs: 50,
    authorize: async ({ shareToken }) => {
      if (shareToken === 'viewer-tok') {
        return { allowed: true, role: 'viewer', user: { id: 'share-1', name: 'Viewer', color: '#2da44e' } };
      }
      return { allowed: false, reason: 'Unauthorized' };
    },
    loadState: async () => ({ note_id: 99, content: 'Initial', crdt_state_b64: null }),
    saveState: async () => ({ status: 'persisted' }),
  });

  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();

  try {
    const docViewer = new Y.Doc();
    const clientV = await connectYjsClient(port, '/yjs/99?share_token=viewer-tok', docViewer);

    // Viewer tries to mutate locally — server must ignore it
    docViewer.transact(() => {
      const p = new Y.XmlElement('paragraph');
      const t = new Y.XmlText();
      t.insert(0, 'Unauthorized edit');
      p.insert(0, [t]);
      docViewer.getXmlFragment('default').insert(0, [p]);
    });
    await new Promise((r) => setTimeout(r, 80));
    const roomDocMd = xmlFragmentToMarkdown(server.rooms.get(99).doc.getXmlFragment('default'));
    assert.equal(roomDocMd, 'Initial');

    // External update (vault watcher) propagates to connected viewer
    const extRes = await fetch(`http://127.0.0.1:${port}/internal/notes/99/external-update`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Internal-Secret': 'test-secret' },
      body: JSON.stringify({ content: '# From Vault\n\nSynced text' }),
    });
    assert.equal(extRes.status, 200);

    await waitFor(() => xmlFragmentToMarkdown(docViewer.getXmlFragment('default')).includes('Synced text'));
    await clientV.close();
  } finally {
    await server.close();
  }
});

test('message rate cap tolerates an editing burst but closes on a sustained flood', async () => {
  // Regression cover for the collab-editing e2e (#2597 fallout): the previous
  // flat 50 msg/s window closed the connection mid-typing because each
  // keystroke emits a doc update AND a caret awareness message (~2 msgs/char,
  // ~25 chars/s is a normal burst). The token bucket must let a short burst
  // through while still hard-closing a sustained flood (4429).
  const server = createYjsServer({
    internalSecret: 'test-secret',
    maxMessagesPerSecond: 50,
    maxMessageBurst: 100,
    authorize: async ({ jwtToken }) =>
      jwtToken === 'token-eve'
        ? { allowed: true, role: 'owner', user: { id: '5', name: 'Eve', color: '#0969da' } }
        : { allowed: false, reason: 'Unauthorized' },
    loadState: async () => ({ note_id: 55, content: '', crdt_state_b64: null }),
    saveState: async () => ({ status: 'persisted' }),
  });

  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();

  try {
    const doc = new Y.Doc();
    const client = await connectYjsClient(port, '/yjs/55?token=token-eve', doc);
    let closeCode = null;
    client.ws.on('close', (code) => {
      closeCode = code;
    });
    const text = doc.getText('t');

    // Burst phase: 60 update messages inside <1s exceeds the old flat 50/s
    // window but fits the 100-token burst budget — the conn must survive and
    // every update must land on the room doc.
    for (let i = 0; i < 60; i += 1) {
      text.insert(0, 'x');
    }
    await waitFor(() => server.rooms.get(55)?.doc.getText('t').length === 60);
    assert.equal(closeCode, null);
    assert.equal(client.ws.readyState, WebSocket.OPEN);

    // Flood phase: another 150 messages far exceeds the remaining tokens —
    // the sustained-rate bound still applies and the conn closes 4429.
    for (let i = 0; i < 150 && client.ws.readyState === WebSocket.OPEN; i += 1) {
      text.insert(0, 'y');
    }
    await waitFor(() => closeCode === 4429);
  } finally {
    await server.close();
  }
});

// ---------------------------------------------------------------------------
// Auth-failure and share-event coverage (#2336).
//
// isInternalAuthorized fails CLOSED (#2313): an unset internalSecret disables
// every /internal/* endpoint (401) — the internal network is not trusted
// blindly. Compose injects the secret via ${INTERNAL_SECRET:?}.
// ---------------------------------------------------------------------------

/** Await a failed WS handshake and return the HTTP status the server sent. */
function handshakeStatus(port, path, protocols) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(`ws://127.0.0.1:${port}${path}`, protocols);
    ws.on('unexpected-response', (_req, res) => resolve(res.statusCode));
    ws.on('error', (err) => {
      const match = /Unexpected server response: (\d+)/.exec(err.message || '');
      resolve(match ? Number(match[1]) : err);
    });
    setTimeout(() => reject(new Error('handshake did not fail in time')), 3000);
  });
}

function baseServer(overrides = {}) {
  return createYjsServer({
    internalSecret: 'test-secret',
    authorize: async () => ({ allowed: false, reason: 'Unauthorized' }),
    loadState: async () => ({ note_id: 1, content: '', crdt_state_b64: null }),
    saveState: async () => ({ status: 'persisted' }),
    ...overrides,
  });
}

test('denied websocket auth gets HTTP 401 at upgrade', async () => {
  const server = baseServer();
  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();
  try {
    assert.equal(await handshakeStatus(port, '/yjs/1?token=bad'), 401);
  } finally {
    await server.close();
  }
});

test('non-numeric note path fails the upgrade with 400', async () => {
  const server = baseServer();
  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();
  try {
    assert.equal(await handshakeStatus(port, '/yjs/not-a-note'), 400);
    assert.equal(await handshakeStatus(port, '/other'), 400);
  } finally {
    await server.close();
  }
});

test('authorize() throw produces HTTP 503, not a hang', async () => {
  const server = baseServer({
    authorize: async () => {
      throw new Error('api unreachable');
    },
  });
  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();
  try {
    assert.equal(await handshakeStatus(port, '/yjs/1?token=x'), 503);
  } finally {
    await server.close();
  }
});

test('internal endpoints require the secret when configured (401)', async () => {
  const server = baseServer();
  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();
  try {
    for (const [method, path] of [
      ['GET', '/internal/notes/1/collaborators'],
      ['POST', '/internal/notes/1/external-update'],
      ['POST', '/internal/notes/1/share-event'],
    ]) {
      const missing = await fetch(`http://127.0.0.1:${port}${path}`, { method });
      assert.equal(missing.status, 401, `${method} ${path} without secret`);
      const wrong = await fetch(`http://127.0.0.1:${port}${path}`, {
        method,
        headers: { 'X-Internal-Secret': 'nope' },
      });
      assert.equal(wrong.status, 401, `${method} ${path} with wrong secret`);
    }
  } finally {
    await server.close();
  }
});

test('isInternalAuthorized fails closed when secret is empty (#2313)', async () => {
  // Unset INTERNAL_SECRET → every /internal/* endpoint answers 401, even
  // when the caller presents a secret (there is nothing to compare against).
  const server = baseServer({ internalSecret: '' });
  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();
  try {
    for (const [method, path] of [
      ['GET', '/internal/notes/1/collaborators'],
      ['POST', '/internal/notes/1/external-update'],
      ['POST', '/internal/notes/1/share-event'],
    ]) {
      const missing = await fetch(`http://127.0.0.1:${port}${path}`, { method });
      assert.equal(missing.status, 401, `${method} ${path} without secret`);
      const presented = await fetch(`http://127.0.0.1:${port}${path}`, {
        method,
        headers: { 'X-Internal-Secret': 'anything' },
      });
      assert.equal(presented.status, 401, `${method} ${path} with a presented secret`);
    }
  } finally {
    await server.close();
  }
});

test('share-event revoked closes matching connections with 4003', async () => {
  const server = baseServer({
    authorize: async ({ shareToken }) =>
      shareToken === 'shr-live'
        ? {
            allowed: true,
            role: 'editor',
            share_id: 42,
            user: { id: 'u1', name: 'Ed', color: '#111111' },
          }
        : { allowed: false, reason: 'Unauthorized' },
  });
  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();
  try {
    const doc = new Y.Doc();
    const client = await connectYjsClient(port, '/yjs/7?share_token=shr-live', doc);

    const closed = new Promise((resolve) =>
      client.ws.on('close', (code, reason) => resolve([code, reason.toString()]))
    );
    const res = await fetch(`http://127.0.0.1:${port}/internal/notes/7/share-event`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Internal-Secret': 'test-secret' },
      body: JSON.stringify({ share_id: 42, action: 'revoked' }),
    });
    assert.equal(res.status, 200);
    const body = await res.json();
    assert.equal(body.status, 'ok');
    assert.equal(body.affected, 1);
    const [code, reason] = await closed;
    assert.equal(code, 4003);
    assert.equal(reason, 'Share revoked');
  } finally {
    await server.close();
  }
});

test('share-event for a different share_id or unknown note affects 0 conns', async () => {
  const server = baseServer({
    authorize: async () => ({
      allowed: true,
      role: 'editor',
      share_id: 42,
      user: { id: 'u1', name: 'Ed', color: '#111111' },
    }),
  });
  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();
  try {
    const doc = new Y.Doc();
    const client = await connectYjsClient(port, '/yjs/8?share_token=shr-live', doc);

    const otherShare = await fetch(`http://127.0.0.1:${port}/internal/notes/8/share-event`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Internal-Secret': 'test-secret' },
      body: JSON.stringify({ share_id: 999, action: 'revoked' }),
    });
    assert.equal((await otherShare.json()).affected, 0);
    assert.equal(client.ws.readyState, WebSocket.OPEN);

    const noRoom = await fetch(`http://127.0.0.1:${port}/internal/notes/555/share-event`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Internal-Secret': 'test-secret' },
      body: JSON.stringify({ share_id: 42, action: 'revoked' }),
    });
    assert.equal(noRoom.status, 200);
    assert.equal((await noRoom.json()).affected, 0);

    await client.close();
  } finally {
    await server.close();
  }
});

test('share-event updated enforces new role and expiry', async () => {
  const server = baseServer({
    authorize: async () => ({
      allowed: true,
      role: 'editor',
      share_id: 9,
      user: { id: 'u2', name: 'Ed2', color: '#222222' },
    }),
    loadState: async () => ({ note_id: 12, content: 'Base', crdt_state_b64: null }),
  });
  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();
  try {
    const doc = new Y.Doc();
    const client = await connectYjsClient(port, '/yjs/12?share_token=shr', doc);

    // Downgrade editor → viewer: subsequent edits must be ignored, and the
    // collaborators view reports the updated role.
    const res = await fetch(`http://127.0.0.1:${port}/internal/notes/12/share-event`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Internal-Secret': 'test-secret' },
      body: JSON.stringify({ share_id: 9, action: 'updated', role: 'viewer' }),
    });
    assert.equal(res.status, 200);
    assert.equal((await res.json()).affected, 1);

    const collab = await fetch(`http://127.0.0.1:${port}/internal/notes/12/collaborators`, {
      headers: { 'X-Internal-Secret': 'test-secret' },
    });
    const users = (await collab.json()).collaborators;
    assert.equal(users.find((u) => u.id === 'u2').role, 'viewer');

    doc.transact(() => {
      const p = new Y.XmlElement('paragraph');
      const t = new Y.XmlText();
      t.insert(0, 'should not land');
      p.insert(0, [t]);
      doc.getXmlFragment('default').insert(0, [p]);
    });
    await new Promise((r) => setTimeout(r, 80));
    assert.equal(
      xmlFragmentToMarkdown(server.rooms.get(12).doc.getXmlFragment('default')),
      'Base'
    );
    assert.equal(client.ws.readyState, WebSocket.OPEN);

    await client.close();
  } finally {
    await server.close();
  }
});

test('share-event updated with past expires_at closes conn 4003 Share expired', async () => {
  const server = baseServer({
    authorize: async () => ({
      allowed: true,
      role: 'editor',
      share_id: 11,
      user: { id: 'u3', name: 'Ed3', color: '#333333' },
    }),
  });
  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();
  try {
    const doc = new Y.Doc();
    const client = await connectYjsClient(port, '/yjs/13?share_token=shr', doc);
    const closed = new Promise((resolve) =>
      client.ws.on('close', (code, reason) => resolve([code, reason.toString()]))
    );

    const res = await fetch(`http://127.0.0.1:${port}/internal/notes/13/share-event`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Internal-Secret': 'test-secret' },
      body: JSON.stringify({
        share_id: 11,
        action: 'updated',
        expires_at: '2020-01-01T00:00:00Z',
      }),
    });
    assert.equal(res.status, 200);
    const [code, reason] = await closed;
    assert.equal(code, 4003);
    assert.equal(reason, 'Share expired');
  } finally {
    await server.close();
  }
});

test('connection with an already-expired share is closed 4003 on first frame', async () => {
  const server = baseServer({
    authorize: async () => ({
      allowed: true,
      role: 'editor',
      share_id: 5,
      expires_at: '2020-01-01T00:00:00Z', // accepted at upgrade, enforced on activity
      user: { id: 'u4', name: 'Ed4', color: '#444444' },
    }),
  });
  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();
  try {
    const outcome = await new Promise((resolve, reject) => {
      const ws = new WebSocket(`ws://127.0.0.1:${port}/yjs/21?share_token=shr`);
      ws.binaryType = 'arraybuffer';
      ws.on('open', () => ws.send(new Uint8Array([0]))); // any frame → expiry check
      ws.on('close', (code, reason) => resolve([code, reason.toString()]));
      ws.on('error', reject);
      setTimeout(() => reject(new Error('connection was not closed')), 3000);
    });
    assert.deepEqual(outcome, [4003, 'Share expired']);
  } finally {
    await server.close();
  }
});

test('malformed binary frames are dropped without killing the connection', async () => {
  const server = baseServer({
    authorize: async () => ({
      allowed: true,
      role: 'editor',
      user: { id: 'u5', name: 'Ed5', color: '#555555' },
    }),
    loadState: async () => ({ note_id: 31, content: 'Seed', crdt_state_b64: null }),
  });
  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();
  try {
    const doc = new Y.Doc();
    const client = await connectYjsClient(port, '/yjs/31?token=good', doc);

    // Garbage bytes → decoder throws → handler catches and keeps the conn.
    client.ws.send(new Uint8Array([0xff, 0xff, 0xff, 0xff]));
    client.ws.send(new Uint8Array([42])); // unknown message type
    await new Promise((r) => setTimeout(r, 100));
    assert.equal(client.ws.readyState, WebSocket.OPEN);

    // …and the doc still syncs normally afterwards.
    doc.transact(() => {
      const p = new Y.XmlElement('paragraph');
      const t = new Y.XmlText();
      t.insert(0, 'after garbage');
      p.insert(0, [t]);
      doc.getXmlFragment('default').insert(doc.getXmlFragment('default').length, [p]);
    });
    await waitFor(() =>
      xmlFragmentToMarkdown(server.rooms.get(31).doc.getXmlFragment('default')).includes(
        'after garbage'
      )
    );
    await client.close();
  } finally {
    await server.close();
  }
});

test('share-event with malformed JSON body returns 400', async () => {
  const server = baseServer();
  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();
  try {
    const res = await fetch(`http://127.0.0.1:${port}/internal/notes/1/share-event`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Internal-Secret': 'test-secret' },
      body: '{broken',
    });
    assert.equal(res.status, 400);
  } finally {
    await server.close();
  }
});

test('GET /metrics returns Prometheus text-format gauges (#2327)', async () => {
  const server = baseServer();
  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();
  try {
    const res = await fetch(`http://127.0.0.1:${port}/metrics`);
    assert.equal(res.status, 200);
    assert.match(res.headers.get('content-type'), /^text\/plain/);
    const body = await res.text();
    assert.match(body, /yjs_rooms 0\n/);
    assert.match(body, /yjs_connections 0\n/);
    assert.match(body, /yjs_uptime_seconds \d+\n/);
  } finally {
    await server.close();
  }
});
