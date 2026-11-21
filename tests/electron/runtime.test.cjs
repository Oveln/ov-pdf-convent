const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
test('explicit Electron runtime requires an absolute complete matching-version distribution', () => {
  const modulePath = path.resolve(__dirname, '../../electron/runtime.cjs'); assert.ok(fs.existsSync(modulePath), 'Electron runtime override validator missing');
  const { resolveElectronExecutable } = require(modulePath);
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ov-runtime-'));
  try {
    const exe = path.join(dir, process.platform === 'win32' ? 'electron.exe' : 'electron'); fs.writeFileSync(exe, 'fixture');
    assert.throws(() => resolveElectronExecutable('./relative.exe'));
    assert.throws(() => resolveElectronExecutable(exe), /完整|缺少|版本/);
    fs.mkdirSync(path.join(dir, 'resources')); for (const name of ['icudtl.dat', 'resources.pak', 'resources/default_app.asar']) fs.writeFileSync(path.join(dir, name), 'fixture');
    fs.writeFileSync(path.join(dir, 'version'), '0.0.0'); assert.throws(() => resolveElectronExecutable(exe), /版本/);
    fs.writeFileSync(path.join(dir, 'version'), require('../../node_modules/electron/package.json').version);
    assert.equal(resolveElectronExecutable(exe), exe);
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});
