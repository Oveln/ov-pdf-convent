import { createRequire } from 'node:module'
import path from 'node:path'
import fs from 'node:fs'
import os from 'node:os'
import { spawn } from 'node:child_process'
import { buildFrontend, root } from './electron-common.mjs'
const require = createRequire(import.meta.url)
const { resolveElectronExecutable } = require('../electron/runtime.cjs')
const artifacts = process.env.OV_ELECTRON_SMOKE_ARTIFACTS || path.join(root, 'tests/electron/artifacts')
fs.mkdirSync(artifacts, { recursive: true })
fs.writeFileSync(path.join(artifacts, 'driver.pid'), String(process.pid))
const isolated = fs.mkdtempSync(path.join(os.tmpdir(), 'ov-electron-smoke-'))
let child
try {
  if (!process.argv.includes('--skip-build')) await buildFrontend()
  const env = { ...process.env, OV_ELECTRON_USER_DATA: path.join(isolated, 'profile'), OV_ELECTRON_DATA_DIR: path.join(isolated, 'data'), OV_OUTPUT_DIR: path.join(isolated, 'outputs'), OV_ELECTRON_SMOKE_ARTIFACTS: artifacts }
  delete env.ELECTRON_RUN_AS_NODE
  child = spawn(resolveElectronExecutable(), [path.join(root, 'tests/electron/smoke-main.cjs')], { cwd: root, stdio: 'inherit', env })
  const code = await new Promise((resolve, reject) => { const timeout = setTimeout(() => { child.kill(); reject(Error('Electron process exceeded 60 seconds')) }, 60000); child.once('error', (error) => { clearTimeout(timeout); reject(error) }); child.once('exit', (exit) => { clearTimeout(timeout); resolve(exit) }) })
  if (!fs.existsSync(path.join(artifacts, 'result.json'))) throw new Error('Electron 在运行 smoke JavaScript 前退出：code=' + code + '（请检查原生沙箱/宿主启动环境）')
  const result = JSON.parse(fs.readFileSync(path.join(artifacts, 'result.json'), 'utf8'))
  if (code !== 0 || !result.success || result.error) throw new Error(result.error || 'Electron smoke failed with code ' + code)
  for (const pid of [result.backendPid, result.launcherPid]) { try { process.kill(pid, 0); throw Error('Child survived: ' + pid) } catch (error) { if (error.code !== 'ESRCH') throw error } }
  const restartEnv = { ...env, OV_ELECTRON_SMOKE_PHASE: 'restart', OV_ELECTRON_PREVIOUS_ORIGIN: result.origin }
  child = spawn(resolveElectronExecutable(), [path.join(root, 'tests/electron/smoke-main.cjs')], { cwd: root, stdio: 'inherit', env: restartEnv })
  const restartCode = await new Promise((resolve, reject) => { const timeout = setTimeout(() => { child.kill(); reject(Error('Electron restart exceeded 60 seconds')) }, 60000); child.once('error', reject); child.once('exit', (exit) => { clearTimeout(timeout); resolve(exit) }) })
  const restarted = JSON.parse(fs.readFileSync(path.join(artifacts, 'result.json'), 'utf8'))
  if (restartCode !== 0 || !restarted.success || restarted.error) throw new Error(restarted.error || 'Electron restart failed with code ' + restartCode)
  for (const pid of [restarted.backendPid, restarted.launcherPid]) { try { process.kill(pid, 0); throw Error('Child survived restart: ' + pid) } catch (error) { if (error.code !== 'ESRCH') throw error } }
  console.log(JSON.stringify({ initial: result, restarted }, null, 2))
  console.log('Screenshot: ' + path.join(artifacts, 'workbench.png'))
} catch (error) { console.error(error.stack || error); process.exitCode = 1 }
finally { fs.rmSync(isolated, { recursive: true, force: true }) }
