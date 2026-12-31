// SPDX-FileCopyrightText: 2026 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

import { randomBytes, timingSafeEqual } from 'node:crypto';
import { chmodSync, mkdtempSync, rmSync } from 'node:fs';
import { createServer as createHttpServer } from 'node:http';
import { connect, createServer as createTcpServer } from 'node:net';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { createInterface } from 'node:readline';
import { Readable } from 'node:stream';
import { PGlite } from '@electric-sql/pglite';
import { vector } from '@electric-sql/pglite-pgvector';
import { PGLiteSocketServer } from '@electric-sql/pglite-socket';

const dataDir = process.env.JOIDY_PGLITE_DATA_DIR;
if (!dataDir) {
  throw new Error('JOIDY_PGLITE_DATA_DIR must point to a persistent database directory');
}

const port = Number(process.env.JOIDY_PGLITE_PORT ?? 55432);
if (!Number.isInteger(port) || port < 1 || port > 65535) {
  throw new Error('JOIDY_PGLITE_PORT must be an integer between 1 and 65535');
}
const controlPort = Number(process.env.JOIDY_PGLITE_CONTROL_PORT);
if (!Number.isInteger(controlPort) || controlPort < 1 || controlPort > 65535) {
  throw new Error('JOIDY_PGLITE_CONTROL_PORT must be an integer between 1 and 65535');
}
const controlToken = process.env.JOIDY_PGLITE_CONTROL_TOKEN;
if (!controlToken || controlToken.length < 32) {
  throw new Error('JOIDY_PGLITE_CONTROL_TOKEN must contain at least 32 characters');
}

// Wire-protocol password. PGlite is built with `initdb --auth=trust`: its
// backend answers AuthenticationOk to ANY credentials, and
// @electric-sql/pglite-socket has no auth hook. Without a gate the published
// loopback port would be writable by any local process that finds the
// ephemeral port (#2316). The supervisor injects a random per-boot password
// via this env and puts the same value in DATABASE_URL; without it the
// process refuses to boot rather than expose an unauthenticated database.
const wirePassword = process.env.JOIDY_PGLITE_PASSWORD;
if (!wirePassword || wirePassword.length < 32) {
  throw new Error('JOIDY_PGLITE_PASSWORD must contain at least 32 characters');
}
const expectedPassword = Buffer.from(wirePassword, 'utf8');

const database = await PGlite.create(dataDir, {
  extensions: { vector }
});

// PostgreSQL wire-protocol framing constants for the auth gateway below.
const SSL_REQUEST_CODE = 80877103;
const GSSENC_REQUEST_CODE = 80877104;
const CANCEL_REQUEST_CODE = 80877102;
const PROTOCOL_V3 = 196608; // 3.0
const MAX_STARTUP_PACKET_LENGTH = 10000; // mirrors Postgres' limit
const AUTH_TIMEOUT_MS = 10_000;
const MAX_WIRE_CONNECTIONS = 64;

const AUTH_REQUEST_CLEARTEXT = (() => {
  const packet = Buffer.alloc(9);
  packet.write('R', 0, 'ascii');
  packet.writeInt32BE(8, 1);
  packet.writeInt32BE(3, 5); // AuthenticationCleartextPassword
  return packet;
})();

function errorResponsePacket(code, message) {
  const fields = Buffer.from(`SFATAL\0VFATAL\0C${code}\0M${message}\0\0`, 'utf8');
  const packet = Buffer.alloc(5 + fields.length);
  packet.write('E', 0, 'ascii');
  packet.writeInt32BE(4 + fields.length, 1);
  fields.copy(packet, 5);
  return packet;
}

// Private endpoint for the real PGLiteSocketServer: never a TCP port. On
// Unix a socket file inside a 0700 temp dir (filesystem permissions gate
// access; a tmpdir path also stays short of the 108-char sun_path limit).
// On Windows a randomly named pipe — not enumerable by port scanning and
// restricted to the creating user by the default pipe ACL.
let innerSocketPath;
let innerDir;
if (process.platform === 'win32') {
  innerSocketPath = `\\\\.\\pipe\\joidy-pglite-${randomBytes(16).toString('hex')}`;
} else {
  innerDir = mkdtempSync(path.join(tmpdir(), 'joidy-pglite-'));
  chmodSync(innerDir, 0o700);
  innerSocketPath = path.join(innerDir, 'pglite.sock');
}

