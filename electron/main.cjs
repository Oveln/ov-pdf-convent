'use strict';
const { app, BrowserWindow, dialog, ipcMain, session } = require('electron');
const path = require('node:path');
const fs = require('node:fs');
const { randomUUID } = require('node:crypto');
const { startBackend, stopBackend, confirmExit } = require('./backend.cjs');
const { resolveDataDirectory } = require('./data-path.cjs');
const { createPreferenceStore, createPreferenceHandlers } = require('./preferences.cjs');
const { TOKEN_HEADER, isOwnedUrl, lockNavigation, requestHeaders, createBridgeHandlers } = require('./security.cjs');
let mainWindow, backend, starting, closing, quitting = false;
const startupAbort = new AbortController();

function log(message) {
  try { const logs = path.join(app.getPath('userData'), 'logs'); fs.mkdirSync(logs, { recursive: true }); fs.appendFileSync(path.join(logs, 'electron.log'), new Date().toISOString() + ' ' + message + '\n'); } catch {}
}
async function requestQuit({ force = false } = {}) {
  if (closing) return closing;
  closing = (async () => {
    if (starting) { startupAbort.abort(); await starting.catch(() => {}); }
    if (!force && backend && !backend.stopped) {
      let tasks = null;
      try { const response = await fetch(backend.origin + '/api/tasks', { headers: { [TOKEN_HEADER]: backend.token }, signal: AbortSignal.timeout(3000), redirect: 'error' }); if (response.ok) tasks = await response.json(); } catch {}
      const allowed = await confirmExit(tasks, async () => {
        const options = { type: 'warning', title: '退出 OV 文档工作台', message: tasks ? '任务仍在处理中，退出会中断当前任务。' : '暂时无法确认任务状态，退出可能中断任务。', detail: '已生成的输出文件会保留。', buttons: ['继续运行', '退出并停止任务'], defaultId: 0, cancelId: 0, noLink: true };
        const result = mainWindow && !mainWindow.isDestroyed() ? await dialog.showMessageBox(mainWindow, options) : await dialog.showMessageBox(options);
        return result.response === 1;
      });
      if (!allowed) return false;
    }
    quitting = true;
    try { await stopBackend(backend); log('Sidecar stopped; exiting'); }
    catch (error) { log('Shutdown failure: ' + error.message); dialog.showErrorBox('退出清理异常', error.message + '\n软件将退出，侧车父进程监测会继续清理。'); }
    finally { app.quit(); }
    return true;
  })();
  const result = await closing;
  closing = undefined;
  return result;
}
function secureSession(ownedSession, contents, origin, token) {
  ownedSession.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
  ownedSession.setPermissionCheckHandler(() => false);
  ownedSession.webRequest.onBeforeRequest((details, callback) => {
    const localBlob = details.url.startsWith('blob:' + origin + '/');
    callback({ cancel: !isOwnedUrl(details.url, origin) && !localBlob });
  });
  ownedSession.webRequest.onBeforeSendHeaders((details, callback) => {
    const trusted = details.webContentsId === contents.id;
    callback({ requestHeaders: requestHeaders(details.url, details.requestHeaders, trusted ? origin : '', token) });
  });
  ownedSession.webRequest.onHeadersReceived((details, callback) => {
    const responseHeaders = { ...details.responseHeaders };
    for (const name of Object.keys(responseHeaders)) if (name.toLowerCase() === 'content-security-policy') delete responseHeaders[name];
    responseHeaders['Content-Security-Policy'] = ["default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self' " + origin.replace('http:', 'ws:') + "; object-src 'none'; base-uri 'none'; form-action 'self'; frame-src 'none'; frame-ancestors 'none'"];
    callback({ responseHeaders });
  });
  ownedSession.on('will-download', (event, item, source) => {
    if (source !== contents || !item.getURLChain().every((url) => isOwnedUrl(url, origin) || url.startsWith('blob:' + origin + '/'))) { event.preventDefault(); return; }
    item.setSaveDialogOptions({ title: '保存导出文件', defaultPath: path.basename(item.getFilename()) });
  });
}
async function initialize() {
  const projectRoot = path.resolve(__dirname, '..');
  const root = app.isPackaged ? process.resourcesPath : projectRoot;
  const dataDir = resolveDataDirectory({ root: projectRoot, userData: app.getPath('userData'), packaged: app.isPackaged, exeDir: path.dirname(app.getPath('exe')), portableDir: process.env.PORTABLE_EXECUTABLE_DIR, override: process.env.OV_ELECTRON_DATA_DIR || process.env.OV_DATA_DIR });
  backend = await startBackend({ root, dataDir, signal: startupAbort.signal, pythonPath: !app.isPackaged ? process.env.OV_ELECTRON_PYTHON : undefined, sidecarPath: app.isPackaged ? path.join(process.resourcesPath, 'backend', process.platform === 'win32' ? 'ov-backend.exe' : 'ov-backend') : undefined, frontendDist: app.isPackaged ? path.join(process.resourcesPath, 'backend', '_internal', 'web') : path.join(projectRoot, 'frontend/dist') });
  log('Backend ready ' + backend.origin + ' pid=' + backend.backendPid);
  void backend.failure.then((error) => { if (!quitting) { log(error.message); dialog.showErrorBox('后端日志异常', error.message); void requestQuit({ force: true }); } });
  backend.child.once('exit', (code, signal) => {
    if (quitting || backend.stopping) return;
    log('Unexpected backend exit code=' + code + ' signal=' + signal);
    dialog.showErrorBox('后端已停止', 'Python 后端意外退出，请重新启动软件。\n日志：' + backend.logPath);
    void requestQuit({ force: true });
  });
  const ownedSession = session.fromPartition('ov-desktop-' + randomUUID(), { cache: false });
  mainWindow = new BrowserWindow({ title: 'OV 文档工作台', icon: path.join(root, 'desktop', 'icon.ico'), width: 1440, height: 900, minWidth: 1024, minHeight: 720, show: false, autoHideMenuBar: true, backgroundColor: '#f3f4f6', webPreferences: { preload: path.join(__dirname, 'preload.cjs'), nodeIntegration: false, contextIsolation: true, sandbox: true, webSecurity: true, allowRunningInsecureContent: false, webviewTag: false, navigateOnDragDrop: false, spellcheck: false, session: ownedSession } });
  const contents = mainWindow.webContents;
  secureSession(ownedSession, contents, backend.origin, backend.token);
  const handlers = createBridgeHandlers({ contents, origin: backend.origin, getWindow: () => mainWindow, dialog, info: { mode: 'electron', version: app.getVersion(), platform: process.platform, packaged: app.isPackaged, dataDir, logDir: path.join(dataDir, 'logs'), mainLogDir: path.join(app.getPath('userData'), 'logs') } });
  for (const [name, handler] of Object.entries(handlers)) { ipcMain.removeHandler('ov:' + name); ipcMain.handle('ov:' + name, handler); }
  const preferenceHandlers = createPreferenceHandlers({ contents, origin: backend.origin, store: createPreferenceStore(app.getPath('userData'), { onRecovery: log }) });
  for (const [name, handler] of Object.entries(preferenceHandlers)) {
    ipcMain.removeAllListeners('ov:' + name);
    ipcMain.on('ov:' + name, (event, ...args) => {
      try { event.returnValue = { ok: true, value: handler(event, ...args) }; }
      catch (error) { log('Preference operation failed: ' + error.message); event.returnValue = { ok: false, error: error.message }; }
    });
  }
  lockNavigation(contents, backend.origin);
  contents.on('render-process-gone', (_event, details) => { log('Renderer gone: ' + details.reason); if (!quitting) { dialog.showErrorBox('窗口运行异常', '界面进程已停止，请重新启动软件。\n日志：' + path.join(app.getPath('userData'), 'logs/electron.log')); void requestQuit({ force: true }); } });
  mainWindow.on('close', (event) => { if (!quitting) { event.preventDefault(); void requestQuit(); } });
  mainWindow.on('closed', () => { mainWindow = undefined; });
  await mainWindow.loadURL(backend.origin + '/');
  mainWindow.show();
  return { window: mainWindow, backend };
}
async function boot() {
  if (process.env.OV_ELECTRON_USER_DATA) app.setPath('userData', path.resolve(process.env.OV_ELECTRON_USER_DATA));
  if (!app.requestSingleInstanceLock()) { app.quit(); return null; }
  app.on('second-instance', () => { if (mainWindow) { if (mainWindow.isMinimized()) mainWindow.restore(); mainWindow.show(); mainWindow.focus(); } });
  app.on('before-quit', (event) => { if (!quitting) { event.preventDefault(); void requestQuit(); } });
  app.on('window-all-closed', () => { if (!quitting) void requestQuit({ force: true }); });
  for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => { void requestQuit({ force: true }); });
  await app.whenReady();
  if (quitting) return null;
  starting = initialize();
  try { return await starting; }
  catch (error) { log(error.stack || error.message); await stopBackend(backend); quitting = true; if (startupAbort.signal.aborted) { app.quit(); return null; } dialog.showErrorBox('OV 文档工作台启动失败', error.message + '\n主进程日志：' + path.join(app.getPath('userData'), 'logs/electron.log')); app.exit(1); return null; }
  finally { starting = undefined; }
}
module.exports = { boot, requestQuit, secureSession };
// 入口判定：直跑脚本（smoke）与打包版的 require.main === module 成立；
// `electron <项目目录>`（electron:dev / 启动.bat）经 default_app 加载本文件时 require.main 是
// default_app 内部模块（Electron 45 实测 require.main.filename === 'electron'），因此 dev 脚本
// 用 OV_ELECTRON_APP_LAUNCH 显式标记；纯 node（tests 里 require 本文件）两者都不满足。
if (require.main === module || process.env.OV_ELECTRON_APP_LAUNCH === '1') void boot();
