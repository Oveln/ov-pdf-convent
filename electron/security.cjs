'use strict';
const TOKEN_HEADER = 'X-OV-Desktop-Token';
function isOwnedUrl(value, origin) {
  try { const url = new URL(value); if (url.protocol === 'ws:') url.protocol = 'http:'; return url.origin === origin && !url.username && !url.password; } catch { return false; }
}
function isWorkbenchUrl(value, origin) {
  try { return isOwnedUrl(value, origin) && new URL(value).protocol === 'http:' && new URL(value).pathname === '/'; } catch { return false; }
}
function lockNavigation(contents, origin) {
  contents.setWindowOpenHandler(() => ({ action: 'deny' }));
  contents.on('will-navigate', (event) => { if (!isWorkbenchUrl(event.url, origin)) event.preventDefault(); });
  contents.on('will-frame-navigate', (event) => { if (!event.isMainFrame || !isWorkbenchUrl(event.url, origin)) event.preventDefault(); });
  contents.on('will-redirect', (event) => event.preventDefault());
  contents.on('will-attach-webview', (event) => event.preventDefault());
}
function assertTrustedSender(event, contents, origin) {
  if (!event || !contents || event.sender !== contents || !event.senderFrame || event.senderFrame !== contents.mainFrame || !isWorkbenchUrl(event.senderFrame.url, origin)) throw new Error('拒绝不受信任的 sender/frame');
}
function validateFolder(initial = '') {
  if (typeof initial !== 'string' || initial.length > 4096 || /[\x00-\x1f\x7f]/.test(initial) || /^[a-z][a-z0-9+.-]*:\/\//i.test(initial)) throw new TypeError('初始目录参数不合法');
  return initial;
}
function fileFilters(types = ['Excel 文件 (*.xlsx)']) {
  if (!Array.isArray(types) || types.length > 20) throw new TypeError('文件类型参数不合法');
  return types.map((type) => {
    if (typeof type !== 'string' || type.length > 160 || /[\x00-\x1f\x7f]/.test(type)) throw new TypeError('文件类型不合法');
    const match = /^([^()]+?)\s*\(([^()]+)\)$/.exec(type);
    const name = match ? match[1].trim() : type;
    const raw = match ? match[2] : type;
    const extensions = raw.split(/[;,\s]+/).filter(Boolean).map((ext) => ext === '*.*' || ext === '*' ? '*' : ext.replace(/^\*\./, '').replace(/^\./, ''));
    if (!name || !extensions.length || extensions.some((ext) => !/^(?:[a-zA-Z0-9]{1,16}|\*)$/.test(ext))) throw new TypeError('文件扩展名不合法');
    return { name, extensions };
  });
}
function requestHeaders(url, existing, origin, token) {
  const headers = Object.fromEntries(Object.entries(existing || {}).filter(([name]) => name.toLowerCase() !== TOKEN_HEADER.toLowerCase()));
  if (isOwnedUrl(url, origin)) headers[TOKEN_HEADER] = token;
  return headers;
}
function createBridgeHandlers({ contents, origin, getWindow, dialog, info }) {
  const check = (event, args, max) => { assertTrustedSender(event, contents, origin); if (args.length > max) throw new TypeError('参数数量不合法'); };
  return {
    async pickFolder(event, ...args) {
      check(event, args, 1); const defaultPath = validateFolder(args[0]);
      const result = await dialog.showOpenDialog(getWindow(), { title: '选择文件夹', defaultPath: defaultPath || undefined, properties: ['openDirectory'] });
      return result.canceled ? '' : (result.filePaths[0] || '');
    },
    async pickFile(event, ...args) {
      check(event, args, 1); const filters = fileFilters(args[0]);
      const result = await dialog.showOpenDialog(getWindow(), { title: '选择文件', properties: ['openFile'], filters });
      return result.canceled ? '' : (result.filePaths[0] || '');
    },
    getInfo(event, ...args) { check(event, args, 0); return { ...info }; },
  };
}
module.exports = { TOKEN_HEADER, isOwnedUrl, isWorkbenchUrl, lockNavigation, assertTrustedSender, validateFolder, fileFilters, requestHeaders, createBridgeHandlers };
