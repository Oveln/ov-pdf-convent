const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
test('preference IPC rejects forged frames and invalid arguments before writing', () => {
  const { createPreferenceStore, createPreferenceHandlers } = require('../../electron/preferences.cjs');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ov-prefs-ipc-'));
  try {
    const frame = { url: 'http://127.0.0.1:43129/' }; const contents = { mainFrame: frame };
    const event = { sender: contents, senderFrame: frame };
    const store = createPreferenceStore(dir); const handlers = createPreferenceHandlers({ contents, origin: 'http://127.0.0.1:43129', store });
    assert.throws(() => handlers.savePreferences({ sender: contents, senderFrame: { ...frame } }, { local: {}, session: {} }));
    assert.throws(() => handlers.savePreferences(event, { local: {}, session: {} }, 'extra'));
    assert.deepEqual(fs.readdirSync(dir), []);
    handlers.savePreferences(event, { local: { 'ov.theme': 'dark' }, session: {} });
    assert.equal(handlers.loadPreferences(event).local['ov.theme'], 'dark');
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});
test('corrupted desktop preference file is preserved and recovers with a visible warning', () => {
  const { createPreferenceStore } = require('../../electron/preferences.cjs');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ov-prefs-bad-'));
  try { fs.writeFileSync(path.join(dir, 'desktop-preferences.json'), '{broken'); const restored = createPreferenceStore(dir).load(); assert.deepEqual(restored.local, {}); assert.match(restored.warning, /已保留|备份/); const backups = fs.readdirSync(dir).filter(name => name.includes('.corrupt-')); assert.equal(backups.length, 1); assert.equal(fs.readFileSync(path.join(dir, backups[0]), 'utf8'), '{broken'); }
  finally { fs.rmSync(dir, { recursive: true, force: true }); }
});
test('desktop preference store persists bounded ov string values across instances', () => {
  const file = path.resolve(__dirname, '../../electron/preferences.cjs'); assert.ok(fs.existsSync(file), 'Desktop preference store missing');
  const { createPreferenceStore } = require(file); const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ov-prefs-'));
  try {
    const store = createPreferenceStore(dir);
    store.save({ local: { 'ov.dpi': '400', 'ov.theme': 'dark' }, session: { 'ov.tab.split': '{"rev":1}' } });
    assert.deepEqual(createPreferenceStore(dir).load(), { local: { 'ov.dpi': '400', 'ov.theme': 'dark' }, session: { 'ov.tab.split': '{"rev":1}' } });
    for (const bad of [{ local: { '../escape': 'x' }, session: {} }, { local: { 'ov.dpi': 400 }, session: {} }, { local: { 'ov.a': 'x'.repeat(131073) }, session: {} }, null]) assert.throws(() => store.save(bad));
    assert.equal(createPreferenceStore(dir).load().local['ov.dpi'], '400');
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});
