import { createRequire } from 'node:module'
import { spawn } from 'node:child_process'
import { buildFrontend, root } from './electron-common.mjs'
const require = createRequire(import.meta.url)
const { resolveElectronExecutable } = require('../electron/runtime.cjs')
try {
  if (!process.argv.includes('--skip-build')) await buildFrontend()
  const electron = resolveElectronExecutable()
  const env = { ...process.env, OV_ELECTRON_APP_LAUNCH: '1' }
  delete env.ELECTRON_RUN_AS_NODE
  const child = spawn(electron, [root], { cwd: root, stdio: 'inherit', env })
  for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => child.kill(signal))
  child.once('error', (error) => { console.error(error.message); process.exitCode = 1 })
  child.once('exit', (code) => { if (code === 0x80000003) console.error('Electron 原生启动失败 (0x80000003)。可将完整同版本 runtime 放到普通可读目录，并设置 OV_ELECTRON_EXECUTABLE 指向其 electron.exe；请保持 sandbox 开启。'); process.exitCode = code ?? 1 })
} catch (error) { console.error('Electron 启动失败：' + error.message); process.exitCode = 1 }
