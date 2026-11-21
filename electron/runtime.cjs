'use strict';
const fs = require('node:fs');
const path = require('node:path');
function resolveElectronExecutable(explicit = process.env.OV_ELECTRON_EXECUTABLE) {
  const candidate = explicit || require('electron');
  if (typeof candidate !== 'string' || !path.isAbsolute(candidate)) throw new Error('OV_ELECTRON_EXECUTABLE 必须是 Electron 可执行文件绝对路径');
  if (process.platform === 'win32' && path.extname(candidate).toLowerCase() !== '.exe') throw new Error('Electron runtime 需要 .exe 文件');
  const directory = path.dirname(candidate);
  for (const relative of [path.basename(candidate), 'icudtl.dat', 'resources.pak', 'version', 'resources/default_app.asar']) {
    try { if (!fs.statSync(path.join(directory, relative)).isFile()) throw new Error(); }
    catch { throw new Error('Electron runtime 目录不完整，缺少：' + relative); }
  }
  const version = fs.readFileSync(path.join(directory, 'version'), 'utf8').trim().replace(/^v/, '');
  const expected = require('electron/package.json').version;
  if (version !== expected) throw new Error('Electron runtime 版本不匹配：需要 ' + expected + '，收到 ' + version);
  return candidate;
}
module.exports = { resolveElectronExecutable };
