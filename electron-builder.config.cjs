'use strict';
const fs = require('node:fs');
const path = require('node:path');
const root = __dirname;
const version = /APP_VERSION\s*=\s*"([^"]+)"/.exec(fs.readFileSync(path.join(root, 'backend/app/version.py'), 'utf8'))?.[1];
module.exports = {
  appId: 'com.ov.pdf.workbench', productName: 'OV 文档工作台',
  extraMetadata: { version },
  asar: true,
  npmRebuild: false,
  directories: { output: 'build/electron-dist' },
  files: ['package.json', 'electron/**/*.cjs'],
  extraResources: [{ from: 'build/electron-sidecar/ov-backend', to: 'backend', filter: ['**/*'] }, { from: 'desktop/icon.ico', to: 'desktop/icon.ico' }],
  win: {
    target: [{ target: 'nsis', arch: ['x64'] }, { target: 'portable', arch: ['x64'] }],
    icon: 'desktop/icon.ico',
    signExecutable: false,
  },
  nsis: {
    oneClick: false,
    perMachine: false,
    allowElevation: false,
    allowToChangeInstallationDirectory: true,
    createDesktopShortcut: true,
    createStartMenuShortcut: true,
    shortcutName: 'OV 文档工作台',
    uninstallDisplayName: 'OV 文档工作台',
    deleteAppDataOnUninstall: false,
    artifactName: 'OV-Workbench-Setup-' + '$' + '{version}-x64.' + '$' + '{ext}',
  },
  portable: { requestExecutionLevel: 'user', artifactName: 'OV-Workbench-' + '$' + '{version}-portable-x64.' + '$' + '{ext}' },
  beforePack: async () => {
    const exe = path.join(root, 'build/electron-sidecar/ov-backend', process.platform === 'win32' ? 'ov-backend.exe' : 'ov-backend');
    if (!fs.existsSync(exe)) throw new Error('缺少 Python sidecar，请先运行 pnpm electron:sidecar');
  },
};