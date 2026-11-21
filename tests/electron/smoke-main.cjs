'use strict';
const { app, BrowserWindow, dialog } = require('electron');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { once } = require('node:events');
const { boot, requestQuit } = require('../../electron/main.cjs');
const artifacts = process.env.OV_ELECTRON_SMOKE_ARTIFACTS;
const result = { checks: [] };
function record(name) { result.checks.push(name); }
function save() { fs.mkdirSync(artifacts, { recursive: true }); fs.writeFileSync(path.join(artifacts, 'result.json'), JSON.stringify(result, null, 2)); }
const timer = setTimeout(() => { result.error = 'Electron smoke timed out'; save(); void requestQuit({ force: true }).finally(() => app.exit(1)); }, 45000);
if (process.env.OV_ELECTRON_SMOKE_SECOND === '1') {
  boot().then(async (runtime) => { clearTimeout(timer); if (runtime) { await requestQuit({ force: true }); app.exit(2); } else app.quit(); });
} else (async () => {
  const runtime = await boot();
  assert.ok(runtime);
  const { window, backend } = runtime;
  result.backendPid = backend.backendPid; result.launcherPid = backend.child.pid; result.origin = backend.origin;
  assert.equal((await fetch(backend.origin + '/api/tasks')).status, 403); record('unauthorized HTTP rejected');
  const contents = window.webContents;
  await contents.executeJavaScript('new Promise((resolve,reject)=>{if(document.body.innerText.includes("OV")){resolve();return}const observer=new MutationObserver(()=>{if(document.body.innerText.includes("OV")){clearTimeout(timer);observer.disconnect();resolve()}});const timer=setTimeout(()=>{observer.disconnect();reject(Error("workbench mount timeout"))},8000);observer.observe(document.body,{childList:true,subtree:true,characterData:true})})');
  const preferences = contents.getLastWebPreferences();
  assert.equal(preferences.nodeIntegration, false); assert.equal(preferences.contextIsolation, true); assert.equal(preferences.sandbox, true); record('renderer isolation and sandbox');
  const renderer = await contents.executeJavaScript(
    '(async () => { const info = await window.ovDesktop.getInfo(); const tasks = await fetch("/api/tasks"); const ws = await new Promise((resolve,reject) => { const socket = new WebSocket(location.origin.replace("http:","ws:") + "/ws"); const timeout = setTimeout(() => {socket.close();reject(Error("websocket timeout"))},5000); socket.onopen=()=>{clearTimeout(timeout);socket.close();resolve(true)};socket.onerror=()=>reject(Error("websocket unauthorized")); }); return { info, keys: Object.keys(window.ovDesktop).sort(), taskStatus: tasks.status, tasks: await tasks.json(), ws, node: typeof window.require, process: typeof window.process, text: document.body.innerText }; })()'
  );
  assert.deepEqual(renderer.keys, ['getInfo', 'loadPreferences', 'pickFile', 'pickFolder', 'savePreferences']); assert.equal(renderer.info.mode, 'electron'); assert.equal(renderer.taskStatus, 200); assert.deepEqual(renderer.tasks, []); assert.equal(renderer.ws, true); assert.equal(renderer.node, 'undefined'); assert.equal(renderer.process, 'undefined'); assert.ok(renderer.text.includes('OV'));
  result.info = renderer.info; record('real renderer top-level HTTP, API, WebSocket and narrow bridge');
  if (process.env.OV_ELECTRON_SMOKE_PHASE === 'restart') {
    const prefs = await contents.executeJavaScript('({dpi:localStorage.getItem("ov.dpi"),theme:localStorage.getItem("ov.theme")})');
    assert.deepEqual(prefs, { dpi: '400', theme: 'dark' });
    assert.equal(await contents.executeJavaScript('document.documentElement.classList.contains("dark")'), true);
    assert.notEqual(backend.origin, process.env.OV_ELECTRON_PREVIOUS_ORIGIN); record('DPI/theme preserved after restart with a different dynamic port');
  } else {
    await contents.executeJavaScript('localStorage.setItem("ov.dpi","400");localStorage.setItem("ov.theme","dark")');
    record('DPI/theme mutations persisted through renderer storage hook');
  }
  dialog.showOpenDialog = async () => ({ canceled: true, filePaths: [] });
  const cancellation = await contents.executeJavaScript('(async()=>({folder:await window.ovDesktop.pickFolder(""), file:await window.ovDesktop.pickFile(["Excel (*.xlsx)"]),invalid:await window.ovDesktop.pickFolder({bad:true}).then(()=>false,()=>true)}))()');
  assert.deepEqual(cancellation, { folder: '', file: '', invalid: true }); record('real IPC cancellation and invalid parameters');
  const downloadPath = path.join(artifacts, 'template.xlsx');
  const downloaded = new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(Error('relative download timeout')), 7000);
    contents.session.once('will-download', (_event, item) => { item.setSavePath(downloadPath); item.once('done', (_event, state) => { clearTimeout(timeout); state === 'completed' ? resolve() : reject(Error('download ' + state)); }); });
  });
  await contents.executeJavaScript('(()=>{const a=document.createElement("a");a.href="/api/sheet/template";a.download="template.xlsx";document.body.append(a);a.click();a.remove()})()');
  await downloaded; assert.ok(fs.statSync(downloadPath).size > 100); record('relative authenticated download');
  await contents.executeJavaScript('window.open("https://example.com/")'); assert.equal(BrowserWindow.getAllWindows().length, 1); record('new window rejected');
  const original = contents.getURL();
  const navigation = once(contents, 'will-frame-navigate');
  await contents.executeJavaScript('location.href="https://example.com/"'); await navigation;
  assert.equal(contents.getURL(), original); record('external top-level navigation rejected');
  const { spawn } = require('node:child_process');
  const second = spawn(process.execPath, [__filename], { env: { ...process.env, OV_ELECTRON_SMOKE_SECOND: '1' }, stdio: 'ignore', windowsHide: true });
  const secondExit = await Promise.race([once(second, 'exit'), new Promise((_, reject) => setTimeout(() => { second.kill(); reject(Error('single instance timeout')); }, 5000))]);
  assert.equal(secondExit[0], 0); assert.equal(BrowserWindow.getAllWindows().length, 1); record('single instance focuses existing window');
  const image = await contents.capturePage(); fs.writeFileSync(path.join(artifacts, 'workbench.png'), image.toPNG()); record('actual Electron screenshot');
  // Keep OS modal UI out of unattended smoke while exercising the production close path.
  const realFetch = global.fetch;
  global.fetch = async (...args) => String(args[0]).endsWith('/api/tasks') ? new Response('[{"status":"running"}]', { status: 200 }) : realFetch(...args);
  dialog.showMessageBox = async () => ({ response: 0 });
  assert.equal(await requestQuit(), false); assert.equal(window.isDestroyed(), false); record('busy close cancellation keeps workbench running (HTTP/dialog boundary fixtures)');
  global.fetch = realFetch;
  result.success = true; save(); clearTimeout(timer);
  await requestQuit();
  assert.equal(backend.stopped, true);
  assert.throws(() => process.kill(result.backendPid, 0));
  record('normal close removes sidecar'); save();
})().catch(async (error) => { result.error = error.stack || String(error); save(); clearTimeout(timer); await requestQuit({ force: true }); app.exit(1); });
