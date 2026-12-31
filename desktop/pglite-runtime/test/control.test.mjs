// SPDX-FileCopyrightText: 2026 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { fileURLToPath } from 'node:url';
import { mkdtemp, rm } from 'node:fs/promises';
import net from 'node:net';
import { spawn } from 'node:child_process';
import os from 'node:os';
import path from 'node:path';
import { gunzipSync } from 'node:zlib';
import { test } from 'node:test';
import { Client } from 'pg';

async function unusedPort() {
  const socket = net.createServer();
  socket.listen(0, '127.0.0.1');
  await once(socket, 'listening');
  const address = socket.address();
  assert(address && typeof address !== 'string');
  await new Promise((resolve, reject) => socket.close((error) => error ? reject(error) : resolve()));
  return address.port;
}

test('authenticated control API exports a restorable backup and shuts down cleanly', async () => {
  const dataDir = await mkdtemp(path.join(os.tmpdir(), 'joidy-pglite-control-'));
  const port = await unusedPort();
  const controlPort = await unusedPort();
  const token = randomBytes(32).toString('hex');
  const password = randomBytes(32).toString('hex');
  const server = spawn(process.execPath, [fileURLToPath(new URL('../src/server.mjs', import.meta.url))], {
    env: {
      ...process.env,
      JOIDY_PGLITE_DATA_DIR: dataDir,
      JOIDY_PGLITE_PORT: String(port),
      JOIDY_PGLITE_CONTROL_PORT: String(controlPort),
      JOIDY_PGLITE_CONTROL_TOKEN: token,
      JOIDY_PGLITE_PASSWORD: password
    },
    stdio: ['pipe', 'pipe', 'pipe']
  });

  let exited = false;
  server.once('exit', () => {
    exited = true;
  });

  try {
    const [ready] = await Promise.race([
      once(server.stdout, 'data'),
      once(server, 'error').then(([error]) => {
        throw error;
      })
    ]);
    assert.match(ready.toString(), new RegExp(`"port":${port}`));

    const health = await fetch(`http://127.0.0.1:${controlPort}/health`);
    assert.equal(health.status, 200);

    const denied = await fetch(`http://127.0.0.1:${controlPort}/backup`, { method: 'POST' });
    assert.equal(denied.status, 401);

    const backup = await fetch(`http://127.0.0.1:${controlPort}/backup`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` }
    });
    assert.equal(backup.status, 200);
    assert.equal(backup.headers.get('content-type'), 'application/gzip');
    const archive = gunzipSync(Buffer.from(await backup.arrayBuffer()));
    assert.equal(archive.subarray(257, 262).toString(), 'ustar');

    // Wire auth (#2316): the gateway must reject wrong/missing passwords
    // with a standard 28P01 and serve queries for the injected password.
    const bad = new Client({
      host: '127.0.0.1', port, database: 'postgres', user: 'postgres',
      password: 'postgres', ssl: false
    });
    await assert.rejects(bad.connect(), (error) => {
      assert.equal(error.code, '28P01');
      return true;
    });

    const noPassword = new Client({
      host: '127.0.0.1', port, database: 'postgres', user: 'postgres',
      ssl: false
    });
    await assert.rejects(noPassword.connect(), (error) => {
      assert.equal(error.code, '28P01');
      return true;
    });

    const client = new Client({
      host: '127.0.0.1', port, database: 'postgres', user: 'postgres',
      password, ssl: false
    });
    await client.connect();
    assert.equal((await client.query('SELECT 1 AS ok')).rows[0].ok, 1);
    await client.end();

    const shutdown = await fetch(`http://127.0.0.1:${controlPort}/shutdown`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` }
    });
    assert.equal(shutdown.status, 202);
    const timeout = setTimeout(() => server.kill(), 10_000);
    timeout.unref();
    const [exitCode] = await Promise.race([
      once(server, 'exit'),
      once(server, 'close').then(() => {
        throw new Error('PGlite closed without an exit event');
      })
    ]);
    clearTimeout(timeout);
    assert.equal(exitCode, 0);
  } finally {
    if (!exited) {
      server.kill();
      await once(server, 'exit');
    }
    await rm(dataDir, { recursive: true, force: true });
  }
});

test('refuses to boot without a wire password (#2316)', async () => {
  const dataDir = await mkdtemp(path.join(os.tmpdir(), 'joidy-pglite-nopass-'));
  const port = await unusedPort();
  const controlPort = await unusedPort();
  const server = spawn(process.execPath, [fileURLToPath(new URL('../src/server.mjs', import.meta.url))], {
    env: {
      ...process.env,
      JOIDY_PGLITE_DATA_DIR: dataDir,
      JOIDY_PGLITE_PORT: String(port),
      JOIDY_PGLITE_CONTROL_PORT: String(controlPort),
      JOIDY_PGLITE_CONTROL_TOKEN: randomBytes(32).toString('hex'),
      JOIDY_PGLITE_PASSWORD: ''
    },
    stdio: ['pipe', 'pipe', 'pipe']
  });
  try {
    const [exitCode] = await once(server, 'exit');
    assert.notEqual(exitCode, 0);
  } finally {
    if (server.exitCode === null) server.kill();
    await rm(dataDir, { recursive: true, force: true });
  }
});
