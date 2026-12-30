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
