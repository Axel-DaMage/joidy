// SPDX-FileCopyrightText: 2026 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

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
server.addEventListener('error', (event) => {
  process.stderr.write(`PGlite socket error: ${event.detail}\n`);
});

try {
  await database.exec('CREATE EXTENSION IF NOT EXISTS vector');
  await server.start();
  process.stdout.write(`${JSON.stringify({ event: 'ready', host: '127.0.0.1', port })}\n`);
} catch (error) {
  await database.close();
  throw error;
}

let stopping;
async function shutdown() {
  if (stopping) return stopping;
  stopping = (async () => {
    await server.stop();
    await database.close();
  })();
  return stopping;
}

process.once('SIGINT', () => void shutdown().then(() => process.exit(0)));
process.once('SIGTERM', () => void shutdown().then(() => process.exit(0)));
