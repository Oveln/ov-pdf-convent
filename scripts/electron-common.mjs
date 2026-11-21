import { spawn } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
export const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
export function run(command, args, options = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { cwd: root, stdio: 'inherit', windowsHide: true, ...options })
    child.once('error', reject)
    child.once('exit', (code, signal) => code === 0 ? resolve() : reject(new Error(command + ' failed (code=' + code + ', signal=' + signal + ')')))
  })
}
export async function buildFrontend() {
  const cwd = path.join(root, 'frontend')
  await run(process.execPath, [path.join(cwd, 'node_modules/typescript/bin/tsc'), '-b'], { cwd })
  await run(process.execPath, [path.join(cwd, 'node_modules/vite/bin/vite.js'), 'build', '--configLoader', 'native'], { cwd })
}
