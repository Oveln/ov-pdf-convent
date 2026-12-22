import path from 'node:path'
import { buildFrontend, root, run } from './electron-common.mjs'
const mode = process.argv[2] || 'pack'
if (!['sidecar', 'pack', 'dist'].includes(mode)) throw new Error('Expected sidecar, pack or dist')
try {
  await buildFrontend()
  const python = path.join(root, 'backend/.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
  await run(python, ['-m', 'PyInstaller', '--noconfirm', '--distpath', path.join(root, 'build/electron-sidecar'), '--workpath', path.join(root, 'build/electron-pyinstaller'), path.join(root, 'desktop/backend-server.spec')], { env: { ...process.env, OV_DATA_DIR: path.join(root, 'build/electron-build-data'), OV_OUTPUT_DIR: path.join(root, 'build/electron-build-data/outputs') } })
  if (mode !== 'sidecar') {
    const args = [path.join(root, 'node_modules/electron-builder/out/cli/cli.js'), '--config', path.join(root, 'electron-builder.config.cjs')]
    args.push('--publish', 'never')
    if (mode === 'pack') args.push('--dir')
    await run(process.execPath, args)
  }
} catch (error) { console.error('Electron 构建失败：' + error.message); process.exitCode = 1 }
