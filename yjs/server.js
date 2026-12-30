// SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * Standalone Yjs WebSocket synchronization server for Joidy (#771).
 *
 * Responsibilities:
 * - Speaks the standard y-websocket binary sync + awareness protocol on port 8003
 * - Authenticates every WebSocket connection against the Joidy API (JWT or share token)
 * - Enforces viewer (read-only) vs editor/owner permissions per connection
 * - Loads/persists binary `notes.crdt_state` + derived Markdown to the API (2s debounce + on disconnect)
 * - Exposes internal endpoints for collaborator presence and vault-watcher external updates
 */

import http from 'node:http';
import crypto from 'node:crypto';
import { WebSocketServer } from 'ws';
import * as Y from 'yjs';
import * as syncProtocol from 'y-protocols/sync';
import * as awarenessProtocol from 'y-protocols/awareness';
import * as encoding from 'lib0/encoding';
import * as decoding from 'lib0/decoding';
import { applyMarkdownToXmlFragment, xmlFragmentToMarkdown } from './markdown.js';

const MESSAGE_SYNC = 0;
const MESSAGE_AWARENESS = 1;

function timingSafeEqualStr(a, b) {
  if (!a || !b) return false;
  const bufA = Buffer.from(a);
  const bufB = Buffer.from(b);
  if (bufA.length !== bufB.length) return false;
  return crypto.timingSafeEqual(bufA, bufB);
}

function parseNoteIdFromPath(pathname) {
  // Supports /yjs/123, /yjs/note-123, /123, /note-123
  const trimmed = pathname.replace(/^\/+|\/+$/g, '');
  const segments = trimmed.split('/').filter(Boolean);
  const last = segments[segments.length - 1] || '';
  const match = last.match(/^(?:note-)?(\d+)$/);
  return match ? Number(match[1]) : null;
}

// JWT extraction order: `?token=` query first, then the first non-'bearer'
// Sec-WebSocket-Protocol offer. The frontend sends `['bearer', jwt]` as
// subprotocols so the token never lands in request URLs or access logs
// (#2488); the query-param fallback is retained for backward compatibility
// with older clients and can be removed once none remain.
function extractJwtFromRequest(req, urlObj) {
  const queryToken = urlObj.searchParams.get('token');
  if (queryToken) return queryToken;
  const protoHeader = req.headers['sec-websocket-protocol'] || '';
  const offered = String(protoHeader)
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  for (const item of offered.slice(0, 4)) {
    if (item !== 'bearer') return item;
  }
  return null;
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on('data', (chunk) => {
      size += chunk.length;
      if (size > 5 * 1024 * 1024) {
        reject(new Error('Payload too large'));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => {
      try {
        const text = Buffer.concat(chunks).toString('utf8');
        resolve(text ? JSON.parse(text) : {});
      } catch (err) {
        reject(err);
      }
    });
    req.on('error', reject);
  });
}

function sendBinary(ws, payload) {
  if (ws.readyState === ws.OPEN) {
    ws.send(payload, (err) => {
      if (err) {
        try {
          ws.close();
        } catch {
          // ignore
        }
      }
    });
  }
}

