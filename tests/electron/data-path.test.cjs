const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
test('desktop data selection keeps legacy settings and installed runtime packs untouched', () => {
  const file = path.resolve(__dirname, '../../electron/data-path.cjs');
  assert.ok(fs.existsSync(file), 'Data compatibility selector is missing');
  const { resolveDataDirectory } = require(file);
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ov-electron-paths-'));
  try {
    const base = { root: path.join(dir, 'project'), userData: path.join(dir, 'profile'), packaged: false, exeDir: path.join(dir, 'installed') };
    assert.equal(resolveDataDirectory(base), path.join(dir, 'project/backend/data'));
    assert.equal(resolveDataDirectory({ ...base, packaged: true }), path.join(dir, 'profile/backend-data'));
    const legacy = path.join(dir, 'installed/data'); fs.mkdirSync(path.join(legacy, 'runtimes/cpu'), { recursive: true });
    const config = '{"output_dir":"D:/既有输出","workers":7,"engine":"cpu"}'; fs.writeFileSync(path.join(legacy, 'config.json'), config);
    assert.equal(resolveDataDirectory({ ...base, packaged: true }), legacy);
    assert.equal(fs.readFileSync(path.join(legacy, 'config.json'), 'utf8'), config);
    assert.equal(fs.existsSync(path.join(legacy, 'runtimes/cpu')), true);
    assert.equal(resolveDataDirectory({ ...base, packaged: true, override: path.join(dir, 'explicit') }), path.join(dir, 'explicit'));
    assert.equal(fs.existsSync(path.join(dir, 'profile')), false, 'selector must not migrate or create anything');
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});
