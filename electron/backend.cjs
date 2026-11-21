'use strict';
const { spawn } = require('node:child_process');
const { randomBytes } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const readline = require('node:readline');
const { once } = require('node:events');
const { setTimeout: delay } = require('node:timers/promises');
const { TOKEN_HEADER } = require('./security.cjs');

function parseReady(line) {
  if (!line.startsWith('OV_DESKTOP_READY ')) return null;
  const ready = JSON.parse(line.slice(17));
  if (ready.host !== '127.0.0.1' || !Number.isInteger(ready.port) || ready.port < 1024 || ready.port > 65535 || ready.port === 8010 || !Number.isInteger(ready.pid) || ready.pid <= 0 || ready.protocol !== 1) throw new Error('后端 readiness 消息不合法');
  return { origin: 'http://127.0.0.1:' + ready.port, pid: ready.pid };
}
async function finishLog(log, timeoutMs) {
  if (!log || log.destroyed) return;
  await new Promise((resolve) => {
    let done = false;
    const finish = () => { if (done) return; done = true; clearTimeout(timer); for (const event of ['finish', 'close', 'error']) log.removeListener?.(event, finish); resolve(); };
    const timer = setTimeout(() => { try { log.destroy(); } catch {} finish(); }, timeoutMs);
    for (const event of ['finish', 'close', 'error']) log.once?.(event, finish);
    try { log.end(finish); } catch { try { log.destroy(); } catch {} finish(); }
  });
}
async function stopBackend(sidecar, { graceMs = 5000, logGraceMs = 1000 } = {}) {
  if (!sidecar || sidecar.stopped) return;
  if (sidecar.stopping) return sidecar.stopping;
  sidecar.stopping = (async () => {
    const child = sidecar.child;
    try {
      if (child?.pid && child.exitCode === null && child.signalCode === null) {
        const exited = sidecar.closed || once(child, 'close').catch(() => {});
        try { if (child.stdin?.writable) child.stdin.end('shutdown\n'); } catch {}
        await Promise.race([exited, delay(graceMs, undefined, { ref: false })]);
        if (child.exitCode === null && child.signalCode === null) {
          if (process.platform === 'win32') {
            await new Promise((resolve) => { const killer = spawn('taskkill', ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore', timeout: 3000 }); killer.once('close', resolve); killer.once('error', resolve); });
          } else { try { process.kill(-child.pid, 'SIGKILL'); } catch {} }
          await Promise.race([exited, delay(3000, undefined, { ref: false })]);
          if (child.exitCode === null && child.signalCode === null) throw new Error('侧车进程未在退出期限内停止：PID ' + child.pid);
        }
      }
      if (process.platform !== 'win32' && child?.pid) { try { process.kill(-child.pid, 'SIGKILL'); } catch {} }
    } finally {
      try { sidecar.lines?.close(); } catch {}
      await finishLog(sidecar.log, logGraceMs);
      sidecar.stopped = !child?.pid || child.exitCode !== null || child.signalCode !== null;
    }
  })();
  return sidecar.stopping;
}
async function startBackend({ root, dataDir, frontendDist, pythonPath, sidecarPath, outputDir, signal, timeoutMs = 45000 } = {}) {
  if (!root || !dataDir) throw new Error('后端需要项目目录和独立数据目录');
  const logPath = path.join(dataDir, 'logs', 'electron-backend.log');
  let log, sidecar, fault, resolveFailure;
  const failure = new Promise((resolve) => { resolveFailure = resolve; });
  const logFailure = (error) => {
    if (fault) return;
    fault = new Error('后端日志写入失败：' + error.message + '\n日志：' + logPath);
    resolveFailure(fault);
    if (sidecar) void stopBackend(sidecar).catch(() => {});
  };
  try {
    fs.mkdirSync(path.dirname(logPath), { recursive: true });
    log = fs.createWriteStream(logPath, { flags: 'a' });
    log.on('error', logFailure);
    await once(log, 'open');
  } catch (error) {
    log?.destroy();
    throw new Error('无法打开后端日志：' + logPath + '\n' + error.message);
  }
  const token = randomBytes(32).toString('hex');
  const executable = sidecarPath || pythonPath || path.join(root, 'backend', '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  const args = sidecarPath ? [] : ['-u', path.join(root, 'desktop/backend_server.py')];
  const child = spawn(executable, args, { cwd: root, windowsHide: true, detached: process.platform !== 'win32', stdio: ['pipe', 'pipe', 'pipe'], env: { ...process.env, PYTHONUTF8: '1', PYTHONUNBUFFERED: '1', OV_DESKTOP_TOKEN: token, OV_DATA_DIR: dataDir, ...(outputDir ? { OV_OUTPUT_DIR: outputDir } : {}), OV_FRONTEND_DIST: frontendDist || path.join(root, 'frontend/dist'), OV_HOST: '127.0.0.1', OV_PORT: '0' } });
  const closed = once(child, 'close').catch(() => {});
  child.stdin.on('error', () => {});
  sidecar = { child, closed, token, log, logPath, failure, origin: '', stopped: false };
  const writeLog = (chunk) => { if (!fault && !log.destroyed && !log.writableEnded) { try { log.write(chunk); } catch (error) { logFailure(error); } } };
  child.stdout.on('data', writeLog); child.stderr.on('data', writeLog);
  const lines = readline.createInterface({ input: child.stdout }); sidecar.lines = lines;
  let timer, abort;
  try {
    const ready = await Promise.race([new Promise((resolve, reject) => {
      abort = () => reject(new Error('已取消后端启动'));
      signal?.addEventListener('abort', abort, { once: true });
      if (signal?.aborted) { abort(); return; }
      timer = setTimeout(() => reject(new Error('等待后端就绪超时（' + timeoutMs + ' ms）')), timeoutMs);
      child.once('error', (error) => reject(new Error('Python 后端无法启动：' + error.message)));
      child.once('exit', (code, signal) => reject(new Error('后端启动时退出：code=' + code + ', signal=' + signal)));
      lines.on('line', (line) => { try { const value = parseReady(line); if (value) resolve(value); } catch (error) { reject(error); } });
    }), failure.then((error) => { throw error; })]);
    sidecar.backendPid = ready.pid; sidecar.origin = ready.origin;
    const response = await fetch(sidecar.origin + '/__desktop/health', { headers: { [TOKEN_HEADER]: token }, signal: AbortSignal.timeout(5000), redirect: 'error' });
    const health = await response.json();
    if (!response.ok || health.pid !== sidecar.backendPid || health.protocol !== 1 || health.ready !== true) throw new Error('后端健康检查失败');
    if (fault) throw fault;
    return sidecar;
  } catch (error) {
    await stopBackend(sidecar, { graceMs: 500 });
    let tail = ''; try { tail = fs.readFileSync(logPath, 'utf8').slice(-2200); } catch {}
    throw new Error(error.message + '\n日志：' + logPath + (tail ? '\n' + tail.replaceAll(token, '[redacted]') : ''));
  } finally { clearTimeout(timer); if (abort) signal?.removeEventListener('abort', abort); }
}
async function confirmExit(tasks, prompt) {
  if (!Array.isArray(tasks) || tasks.some((task) => ['queued', 'pending', 'running'].includes(task.status))) return Boolean(await prompt());
  return true;
}
module.exports = { parseReady, startBackend, stopBackend, confirmExit };
