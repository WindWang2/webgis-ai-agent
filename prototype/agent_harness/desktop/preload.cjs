'use strict';

const { contextBridge, ipcRenderer } = require('electron');

function subscribe(channel, callback) {
  if (typeof callback !== 'function') return () => {};
  const listener = (_event, payload) => callback(payload);
  ipcRenderer.on(channel, listener);
  return () => ipcRenderer.removeListener(channel, listener);
}

contextBridge.exposeInMainWorld('agentDesktop', {
  isDesktop: true,
  platform: process.platform,
  versions: {
    electron: process.versions.electron,
    chrome: process.versions.chrome,
  },
  getInfo: () => ipcRenderer.invoke('desktop:get-info'),
  // F292：同步返回本机一次性令牌（仅 loopback / file 源页面可取）。
  getLocalToken: () => {
    try { return ipcRenderer.sendSync('desktop:get-local-token') || ''; } catch (_) { return ''; }
  },
  restartBackend: () => ipcRenderer.invoke('desktop:restart-backend'),
  openInBrowser: () => ipcRenderer.invoke('desktop:open-in-browser'),
  openBackendLog: () => ipcRenderer.invoke('desktop:open-backend-log'),
  retryFromLoading: () => ipcRenderer.invoke('desktop:retry-loading'),
  onBackendStatus: (callback) => subscribe('desktop:backend-status', callback),
  onLoadingProgress: (callback) => subscribe('desktop:loading-progress', callback),
  onMenuAction: (callback) => subscribe('desktop:menu-action', callback),
});
