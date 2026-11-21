const { test } = require('node:test');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const path = require('node:path');
const load = async () => (await import(pathToFileURL(path.resolve(__dirname, '../../frontend/src/lib/api.ts')).href)).api;
test('Electron bridge drives pickers; cancelled dialog returns empty string without throwing', async () => {
  global.window = { ovDesktop: { pickFolder: async () => '', pickFile: async () => 'D:/分件.xlsx' } };
  const api = await load();
  assert.equal(api.isDesktop(), true); assert.equal(await api.pickFolder(), ''); assert.equal(await api.pickFile(), 'D:/分件.xlsx');
  let ready = 0; api.onDesktopReady(() => ready++); assert.equal(ready, 1);
  delete global.window;
});
test('plain browser mode: not desktop, pickers return empty string, ready callback does not fire', async () => {
  const api = await load();
  global.window = {};
  assert.equal(api.isDesktop(), false); assert.equal(await api.pickFolder(), ''); assert.equal(await api.pickFile(), '');
  let ready = 0; const remove = api.onDesktopReady(() => ready++); assert.equal(ready, 0); assert.equal(typeof remove, 'function'); remove();
  delete global.window;
});
