'use strict';
const { contextBridge, ipcRenderer } = require('electron');
function preferences(channel, ...args) {
  const result = ipcRenderer.sendSync(channel, ...args);
  if (!result?.ok) throw new Error(result?.error || '桌面偏好操作失败');
  return result.value;
}
if (process.isMainFrame) {
  contextBridge.exposeInMainWorld('ovDesktop', Object.freeze({
    pickFolder: (initial) => ipcRenderer.invoke('ov:pickFolder', initial),
    pickFile: (types) => ipcRenderer.invoke('ov:pickFile', types),
    getInfo: () => ipcRenderer.invoke('ov:getInfo'),
    loadPreferences: () => preferences('ov:loadPreferences'),
    savePreferences: (value) => preferences('ov:savePreferences', value),
  }));
}
