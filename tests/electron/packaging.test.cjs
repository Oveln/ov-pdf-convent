const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '../..');
const config = require(path.join(root, 'electron-builder.config.cjs'));

test('packaging embeds the product icon instead of the Electron default', () => {
  const icon = path.join(root, 'desktop/icon.ico');
  assert.ok(fs.existsSync(icon), 'desktop/icon.ico missing');
  assert.equal(config.win.icon, 'desktop/icon.ico');
  // signAndEditExecutable:false skips resource editing entirely, which is what
  // left the shipped exe with the Electron icon. Only signing may be skipped.
  assert.notEqual(config.win.signAndEditExecutable, false);
  assert.equal(config.win.signExecutable, false);
  assert.ok(config.extraResources.some((item) => item.to === 'desktop/icon.ico'), 'icon must ship for the window icon');
});

test('window icon resolves from the packaged resources root', () => {
  const main = fs.readFileSync(path.join(root, 'electron/main.cjs'), 'utf8');
  assert.match(main, /new BrowserWindow\(\{[^}]*icon: path\.join\(root, 'desktop', 'icon\.ico'\)/);
});

test('sidecar build embeds the same icon', () => {
  const spec = fs.readFileSync(path.join(root, 'desktop/backend-server.spec'), 'utf8');
  assert.match(spec, /icon=os\.path\.join\(ROOT, "desktop", "icon\.ico"\)/);
});
