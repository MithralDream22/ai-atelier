// AI Atelier desktop app: the little the page needs from the app around it.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('atelierDesktop', {
  /** Quit the whole app (window and library server). */
  quit: () => ipcRenderer.invoke('quit'),
  /** The page can't reach the server any more: the app starts it again and reloads. */
  serverLost: () => ipcRenderer.invoke('server-lost'),
});
