// SPDX-FileCopyrightText: 2026 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdtemp, rm } from 'node:fs/promises';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { after, before, test } from 'node:test';
import { Client } from 'pg';
import { PGlite } from '@electric-sql/pglite';
import { vector } from '@electric-sql/pglite-pgvector';
import { PGLiteSocketServer } from '@electric-sql/pglite-socket';

let dataDir;
let port;
let database;
let server;
let client;

async function unusedPort() {
  const socket = net.createServer();
  socket.listen(0, '127.0.0.1');
  await once(socket, 'listening');
  const address = socket.address();
  assert(address && typeof address !== 'string');
  await new Promise((resolve, reject) => socket.close((error) => error ? reject(error) : resolve()));
  return address.port;
}

async function startDatabase() {
  database = await PGlite.create(dataDir, { extensions: { vector } });
  await database.exec('CREATE EXTENSION IF NOT EXISTS vector');
  server = new PGLiteSocketServer({
    db: database,
    host: '127.0.0.1',
    port,
    maxConnections: 8
  });
  await server.start();
}

async function connect() {
  const connection = new Client({
    host: '127.0.0.1',
    port,
    database: 'postgres',
    user: 'postgres',
    password: 'postgres',
    ssl: false
  });
  await connection.connect();
  return connection;
}

before(async () => {
  dataDir = await mkdtemp(path.join(os.tmpdir(), 'joidy-pglite-'));
  port = await unusedPort();
  await startDatabase();
  client = await connect();
});

after(async () => {
  await client?.end();
  await server?.stop();
  await database?.close();
  if (dataDir) await rm(dataDir, { recursive: true, force: true });
});

test('serves PostgreSQL protocol and pgvector similarity queries', async () => {
  await client.query(`
    CREATE TABLE vector_probe (
      id integer PRIMARY KEY,
      embedding vector(3) NOT NULL
    )
  `);
  await client.query(
    'INSERT INTO vector_probe (id, embedding) VALUES ($1, $2::vector)',
    [1, '[1,2,3]']
  );

  const result = await client.query(
    'SELECT id FROM vector_probe ORDER BY embedding <=> $1::vector LIMIT 1',
    ['[1,2,4]']
  );
  assert.deepEqual(result.rows, [{ id: 1 }]);
});

test('serializes concurrent multi-statement transactions without losing writes', async () => {
  await client.query('CREATE TABLE concurrent_probe (id integer PRIMARY KEY)');
  const connections = await Promise.all(Array.from({ length: 4 }, connect));

  try {
    await Promise.all(
      connections.map(async (connection, index) => {
        await connection.query('BEGIN');
        await connection.query('INSERT INTO concurrent_probe (id) VALUES ($1)', [index + 1]);
        await connection.query('SELECT count(*) FROM concurrent_probe');
        await connection.query('COMMIT');
      })
    );
    const result = await client.query('SELECT count(*)::integer AS count FROM concurrent_probe');
    assert.equal(result.rows[0].count, 4);
  } finally {
    await Promise.all(connections.map((connection) => connection.end()));
  }
});

test('persists data across database restarts', async () => {
  await client.query('CREATE TABLE persistence_probe (value text NOT NULL)');
  await client.query('INSERT INTO persistence_probe (value) VALUES ($1)', ['survives restart']);
  await client.end();
  client = undefined;

  await server.stop();
  server = undefined;
  await database.close();
  database = undefined;

  await startDatabase();
  client = await connect();
  const result = await client.query('SELECT value FROM persistence_probe');
  assert.deepEqual(result.rows, [{ value: 'survives restart' }]);
});