const server = new PGLiteSocketServer({
  db: database,
  path: innerSocketPath,
  maxConnections: MAX_WIRE_CONNECTIONS,
  debug: process.env.JOIDY_PGLITE_DEBUG === '1'
});

// Bridge an authenticated client socket to the private PGlite endpoint:
// replay the startup packet the gateway consumed (plus any pipelined
// bytes), then splice the two sockets. PGlite's own AuthenticationOk and
// ParameterStatus flow back to the client untouched.
function bridgeToInner(client, startupPacket, buffered) {
  const inner = connect(innerSocketPath);
  inner.once('error', () => client.destroy());
  inner.once('close', () => client.destroy());
  client.once('error', () => inner.destroy());
  client.once('close', () => inner.destroy());
  inner.once('connect', () => {
    inner.write(startupPacket);
    if (buffered.length > 0) inner.write(buffered);
    client.pipe(inner);
    inner.pipe(client);
  });
}

// Password gate on the public TCP port. Speaks just enough of the
// PostgreSQL v3 handshake to force clients through the password message:
// SSLRequest/GSSENC get 'N' (loopback is already private), a protocol-3.0
// StartupMessage gets AuthenticationCleartextPassword, and only a matching
// 'p' PasswordMessage opens the bridge. Failed or malformed handshakes get
// a real ErrorResponse so libpq clients report a normal auth failure.
const gatedClients = new Set();
function gateClientConnection(client) {
  let buffer = Buffer.alloc(0);
  let phase = 'startup';
  let startupPacket;
  const authTimer = setTimeout(() => client.destroy(), AUTH_TIMEOUT_MS);
  gatedClients.add(client);
  client.once('close', () => gatedClients.delete(client));

  const reject = (code, message) => {
    clearTimeout(authTimer);
    if (client.writable) {
      client.write(errorResponsePacket(code, message), () => client.destroy());
    } else {
      client.destroy();
    }
  };

  const onData = (chunk) => {
    buffer = Buffer.concat([buffer, chunk]);
    while (phase === 'startup' && buffer.length >= 8) {
      const length = buffer.readInt32BE(0);
      if (length < 8 || length > MAX_STARTUP_PACKET_LENGTH) {
        reject('08P01', 'invalid startup packet');
        return;
      }
      if (buffer.length < length) break;
      const packet = buffer.subarray(0, length);
      buffer = buffer.subarray(length);
      const code = packet.readInt32BE(4);
      if (code === SSL_REQUEST_CODE || code === GSSENC_REQUEST_CODE) {
        client.write('N');
        continue;
      }
      if (code === CANCEL_REQUEST_CODE) {
        // Cancel requests carry no credentials; PGlite ignores them anyway —
        // drop them at the gate rather than relay unauthenticated bytes.
        clearTimeout(authTimer);
        client.destroy();
        return;
      }
      if (code !== PROTOCOL_V3) {
        reject('0A000', 'unsupported frontend protocol');
        return;
      }
      startupPacket = packet;
      phase = 'password';
      client.write(AUTH_REQUEST_CLEARTEXT);
      break;
    }
    if (phase !== 'password' || buffer.length < 5) return;
    const length = buffer.readInt32BE(1);
    if (length < 5 || length > MAX_STARTUP_PACKET_LENGTH) {
      reject('08P01', 'invalid password message');
      return;
    }
    if (buffer.length < 1 + length) return;
    const message = buffer.subarray(0, 1 + length);
    const rest = buffer.subarray(1 + length);
    if (message[0] !== 0x70 /* 'p' */) {
      reject('08P01', 'expected password message');
      return;
    }
    // 'p' + Int32 length + password + NUL → password bytes are [5, length).
    const candidate = message.subarray(5, length);
    if (candidate.length !== expectedPassword.length ||
        !timingSafeEqual(candidate, expectedPassword)) {
      reject('28P01', 'password authentication failed');
      return;
    }
    clearTimeout(authTimer);
    client.removeListener('data', onData);
    bridgeToInner(client, startupPacket, rest);
  };

  client.on('data', onData);
  client.on('error', () => client.destroy());
}

