const { test } = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');
const modulePath = path.resolve(__dirname, '../../electron/backend.cjs');
function backend() { assert.ok(fs.existsSync(modulePath), 'Electron backend lifecycle implementation is missing'); return require(modulePath); }
const root = path.resolve(__dirname, '../..');
test('real Python sidecar uses dynamic loopback port and authorization, then exits', { timeout: 45000 }, async () => {
  const { startBackend, stopBackend } = backend();
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ov-electron-test-'));
  let sidecar;
  const previousOutput = process.env.OV_OUTPUT_DIR;
  process.env.OV_OUTPUT_DIR = path.join(dataDir, 'intended-output');
  try {
    sidecar = await startBackend({ root, dataDir, frontendDist: path.join(root, 'frontend/dist'), timeoutMs: 30000 });
    assert.match(sidecar.origin, /^http:\/\/127\.0\.0\.1:\d+$/);
    assert.notEqual(new URL(sidecar.origin).port, '8010');
    assert.ok(sidecar.token.length >= 64);
    assert.equal((await fetch(sidecar.origin + '/api/tasks')).status, 403);
    const response = await fetch(sidecar.origin + '/api/tasks', { headers: { 'X-OV-Desktop-Token': sidecar.token } });
    assert.equal(response.status, 200);
    assert.deepEqual(await response.json(), []);
    const config = await (await fetch(sidecar.origin + '/api/config', { headers: { 'X-OV-Desktop-Token': sidecar.token } })).json();
    assert.equal(config.output_dir, path.join(dataDir, 'intended-output'));
    await stopBackend(sidecar, { graceMs: 5000 });
    assert.throws(() => process.kill(sidecar.child.pid, 0));
  } finally { if (previousOutput === undefined) delete process.env.OV_OUTPUT_DIR; else process.env.OV_OUTPUT_DIR = previousOutput; if (sidecar) await stopBackend(sidecar); fs.rmSync(dataDir, { recursive: true, force: true }); }
});
test('canceling a cold startup terminates its child immediately', { timeout: 10000 }, async () => {
  const { startBackend } = backend(); const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ov-electron-abort-'));
  const controller = new AbortController();
  const started = Date.now();
  const result = startBackend({ root, dataDir, sidecarPath: process.execPath, signal: controller.signal, timeoutMs: 5000 });
  setTimeout(() => controller.abort(), 40);
  try { await assert.rejects(result, /取消/); assert.ok(Date.now() - started < 3000); }
  finally { fs.rmSync(dataDir, { recursive: true, force: true }); }
});
test('missing Python executable produces readable diagnostics and log path', async () => {
  const { startBackend } = backend(); const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ov-electron-fail-'));
  try { await assert.rejects(startBackend({ root, dataDir, pythonPath: path.join(dataDir, 'missing-python.exe'), timeoutMs: 1000 }), /后端|Python|日志/); }
  finally { fs.rmSync(dataDir, { recursive: true, force: true }); }
});
test('stopping a contained backend also removes a surviving engine process', { timeout: 15000 }, async () => {
  const { stopBackend } = backend();
  const { spawn } = require('node:child_process');
  const { createInterface } = require('node:readline');
  const child = spawn(path.join(root, 'backend/.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python'), ['-u', path.join(__dirname, 'tree-fixture.py')], { stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true, detached: process.platform !== 'win32' });
  const sidecar = { child };
  const lines = createInterface({ input: child.stdout });
  const enginePid = await new Promise((resolve, reject) => { const timer = setTimeout(() => reject(Error('fixture not ready')), 5000); lines.once('line', (line) => { clearTimeout(timer); resolve(JSON.parse(line).enginePid); }); child.once('error', reject); });
  try {
    process.kill(enginePid, 0);
    await stopBackend(sidecar, { graceMs: 2000 });
    assert.throws(() => process.kill(enginePid, 0), 'engine must not survive its backend');
  } finally { await stopBackend(sidecar); lines.close(); try { process.kill(enginePid, 'SIGKILL'); } catch {} }
});
test('log open errors become readable startup failures', async () => {
  const { startBackend } = backend(); const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ov-log-open-'));
  fs.mkdirSync(path.join(dataDir, 'logs/electron-backend.log'), { recursive: true });
  let sidecar;
  try { await assert.rejects(startBackend({ root, dataDir }).then(value => { sidecar = value; return value; }), /日志|log|EISDIR|EPERM/); }
  finally { await backend().stopBackend(sidecar); fs.rmSync(dataDir, { recursive: true, force: true }); }
});
test('log write errors stop the real backend without uncaught exceptions', { timeout: 15000 }, async () => {
  const { startBackend, stopBackend } = backend(); const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ov-log-write-')); let sidecar;
  try { sidecar = await startBackend({ root, dataDir }); sidecar.log.emit('error', new Error('disk full')); const error = await sidecar.failure; assert.match(error.message, /日志/); await stopBackend(sidecar); assert.throws(() => process.kill(sidecar.backendPid, 0)); }
  finally { if(sidecar) await stopBackend(sidecar); fs.rmSync(dataDir, { recursive: true, force: true }); }
});
test('a log that never finishes cannot block shutdown indefinitely', { timeout: 5000 }, async () => {
  const { stopBackend } = backend(); let destroyed = false;
  const sidecar = { log: { destroyed: false, end() {}, destroy() { destroyed = true; } } };
  await Promise.race([stopBackend(sidecar, { logGraceMs: 40 }), new Promise((_, reject) => setTimeout(() => reject(Error('log finish blocked shutdown')), 500))]);
  assert.equal(destroyed, true); assert.equal(sidecar.stopped, true);
});
test('parent EOF during a blocked import removes the cold sidecar', { timeout: 10000 }, async () => {
  const { stopBackend } = backend(); const { spawn } = require('node:child_process'); const { once } = require('node:events'); const { createInterface } = require('node:readline');
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ov-cold-parent-'));
  const child = spawn(path.join(root, 'backend/.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python'), ['-u', path.join(__dirname, 'cold-parent-fixture.py')], { env: { ...process.env, OV_DATA_DIR: dataDir, OV_DESKTOP_TOKEN: 'a'.repeat(64) }, stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true, detached: process.platform !== 'win32' });
  const lines = createInterface({ input: child.stdout });
  try {
    await once(lines, 'line'); const exited = once(child, 'exit'); child.stdin.end();
    const outcome = await Promise.race([exited, new Promise((_, reject) => setTimeout(() => reject(Error('cold sidecar ignored parent EOF')), 1200))]);
    assert.equal(outcome[0], 0);
  } finally { await stopBackend({ child }, { graceMs: 20 }); lines.close(); fs.rmSync(dataDir, { recursive: true, force: true }); }
});
test('fake readiness and nonloopback messages cannot select a backend', () => {
  const { parseReady } = backend();
  assert.equal(parseReady('unrelated log'), null);
  for (const line of ['OV_DESKTOP_READY {"host":"0.0.0.0","port":1234,"pid":12,"protocol":1}', 'OV_DESKTOP_READY {"host":"127.0.0.1","port":8010,"pid":12,"protocol":1}', 'OV_DESKTOP_READY {}']) assert.throws(() => parseReady(line));
  assert.deepEqual(parseReady('OV_DESKTOP_READY {"host":"127.0.0.1","port":43129,"pid":12,"protocol":1}'), { origin: 'http://127.0.0.1:43129', pid: 12 });
});
test('close decision confirms queued or running jobs and lets cancellation keep app open', async () => {
  const { confirmExit } = backend();
  assert.equal(await confirmExit([{ status: 'done' }], async () => { throw Error('unnecessary prompt'); }), true);
  assert.equal(await confirmExit([{ status: 'running' }], async () => false), false);
  assert.equal(await confirmExit([{ status: 'queued' }], async () => true), true);
  assert.equal(await confirmExit(null, async () => false), false);
});