export function createYjsServer(options = {}) {
  const apiUrl = (options.apiUrl || process.env.API_URL || 'http://api:8000').replace(/\/+$/, '');
  const internalSecret = options.internalSecret ?? process.env.INTERNAL_SECRET ?? '';
  const persistDebounceMs = options.persistDebounceMs ?? Number(process.env.YJS_PERSIST_DEBOUNCE_MS || 2000);

  const internalHeaders = () => {
    const h = { 'Content-Type': 'application/json' };
    if (internalSecret) h['X-Internal-Secret'] = internalSecret;
    return h;
  };

  const authorize =
    options.authorize ||
    (async ({ noteId, jwtToken, shareToken, peerHost, displayName }) => {
      const res = await fetch(`${apiUrl}/internal/collab/notes/${noteId}/authorize`, {
        method: 'POST',
        headers: internalHeaders(),
        body: JSON.stringify({
          jwt_token: jwtToken || null,
          share_token: shareToken || null,
          peer_host: peerHost || null,
          display_name: displayName || null,
        }),
      });
      if (!res.ok) return { allowed: false, reason: `API auth returned ${res.status}` };
      return res.json();
    });

  const loadState =
    options.loadState ||
    (async (noteId) => {
      const res = await fetch(`${apiUrl}/internal/collab/notes/${noteId}/crdt`, {
        headers: internalHeaders(),
      });
      if (!res.ok) return null;
      return res.json();
    });

  const saveState =
    options.saveState ||
    (async (noteId, { crdtStateB64, content }) => {
      const res = await fetch(`${apiUrl}/internal/collab/notes/${noteId}/crdt`, {
        method: 'PUT',
        headers: internalHeaders(),
        body: JSON.stringify({
          crdt_state_b64: crdtStateB64,
          content,
        }),
      });
      if (!res.ok) {
        throw new Error(`Failed to persist CRDT state for note ${noteId}: HTTP ${res.status}`);
      }
      return res.json();
    });

  /** @type {Map<number, {
   *   noteId: number,
   *   doc: Y.Doc,
   *   awareness: awarenessProtocol.Awareness,
   *   conns: Map<import('ws').WebSocket, { controlledIds: Set<number>, role: string, user: object }>,
   *   persistTimer: ReturnType<typeof setTimeout> | null,
   *   dirty: boolean,
   *   ready: Promise<void>
   * }>} */
  const rooms = new Map();

  async function flushRoom(room) {
    if (room.persistTimer) {
      clearTimeout(room.persistTimer);
      room.persistTimer = null;
    }
    if (!room.dirty) return;
    room.dirty = false;
    const state = Y.encodeStateAsUpdate(room.doc);
    const crdtStateB64 = Buffer.from(state).toString('base64');
    const content = xmlFragmentToMarkdown(room.doc.getXmlFragment('default'));
    try {
      await saveState(room.noteId, { crdtStateB64, content });
    } catch (err) {
      room.dirty = true;
      console.error(`[yjs] persist error for note ${room.noteId}:`, err?.message || err);
    }
  }

  function schedulePersist(room) {
    room.dirty = true;
    if (room.persistTimer) clearTimeout(room.persistTimer);
    room.persistTimer = setTimeout(() => {
      room.persistTimer = null;
      void flushRoom(room);
    }, persistDebounceMs);
  }

  function getOrCreateRoom(noteId) {
    let room = rooms.get(noteId);
    if (room) return room;

    const doc = new Y.Doc();
    const awareness = new awarenessProtocol.Awareness(doc);
    awareness.setLocalState(null);

    room = {
      noteId,
      doc,
      awareness,
      conns: new Map(),
      persistTimer: null,
      dirty: false,
      ready: Promise.resolve(),
    };

    doc.on('update', (update, origin) => {
      // Broadcast Yjs delta to all connected clients except the sender
      const encoder = encoding.createEncoder();
      encoding.writeVarUint(encoder, MESSAGE_SYNC);
      syncProtocol.writeUpdate(encoder, update);
      const message = encoding.toUint8Array(encoder);
      const now = Date.now();
      for (const [conn, connMeta] of room.conns.entries()) {
        if (connMeta.expiresAtMs && now >= connMeta.expiresAtMs) {
          conn.close(4003, 'Share expired');
          continue;
        }
        if (conn !== origin) {
          sendBinary(conn, message);
        }
      }
      // Persist collaborative updates (skip initial load & external-update echoes)
      if (origin !== 'persistence-load' && origin !== 'external-update') {
        schedulePersist(room);
      }
    });

    awareness.on('update', ({ added, updated, removed }, origin) => {
      const changedClients = added.concat(updated, removed);
      if (origin && room.conns.has(origin)) {
        const meta = room.conns.get(origin);
        for (const clientId of added) meta.controlledIds.add(clientId);
        for (const clientId of removed) meta.controlledIds.delete(clientId);
        // Stamp server-verified identity onto awareness states so guests
        // cannot spoof another collaborator's name, ID, color, or role.
        for (const clientId of added.concat(updated)) {
          const state = awareness.states.get(clientId);
          if (state && typeof state === 'object') {
            state.user = {
              id: meta.user.id,
              name: meta.user.name,
              color: meta.user.color,
              role: meta.role,
            };
          }
        }
      }
      const encoder = encoding.createEncoder();
      encoding.writeVarUint(encoder, MESSAGE_AWARENESS);
      encoding.writeVarUint8Array(
        encoder,
        awarenessProtocol.encodeAwarenessUpdate(awareness, changedClients)
      );
      const buff = encoding.toUint8Array(encoder);
      const now = Date.now();
      for (const [conn, connMeta] of room.conns.entries()) {
        if (connMeta.expiresAtMs && now >= connMeta.expiresAtMs) {
          conn.close(4003, 'Share expired');
          continue;
        }
        sendBinary(conn, buff);
      }
    });

    room.ready = (async () => {
      try {
        const persisted = await loadState(noteId);
        if (persisted?.crdt_state_b64) {
          const raw = new Uint8Array(Buffer.from(persisted.crdt_state_b64, 'base64'));
          if (raw.length > 0) {
            Y.applyUpdate(doc, raw, 'persistence-load');
          }
        } else if (persisted?.content) {
          applyMarkdownToXmlFragment(doc, persisted.content, 'persistence-load');
        }
      } catch (err) {
        console.error(`[yjs] failed to load CRDT state for note ${noteId}:`, err?.message || err);
      }
    })();

    rooms.set(noteId, room);
    return room;
  }

  function isInternalAuthorized(req) {
    if (!internalSecret) return true;
    const provided = String(req.headers['x-internal-secret'] || '');
    return timingSafeEqualStr(provided, internalSecret);
  }

  function getCollaboratorsForNote(noteId) {
    const room = rooms.get(noteId);
    if (!room) return [];
    const seen = new Map();
    for (const meta of room.conns.values()) {
      if (meta.user && !seen.has(meta.user.id)) {
        seen.set(meta.user.id, {
          id: meta.user.id,
          name: meta.user.name,
          color: meta.user.color,
          role: meta.role,
        });
      }
    }
    return Array.from(seen.values());
  }

  const httpServer = http.createServer(async (req, res) => {
    let urlObj;
    try {
      urlObj = new URL(req.url || '/', `http://${req.headers.host || 'localhost'}`);
    } catch {
      res.writeHead(400, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ detail: 'Malformed request URL' }));
      return;
    }
    const pathname = urlObj.pathname;

    if (req.method === 'GET' && pathname === '/health') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ status: 'ok', rooms: rooms.size }));
      return;
    }

    const collabMatch = pathname.match(/^\/internal\/notes\/(\d+)\/collaborators$/);
    if (req.method === 'GET' && collabMatch) {
      if (!isInternalAuthorized(req)) {
        res.writeHead(401, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ detail: 'Unauthorized' }));
        return;
      }
      const noteId = Number(collabMatch[1]);
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ note_id: noteId, collaborators: getCollaboratorsForNote(noteId) }));
      return;
    }

    const extMatch = pathname.match(/^\/internal\/notes\/(\d+)\/external-update$/);
    if (req.method === 'POST' && extMatch) {
      if (!isInternalAuthorized(req)) {
        res.writeHead(401, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ detail: 'Unauthorized' }));
        return;
      }
      const noteId = Number(extMatch[1]);
      try {
        const body = await readJsonBody(req);
        const room = rooms.get(noteId);
        if (room) {
          await room.ready;
          applyMarkdownToXmlFragment(room.doc, body.content ?? '', 'external-update');
          // Persist the new CRDT snapshot so restarts see the vault update too
          const state = Y.encodeStateAsUpdate(room.doc);
          const crdtStateB64 = Buffer.from(state).toString('base64');
          await saveState(noteId, { crdtStateB64, content: null }).catch(() => {});
        }
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ status: 'applied', active_room: Boolean(room) }));
      } catch (err) {
        res.writeHead(400, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ detail: err?.message || 'Bad request' }));
      }
      return;
    }

    const shareEventMatch = pathname.match(/^\/internal\/notes\/(\d+)\/share-event$/);
    if (req.method === 'POST' && shareEventMatch) {
      if (!isInternalAuthorized(req)) {
        res.writeHead(401, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ detail: 'Unauthorized' }));
        return;
      }
      const noteId = Number(shareEventMatch[1]);
      try {
        const body = await readJsonBody(req);
        const room = rooms.get(noteId);
        let affected = 0;
        if (room && body.share_id != null) {
          const shareId = Number(body.share_id);
          const now = Date.now();
          for (const [conn, connMeta] of room.conns.entries()) {
            if (connMeta.shareId !== shareId) continue;
            affected += 1;
            if (body.action === 'revoked') {
              conn.close(4003, 'Share revoked');
            } else if (body.action === 'updated') {
              if (body.role === 'viewer' || body.role === 'editor') {
                connMeta.role = body.role;
              }
              connMeta.expiresAtMs = body.expires_at ? Date.parse(body.expires_at) : null;
              if (connMeta.expiresAtMs && now >= connMeta.expiresAtMs) {
                conn.close(4003, 'Share expired');
              }
            }
          }
        }
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ status: 'ok', affected }));
      } catch (err) {
        res.writeHead(400, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ detail: err?.message || 'Bad request' }));
      }
      return;
    }

    res.writeHead(404, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ detail: 'Not found' }));
  });

  const wss = new WebSocketServer({
    noServer: true,
    handleProtocols(protocols) {
      if (protocols.has('bearer')) return 'bearer';
      return false;
    },
  });

  httpServer.on('upgrade', async (req, socket, head) => {
    let urlObj;
    try {
      urlObj = new URL(req.url || '/', `http://${req.headers.host || 'localhost'}`);
    } catch {
      socket.write('HTTP/1.1 400 Bad Request\r\n\r\n');
      socket.destroy();
      return;
    }
    const noteId = parseNoteIdFromPath(urlObj.pathname);
    if (!noteId) {
      socket.write('HTTP/1.1 400 Bad Request\r\n\r\n');
      socket.destroy();
      return;
    }

    const jwtToken = extractJwtFromRequest(req, urlObj);
    const shareToken = urlObj.searchParams.get('share_token');
    const displayName = urlObj.searchParams.get('name');
    const peerHost = req.socket?.remoteAddress || null;

    let auth;
    try {
      auth = await authorize({ noteId, jwtToken, shareToken, peerHost, displayName });
    } catch (err) {
      console.error(`[yjs] auth error for note ${noteId}:`, err?.message || err);
      socket.write('HTTP/1.1 503 Service Unavailable\r\n\r\n');
      socket.destroy();
      return;
    }

    if (!auth?.allowed) {
      socket.write('HTTP/1.1 401 Unauthorized\r\n\r\n');
      socket.destroy();
      return;
    }

    wss.handleUpgrade(req, socket, head, (ws) => {
      wss.emit('connection', ws, req, { noteId, auth });
    });
  });

  wss.on('connection', async (ws, _req, { noteId, auth }) => {
    ws.binaryType = 'arraybuffer';
    const room = getOrCreateRoom(noteId);
    const meta = {
      controlledIds: new Set(),
      role: auth.role || 'viewer',
      shareId: auth.share_id ?? null,
      expiresAtMs: auth.expires_at ? Date.parse(auth.expires_at) : null,
      user: auth.user || { id: 'anon', name: 'Guest', color: '#2f81f7' },
    };
    room.conns.set(ws, meta);

    await room.ready;
    if (ws.readyState !== ws.OPEN) {
      room.conns.delete(ws);
      return;
    }

    // Send Sync Step 1
    {
      const encoder = encoding.createEncoder();
      encoding.writeVarUint(encoder, MESSAGE_SYNC);
      syncProtocol.writeSyncStep1(encoder, room.doc);
      sendBinary(ws, encoding.toUint8Array(encoder));
    }

    // Send current awareness states
    const awarenessStates = room.awareness.getStates();
    if (awarenessStates.size > 0) {
      const encoder = encoding.createEncoder();
      encoding.writeVarUint(encoder, MESSAGE_AWARENESS);
      encoding.writeVarUint8Array(
        encoder,
        awarenessProtocol.encodeAwarenessUpdate(room.awareness, Array.from(awarenessStates.keys()))
      );
      sendBinary(ws, encoding.toUint8Array(encoder));
    }

    ws.on('message', (raw) => {
      try {
        if (meta.expiresAtMs && Date.now() >= meta.expiresAtMs) {
          ws.close(4003, 'Share expired');
          return;
        }
        const message = raw instanceof ArrayBuffer ? new Uint8Array(raw) : new Uint8Array(raw);
        const decoder = decoding.createDecoder(message);
        const messageType = decoding.readVarUint(decoder);

        if (messageType === MESSAGE_SYNC) {
          const syncType = decoding.peekVarUint(decoder);
          // Enforce read-only permission for viewers: allow SyncStep1 (0) so
          // the viewer can pull state, but ignore SyncStep2 (1) and Update (2).
          if (meta.role === 'viewer' && syncType !== syncProtocol.messageYjsSyncStep1) {
            return;
          }
          const encoder = encoding.createEncoder();
          encoding.writeVarUint(encoder, MESSAGE_SYNC);
          syncProtocol.readSyncMessage(decoder, encoder, room.doc, ws);
          if (encoding.length(encoder) > 1) {
            sendBinary(ws, encoding.toUint8Array(encoder));
          }
        } else if (messageType === MESSAGE_AWARENESS) {
          const update = decoding.readVarUint8Array(decoder);
          awarenessProtocol.applyAwarenessUpdate(room.awareness, update, ws);
        }
      } catch (err) {
        console.error(`[yjs] message error in note ${noteId}:`, err?.message || err);
      }
    });

    ws.on('close', async () => {
      const closedMeta = room.conns.get(ws);
      room.conns.delete(ws);
      if (closedMeta && closedMeta.controlledIds.size > 0) {
        awarenessProtocol.removeAwarenessStates(
          room.awareness,
          Array.from(closedMeta.controlledIds),
          null
        );
      }
      if (room.conns.size === 0) {
        await flushRoom(room);
        // Only tear down if no new client joined during flush
        if (room.conns.size === 0) {
          room.awareness.destroy();
          room.doc.destroy();
          rooms.delete(noteId);
        }
      }
    });
  });

  async function close() {
    for (const room of rooms.values()) {
      await flushRoom(room);
      room.awareness.destroy();
      room.doc.destroy();
    }
    rooms.clear();
    await new Promise((resolve) => wss.close(() => resolve()));
    await new Promise((resolve) => httpServer.close(() => resolve()));
  }

  return { httpServer, wss, rooms, close, flushRoom };
}

// Run standalone when executed directly (`node server.js`)
const isMain = import.meta.url === `file://${process.argv[1]}`;
if (isMain) {
  const port = Number(process.env.YJS_PORT || 8003);
  const host = process.env.YJS_HOST || '0.0.0.0';
  const server = createYjsServer();
  server.httpServer.listen(port, host, () => {
    console.log(`[yjs] Listening on http://${host}:${port}`);
  });

  const shutdown = async () => {
    console.log('[yjs] Shutting down gracefully...');
    await server.close();
    process.exit(0);
  };
  process.on('SIGTERM', shutdown);
  process.on('SIGINT', shutdown);
}