// No maxConnections on the gateway: excess clients still authenticate and
// are then rejected by the inner server with an explicit "Too many
// connections" message instead of a silent backlog drop.
const gateway = createTcpServer(gateClientConnection);

const controlServer = createHttpServer((request, response) => {
  void handleControlRequest(request, response).catch((error) => {
    process.stderr.write(`PGlite control error: ${error}\n`);
    if (!response.headersSent) response.writeHead(500);
    response.end();
  });
});
server.addEventListener('error', (event) => {
  process.stderr.write(`PGlite socket error: ${event.detail}\n`);
});

function authorized(request) {
  const authorization = request.headers.authorization ?? '';
  const expected = Buffer.from(`Bearer ${controlToken}`);
  const actual = Buffer.from(authorization);
  return actual.length === expected.length && timingSafeEqual(actual, expected);
}

async function handleControlRequest(request, response) {
  if (request.method === 'GET' && request.url === '/health') {
    response.writeHead(200).end();
    return;
  }
  if (request.method !== 'POST' || !['/backup', '/shutdown'].includes(request.url)) {
    response.writeHead(404).end();
    return;
  }
  if (!authorized(request)) {
    response.writeHead(401).end();
    return;
  }
  if (request.url === '/backup') {
    // dumpDataDir materializes the archive in memory upstream — that is a
    // PGlite API limitation, not something this endpoint can avoid. What it
    // CAN avoid is a second full copy: stream the Blob to the socket
    // (chunked encoding, no Content-Length) instead of buffering it into
    // one contiguous Buffer first (#2316). doCheckpoint flushes WAL so the
    // tarball is a consistent backup.
    const archive = await database.dumpDataDir('gzip', true);
    response.writeHead(200, { 'Content-Type': 'application/gzip' });
    Readable.fromWeb(archive.stream()).pipe(response);
    return;
  }
  response.writeHead(202).end();
  setImmediate(() => void shutdown());
}

try {
  await database.exec('CREATE EXTENSION IF NOT EXISTS vector');
  await server.start();
  await new Promise((resolve, reject) => {
    gateway.once('error', reject);
    gateway.listen(port, '127.0.0.1', resolve);
  });
  await new Promise((resolve, reject) => {
    controlServer.once('error', reject);
    controlServer.listen(controlPort, '127.0.0.1', resolve);
  });
  process.stdout.write(`${JSON.stringify({ event: 'ready', host: '127.0.0.1', port })}\n`);
} catch (error) {
  gateway.close();
  await server.stop();
  await database.close();
  if (innerDir) rmSync(innerDir, { recursive: true, force: true });
  throw error;
}

let stopping;
async function shutdown() {
  if (stopping) return stopping;
  stopping = (async () => {
    // Stop accepting first; the gateway close callback fires once the last
    // client socket is gone — stopping the inner server below destroys them.
    const gatewayClosed = gateway.listening
      ? new Promise((resolve) => gateway.close(() => resolve()))
      : Promise.resolve();
    if (controlServer.listening) {
      controlServer.closeIdleConnections();
      await new Promise((resolve, reject) => {
        controlServer.close((error) => error ? reject(error) : resolve());
      });
    }
    await server.stop();
    await database.close();
    // Bridged clients die with their inner sockets above; clients still
    // mid-handshake are destroyed here so gatewayClosed cannot stall on
    // the AUTH_TIMEOUT_MS timer.
    for (const client of gatedClients) client.destroy();
    await gatewayClosed;
    if (innerDir) rmSync(innerDir, { recursive: true, force: true });
  })();
  return stopping;
}

const controlInput = createInterface({ input: process.stdin });
controlInput.once('line', (line) => {
  if (line.trim() === 'shutdown') {
    void shutdown()
      .then(() => process.exit(0))
      .catch((error) => {
        process.stderr.write(`PGlite shutdown failed: ${error}\n`);
        process.exit(1);
      });
  }
});
controlInput.once('close', () => {
  void shutdown()
    .then(() => process.exit(0))
    .catch((error) => {
      process.stderr.write(`PGlite shutdown failed: ${error}\n`);
      process.exit(1);
    });
});

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.once(signal, () => {
    void shutdown()
      .then(() => process.exit(0))
      .catch((error) => {
        process.stderr.write(`PGlite shutdown failed: ${error}\n`);
        process.exit(1);
      });
  });
}
