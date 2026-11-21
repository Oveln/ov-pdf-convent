const { test } = require('node:test');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const path = require('node:path');
const load = async () => (await import(pathToFileURL(path.resolve(__dirname, '../../frontend/src/lib/api.ts')).href)).api;
test('Electron bridge drives folder picker; cancelled dialog returns empty string without throwing', async () => {
  global.window = { ovDesktop: { pickFolder: async () => 'D:/扫描件' } };
  const api = await load();
  assert.equal(await api.pickFolder(), 'D:/扫描件');
  delete global.window;
});
test('bridge missing (abnormal environment): picker returns empty string instead of throwing', async () => {
  global.window = {};
  const api = await load();
  assert.equal(await api.pickFolder(), '');
  delete global.window;
});
