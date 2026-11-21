'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { assertTrustedSender } = require('./security.cjs');
function validatePreferences(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).sort().join(',') !== 'local,session') throw new TypeError('偏好数据结构不合法');
  for (const group of ['local', 'session']) {
    const entries = value[group];
    if (!entries || typeof entries !== 'object' || Array.isArray(entries) || Object.keys(entries).length > 128) throw new TypeError('偏好条目过多或格式不合法');
    for (const [key, item] of Object.entries(entries)) if (!/^ov\.[a-zA-Z0-9_.-]{1,80}$/.test(key) || typeof item !== 'string') throw new TypeError('仅允许 ov.* 字符串偏好');
  }
  if (Buffer.byteLength(JSON.stringify(value), 'utf8') > 128 * 1024) throw new TypeError('偏好数据超过 128 KiB');
  return value;
}
function createPreferenceStore(userData, { onRecovery = () => {} } = {}) {
  let preserveError;
  const file = path.join(userData, 'desktop-preferences.json');
  return {
    load() {
      try { const stat = fs.statSync(file); if (stat.size > 128 * 1024) throw new Error('偏好文件过大'); return validatePreferences(JSON.parse(fs.readFileSync(file, 'utf8'))); }
      catch (error) {
        if (error.code === 'ENOENT') return { local: {}, session: {} };
        let warning;
        try {
          const backup = file + '.corrupt-' + Date.now();
          fs.renameSync(file, backup);
          warning = '桌面设置读取失败，原文件已保留到 ' + backup + '。本次使用默认设置。';
        } catch (backupError) {
          preserveError = backupError;
          warning = '桌面设置无法读取，原文件保持不变。本次使用默认设置；请检查目录权限：' + file;
        }
        onRecovery(warning + ' 原因：' + error.message);
        return { local: {}, session: {}, warning };
      }
    },
    save(value) {
      if (preserveError) throw new Error('原偏好文件未能备份，暂不能覆盖：' + preserveError.message);
      const json = JSON.stringify(validatePreferences(value)); fs.mkdirSync(userData, { recursive: true });
      fs.writeFileSync(file + '.tmp', json, { encoding: 'utf8', mode: 0o600 }); fs.renameSync(file + '.tmp', file);
    },
  };
}
function createPreferenceHandlers({ contents, origin, store }) {
  return {
    loadPreferences(event, ...args) { assertTrustedSender(event, contents, origin); if (args.length) throw new TypeError('参数数量不合法'); return store.load(); },
    savePreferences(event, ...args) { assertTrustedSender(event, contents, origin); if (args.length !== 1) throw new TypeError('参数数量不合法'); store.save(args[0]); return true; },
  };
}
module.exports = { validatePreferences, createPreferenceStore, createPreferenceHandlers };
