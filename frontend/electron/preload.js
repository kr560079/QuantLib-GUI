/**
 * Preload script — runs in a privileged context with access to Node.js APIs.
 * Exposes only what the renderer needs via contextBridge.
 */

const { contextBridge, ipcRenderer } = require('electron')

// Parse the port from the Electron additionalArguments flag
const portArg = process.argv.find(a => a.startsWith('--backend-port='))
const backendPort = portArg ? parseInt(portArg.split('=')[1]) : 8765

contextBridge.exposeInMainWorld('electronAPI', {
  backendPort,
  platform: process.platform,

  // ── TIPS confirm save / load ──────────────────────────────────────────────
  /**
   * Show a native save dialog and write the JSON string to the chosen file.
   * Resolves { ok: true, filePath } or { ok: false }.
   */
  saveTIPSConfirm: (jsonString) => ipcRenderer.invoke('tips:save-confirm', jsonString),

  /**
   * Show a native open dialog and return the parsed JSON data.
   * Resolves { ok: true, data } or { ok: false }.
   */
  loadTIPSConfirm: () => ipcRenderer.invoke('tips:load-confirm'),
})
