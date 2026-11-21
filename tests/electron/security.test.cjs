const { test } = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const modulePath = path.resolve(__dirname, '../../electron/security.cjs');
function security() { assert.ok(fs.existsSync(modulePath), 'Electron security implementation is missing'); return require(modulePath); }
const origin = 'http://127.0.0.1:43129';
test('navigation policy handles Electron frame event objects and rejects subframes/new windows', () => {
  const { lockNavigation } = security();
  const { EventEmitter } = require('node:events');
  const contents = new EventEmitter();
  let openHandler; contents.setWindowOpenHandler = (handler) => { openHandler = handler; };
  lockNavigation(contents, origin);
  const blocked = (type, values) => { let prevented = false; contents.emit(type, { ...values, preventDefault() { prevented = true; } }); return prevented; };
  assert.equal(blocked('will-frame-navigate', { isMainFrame: false, url: origin + '/' }), true);
  assert.equal(blocked('will-frame-navigate', { isMainFrame: true, url: 'https://example.com/' }), true);
  assert.equal(blocked('will-frame-navigate', { isMainFrame: true, url: origin + '/' }), false);
  assert.equal(blocked('will-navigate', { url: 'file:///C:/data' }), true);
  assert.deepEqual(openHandler({ url: origin + '/' }), { action: 'deny' });
});
test('bridge rejects a different sender, subframe and remote navigation', () => {
  const { assertTrustedSender } = security();
  const frame = { url: origin + '/' }; const contents = { mainFrame: frame };
  assert.doesNotThrow(() => assertTrustedSender({ sender: contents, senderFrame: frame }, contents, origin));
  for (const event of [{ sender: {}, senderFrame: frame }, { sender: contents, senderFrame: { url: origin + '/' } }, { sender: contents, senderFrame: frame }]) {
    if (event.sender === contents && event.senderFrame === frame) frame.url = 'https://example.com/';
    assert.throws(() => assertTrustedSender(event, contents, origin), /拒绝|sender|frame|trusted/i);
  }
});
test('dialog parameters reject nonstrings, control characters and arbitrary filters', () => {
  const { validateFolder, fileFilters } = security();
  assert.equal(validateFolder('D:/扫描'), 'D:/扫描');
  assert.equal(validateFolder(undefined), '');
  for (const input of [null, {}, 42, 'x\0y', 'a'.repeat(4097), 'https://example.com']) assert.throws(() => validateFolder(input));
  assert.deepEqual(fileFilters(['Excel 文件 (*.xlsx)', '图片 (*.png;*.jpg)']), [{ name: 'Excel 文件', extensions: ['xlsx'] }, { name: '图片', extensions: ['png', 'jpg'] }]);
  for (const input of [null, 'xlsx', [42], ['x (*../exe)'], new Array(21).fill('xlsx')]) assert.throws(() => fileFilters(input));
});
test('session header only reaches exact owned loopback origin and strips spoofed values', () => {
  const { requestHeaders, isWorkbenchUrl } = security();
  const input = { 'X-OV-Desktop-Token': 'spoofed', Accept: '*/*' };
  assert.equal(requestHeaders(origin + '/api/tasks', input, origin, 'secret')['X-OV-Desktop-Token'], 'secret');
  assert.equal(requestHeaders('ws://127.0.0.1:43129/ws', {}, origin, 'secret')['X-OV-Desktop-Token'], 'secret');
  for (const url of ['https://example.com', 'http://127.0.0.1:43130/api', 'http://127.0.0.1.evil.test:43129/']) assert.deepEqual(requestHeaders(url, input, origin, 'secret'), { Accept: '*/*' });
  assert.equal(isWorkbenchUrl(origin + '/?nav=tasks#x', origin), true);
  for (const url of [origin + '/api/system', 'file:///etc/passwd', 'https://example.com', 'javascript:alert(1)']) assert.equal(isWorkbenchUrl(url, origin), false);
});
test('dialog cancellation returns empty string and unauthorized calls never open dialogs', async () => {
  const { createBridgeHandlers } = security();
  const frame = { url: origin + '/' }; const contents = { mainFrame: frame };
  const handlers = createBridgeHandlers({ contents, origin, getWindow: () => ({}), dialog: { showOpenDialog: async () => ({ canceled: true, filePaths: [] }) }, info: { mode: 'electron', version: '1.2.3' } });
  const event = { sender: contents, senderFrame: frame };
  assert.equal(await handlers.pickFolder(event, ''), '');
  assert.equal(await handlers.pickFile(event, ['Excel (*.xlsx)']), '');
  await assert.rejects(async () => handlers.pickFile({ sender: {} }, ['xlsx']));
  assert.deepEqual(handlers.getInfo(event), { mode: 'electron', version: '1.2.3' });
  assert.throws(() => handlers.getInfo(event, 'extra'));
});
