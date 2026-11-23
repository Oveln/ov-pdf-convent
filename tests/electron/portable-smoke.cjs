'use strict';
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { randomUUID } = require('node:crypto');
const { spawn } = require('node:child_process');
const assert = require('node:assert/strict');
const root = path.resolve(__dirname, '../..');
const artifact = path.join(__dirname, 'artifacts');
const executable = path.resolve(process.argv[2] || path.join(root, 'build/electron-dist/OV-Workbench-1.3.1-portable-x64.exe'));
const base = path.join(os.tmpdir(), 'ov-portable-smoke-' + randomUUID());
const profile = path.join(base, 'profile'); fs.mkdirSync(profile, { recursive: true }); fs.mkdirSync(artifact, { recursive: true });
const result = { executable, checks: [] }; let child, socket;
const env = { ...process.env, OV_ELECTRON_USER_DATA: profile, OV_ELECTRON_DATA_DIR: path.join(base, 'data'), OV_OUTPUT_DIR: path.join(base, 'outputs') };
delete env.ELECTRON_RUN_AS_NODE;
function killTree() { if (child?.pid && child.exitCode === null) spawn('taskkill', ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' }); }
(async () => {
  child = spawn(executable, ['--remote-debugging-port=0', '--user-data-dir=' + profile], { cwd: root, env, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: false });
  const closed = new Promise((resolve) => child.once('close', resolve));
  const endpoint = await new Promise((resolve, reject) => {
    let settled = false; let log = '';
    const finish = (url) => { if (settled) return; settled = true; clearTimeout(timeout); watcher.close(); resolve(url); };
    const inspect = () => { try { const [port, uri] = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').trim().split(/\r?\n/); if (/^\d+$/.test(port) && uri.startsWith('/devtools/')) finish('ws://127.0.0.1:' + port + uri); } catch {} };
    const watcher = fs.watch(profile, inspect);
    const timeout = setTimeout(() => { watcher.close(); reject(Error('portable did not expose a test CDP endpoint')); }, 45000);
    const output = (chunk) => { log += chunk.toString(); const match = /DevTools listening on (ws:\/\/127\.0\.0\.1:\d+\/[^\s]+)/.exec(log); if (match) finish(match[1]); };
    child.stdout.on('data', output); child.stderr.on('data', output);
    child.once('error', (error) => { clearTimeout(timeout); watcher.close(); reject(error); });
    child.once('exit', (code) => { if (!settled) { clearTimeout(timeout); watcher.close(); reject(Error('portable exited before UI: ' + code + '\n' + log)); } });
    inspect();
  });
  socket = new WebSocket(endpoint);
  await new Promise((resolve, reject) => { socket.addEventListener('open', resolve, { once: true }); socket.addEventListener('error', reject, { once: true }); });
  const pending = new Map(); let next = 1;
  socket.addEventListener('message', (event) => { const data = JSON.parse(event.data.toString()); const item = pending.get(data.id); if (!item) return; pending.delete(data.id); clearTimeout(item.timer); data.error ? item.reject(Error(JSON.stringify(data.error))) : item.resolve(data.result); });
  const send = (method, params = {}, sessionId) => new Promise((resolve, reject) => { const id = next++; const timer = setTimeout(() => { pending.delete(id); reject(Error('CDP timeout: ' + method)); }, 12000); pending.set(id, { resolve, reject, timer }); socket.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) })); });
  let page;
  for (let attempt = 0; attempt < 20; attempt++) { const { targetInfos } = await send('Target.getTargets'); page = targetInfos.find((item) => item.type === 'page' && item.url.startsWith('http://127.0.0.1:')); if (page) break; await new Promise(resolve => setTimeout(resolve, 100)); }
  assert.ok(page, 'portable page must use its owned backend');
  const { sessionId } = await send('Target.attachToTarget', { targetId: page.targetId, flatten: true });
  const evaluate = async (expression) => { const response = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true }, sessionId); if (response.exceptionDetails) throw Error(JSON.stringify(response.exceptionDetails)); return response.result?.value; };
  await evaluate('new Promise((resolve,reject)=>{if(document.body.innerText.includes("OV")){resolve(true);return}const observer=new MutationObserver(()=>{if(document.body.innerText.includes("OV")){clearTimeout(timer);observer.disconnect();resolve(true)}});const timer=setTimeout(()=>reject(Error("mount timeout")),8000);observer.observe(document.body,{childList:true,subtree:true})})');
  const info = await evaluate('(async()=>({info:await window.ovDesktop.getInfo(),api:(await fetch("/api/tasks")).status,health:await (await fetch("/__desktop/health")).json(),node:typeof window.require,process:typeof window.process}))()');
  assert.equal(info.info.packaged, true); assert.equal(info.api, 200); assert.equal(info.node, 'undefined'); assert.equal(info.process, 'undefined');
  assert.equal((await fetch(new URL('/api/tasks', page.url))).status, 403);
  result.info = info.info; result.origin = new URL(page.url).origin; result.backendPid = info.health.pid; result.checks.push('provided packaged executable launched', 'self-extracted Electron and bundled Python ready', 'narrow bridge, HTTP auth and isolated renderer');
  const screenshot = await send('Page.captureScreenshot', { format: 'png' }, sessionId); fs.writeFileSync(path.join(artifact, 'portable.png'), Buffer.from(screenshot.data, 'base64')); result.checks.push('actual packaged screenshot');
  await evaluate('window.close()').catch(() => {});
  const code = await Promise.race([closed, new Promise((_, reject) => setTimeout(() => reject(Error('portable did not exit')), 15000))]); assert.equal(code, 0);
  assert.throws(() => process.kill(result.backendPid, 0)); result.checks.push('normal close removes bundled sidecar'); result.success = true;
  console.log(JSON.stringify(result, null, 2));
})().catch((error) => { result.error = error.stack || String(error); console.error(result.error); killTree(); process.exitCode = 1; }).finally(async () => {
  socket?.close(); fs.writeFileSync(path.join(artifact, 'portable-result.json'), JSON.stringify(result, null, 2));
  try { fs.rmSync(base, { recursive: true, force: true, maxRetries: 20, retryDelay: 100 }); } catch (error) { console.error('Isolated portable profile retained: ' + base + '\n' + error.message); }
});
