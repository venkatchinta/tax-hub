const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('taxhub', {
  getPort: () => ipcRenderer.invoke('sidecar:port'),
  getToken: () => ipcRenderer.invoke('sidecar:token'),
  openDataFolder: (folderPath) => ipcRenderer.invoke('shell:openDataFolder', folderPath),
  platform: process.platform,
});
