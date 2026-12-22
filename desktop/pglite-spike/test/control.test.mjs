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
  const server = spawn(process.execPath, [fileURLToPath(new URL('../src/server.mjs', import.meta.url))], {
    env: {
      ...process.env,
      JOIDY_PGLITE_DATA_DIR: dataDir,
      JOIDY_PGLITE_PORT: String(port),
      JOIDY_PGLITE_CONTROL_PORT: String(controlPort),
      JOIDY_PGLITE_CONTROL_TOKEN: token
    },
    stdio: ['ignore', 'pipe', 'pipe']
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
