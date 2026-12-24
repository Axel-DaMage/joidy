// SPDX-FileCopyrightText: 2026 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

import { timingSafeEqual } from 'node:crypto';
import { createServer } from 'node:http';
import { createInterface } from 'node:readline';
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

const database = await PGlite.create(dataDir, {
  extensions: { vector }
});
const server = new PGLiteSocketServer({
  db: database,
  host: '127.0.0.1',
  port,
  maxConnections: 64,
  debug: process.env.JOIDY_PGLITE_DEBUG === '1'
});
const controlServer = createServer((request, response) => {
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
    const archive = await database.dumpDataDir('gzip');
    const body = Buffer.from(await archive.arrayBuffer());
    response.writeHead(200, {
      'Content-Length': body.length,
      'Content-Type': 'application/gzip'
    });
    response.end(body);
    return;
  }
  response.writeHead(202).end();
  setImmediate(() => void shutdown());
}

try {
  await database.exec('CREATE EXTENSION IF NOT EXISTS vector');
  await server.start();
  await new Promise((resolve, reject) => {
    controlServer.once('error', reject);
    controlServer.listen(controlPort, '127.0.0.1', resolve);
  });
  process.stdout.write(`${JSON.stringify({ event: 'ready', host: '127.0.0.1', port })}\n`);
} catch (error) {
  await server.stop();
  await database.close();
  throw error;
}

let stopping;
async function shutdown() {
  if (stopping) return stopping;
  stopping = (async () => {
    if (controlServer.listening) {
      controlServer.closeIdleConnections();
      await new Promise((resolve, reject) => {
        controlServer.close((error) => error ? reject(error) : resolve());
      });
    }
    await server.stop();
    await database.close();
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
