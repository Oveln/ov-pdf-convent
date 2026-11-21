const { test } = require('node:test');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const path = require('node:path');
const load = async () => (await import(pathToFileURL(path.resolve(__dirname, '../../frontend/src/lib/api.ts')).href)).api;
test('Electron bridge takes priority and cancellation never falls through to legacy upload logic', async () => {
  global.window = { ovDesktop: { pickFolder: async () => '', pickFile: async () => 'D:/分件.xlsx' }, pywebview: { api: { pick_folder: () => { throw Error('must not fall through'); }, pick_file: () => { throw Error('must not fall through'); } } } };
  const api = await load();
  assert.equal(api.isDesktop(), true); assert.equal(await api.pickFolder(), ''); assert.equal(await api.pickFile(), 'D:/分件.xlsx');
  let ready = 0; api.onDesktopReady(() => ready++); assert.equal(ready, 1);
  delete global.window;
});
test('legacy pywebview and plain browser retain directory selection semantics', async () => {
  const api = await load();
  global.window = { pywebview: { api: { pick_folder: async (initial) => initial, pick_file: async () => 'D:/legacy.xlsx' } } };
  assert.equal(api.isDesktop(), true); assert.equal(await api.pickFolder('D:/历史'), 'D:/历史'); assert.equal(await api.pickFile(), 'D:/legacy.xlsx');
  const listeners = new Map(); global.window = { addEventListener: (name, callback) => listeners.set(name, callback), removeEventListener: (name) => listeners.delete(name) };
  assert.equal(api.isDesktop(), false); assert.equal(await api.pickFolder(), ''); assert.equal(await api.pickFile(), '');
  let ready = 0; const remove = api.onDesktopReady(() => ready++); listeners.get('pywebviewready')(); assert.equal(ready, 1); remove(); assert.equal(listeners.size, 0);
  delete global.window;
});
